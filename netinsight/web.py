import csv
import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import UUID, uuid4

from cli import STRATEGIES, run as run_preset
from analysis_report import base_report, deep_online_report
from diagnosis import diagnose, settings
from lab import CASES, EDGES, IPS, SYMPTOM, Lab, fault_plan

ROOT = Path(__file__).resolve().parent
REPORTS = Path(os.environ.get("NETDIAG_REPORT_DIR", ROOT / "reports"))
RUNS = REPORTS / "runs"
ANALYSES = REPORTS / "analyses"
ASSETS = {
    "/": ("index.html", "text/html"),
    "/static/app.js": ("app.js", "text/javascript"),
    "/static/style.css": ("style.css", "text/css"),
}
lock = threading.Lock()
active = None
latest = None
manual = None
changing = False
analyzing = set()
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def models_configured():
    config = settings()
    return {
        label: all(config.get(f"{tier}_MODEL_{field}") for field in ("BASE_URL", "ID"))
        for label, tier in (("small", "SMALL"), ("large", "LARGE"))
    }


def run_path(run_id):
    return RUNS / f"{UUID(run_id).hex}.json"


def save_record(record):
    RUNS.mkdir(parents=True, exist_ok=True)
    path = run_path(record["id"])
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def read_record(run_id):
    try:
        return json.loads(run_path(run_id).read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None


def report_path(run_id):
    return ANALYSES / f"{UUID(run_id).hex}.json"


def model_tier():
    configured = models_configured()
    if configured["large"]:
        return "LARGE"
    return None


def load_report(run):
    path = report_path(run["id"])
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return base_report(run)


def execute(record, done):
    global active, latest
    terminal = {"phase": "failed", "error": "仿真实验失败，请查看启动终端。"}
    try:
        def emit(kind, **details):
            with lock:
                if kind in {"baseline","injected","diagnosing","restoring"}:
                    record["phase"] = kind
                record["events"].append(dict(kind=kind, at=now(), **details))

        if record["case"] == "custom":
            lab, reference = manual
            emit("diagnosing")
            started = time.monotonic()
            output = diagnose(lab, record["strategy"], emit, multiple=True,
                              symptom=record["symptom"], feedback=record.get("prior_feedback"), fast_verify=True)
            findings = output.get("findings")
            if findings is None:
                findings = [{"type":output["fault_type"],"location":output["location"],"evidence":output["evidence"]}] if output["location"] else []
            actual = {(row["type"],row["location"]) for row in reference["faults"]}
            predicted = {(row["type"],row["location"]) for row in findings}
            result = dict(output, findings=findings, case="custom", strategy=record["strategy"],
                          seconds=round(time.monotonic()-started, 3), baseline_restored=None,
                          comparison={"session":reference["id"], "labels":reference["faults"],
                                      "matches":len(actual & predicted), "total":len(actual), "predicted":len(predicted)})
            terminal = {"phase":"completed", "result":result}
            return
        result = run_preset(record["case"],record["strategy"],emit,
                            symptom=record["symptom"], feedback=record.get("prior_feedback"), fast_verify=True)
        for key in ("expected","expected_location"):
            result.pop(key)
        terminal = {"phase":"completed","result":result}
    except Exception:
        logger.exception("Simulation worker failed")
    finally:
        with lock:
            record.update(terminal, finished=now())
            ending = "diagnosed" if record["phase"]=="completed" and record["case"]=="custom" else record["phase"]
            record["events"].append({"kind":ending, "at":record["finished"]})
            try:
                save_record(record)
            except OSError:
                record["save_error"] = "实验已结束，保存运行记录失败。"
                logger.exception("Could not persist run %s", record["id"])
            latest = record
            active = None
            done.set()


def begin(case, strategy, symptom, prior, feedback):
    global active
    with lock:
        if active is not None or changing or (case == "custom") != (manual is not None):
            return None, None
        previous = None
        if prior:
            result = prior["result"]
            if case == "custom" and result.get("comparison",{}).get("session") != manual[1]["id"]:
                raise ValueError("原诊断属于另一组已注入故障，请建立新诊断。")
            previous = {"note":feedback,"previous_outcome":result["fault_type"],
                        "previous_location":result.get("location")}
        record = dict(id=uuid4().hex, case=case, strategy=strategy,
                      phase="queued", started=now(), events=[], symptom=symptom,
                      prior_run_id=prior["id"] if prior else None, feedback=feedback if prior else None,
                      prior_feedback=previous)
        active = record
        done = threading.Event()
        threading.Thread(target=execute, args=(record, done), daemon=True).start()
        return record, done


def change_injection(plan):
    global manual, changing
    with lock:
        if active or changing or (plan is not None and manual is not None):
            return 409, {"error":"请等待当前操作完成，或先恢复已经注入的故障。"}
        if plan is None and manual is None:
            return 200, {"active":False,"restored":False}
        changing = True
        prior = manual
    entered = None
    next_manual = None
    try:
        if plan is None:
            prior[0].__exit__()
            with Lab():
                pass
            return 200, {"active":False,"restored":True}
        entered = Lab().__enter__()
        for fault in plan:
            entered.apply_fault(fault)
        reference = {"id":uuid4().hex,"at":now(),"faults":plan}
        labels = REPORTS / "labels"
        labels.mkdir(parents=True,exist_ok=True)
        (labels / f'{reference["id"]}.json').write_text(json.dumps(reference, ensure_ascii=False), encoding="utf-8")
        next_manual = (entered,reference)
        return 201, {"active": True, **reference}
    except Exception:
        logger.exception("Manual lab operation failed")
        return 503, {"error":"仿真操作失败，请查看服务终端。"}
    finally:
        try:
            if entered and not next_manual:
                entered.__exit__()
        finally:
            with lock:
                manual = next_manual
                changing = False


def history():
    paths = sorted(RUNS.glob("*.json"), key=lambda path: path.stat().st_mtime, reverse=True)
    rows = []
    for path in paths[:50]:
        run = read_record(path.stem)
        if run:
            rows.append({key: run.get(key) for key in ("id", "case", "strategy", "started", "phase")}
                        | {"result": {key: run.get("result", {}).get(key) for key in
                                      ("fault_type", "location", "seconds", "baseline_restored")}})
    return rows


def evaluation():
    response = {"smoke": [], "benchmark": [], "benchmark_source": None}
    smoke = sorted(REPORTS.glob("wsl-smoke-*.jsonl"), reverse=True)
    if smoke:
        with smoke[0].open(encoding="utf-8") as handle:
            response["smoke"] = [json.loads(line) for line in handle if line.strip()]
    summaries = sorted(REPORTS.glob("*/summary.csv"), reverse=True)
    if summaries:
        with summaries[0].open(encoding="utf-8-sig", newline="") as handle:
            response["benchmark"] = list(csv.DictReader(handle))
        response["benchmark_source"] = summaries[0].parent.name
    return response


class Api(BaseHTTPRequestHandler):
    def send(self, code, data, mime="application/json"):
        payload = json.dumps(data, ensure_ascii=False).encode() if mime=="application/json" else data
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path in ASSETS:
            filename, mime = ASSETS[self.path]
            return self.send(200, (ROOT / "static" / filename).read_bytes(), mime)
        if self.path == "/api/config":
            with lock:
                current = active["id"] if active else None
                custom = manual is not None
            return self.send(200, dict(cases=list(CASES), strategies=STRATEGIES,
                                       edges=EDGES, hosts=IPS, models=models_configured(), active=current, custom=custom))
        if self.path == "/api/injection":
            with lock:
                data = {"active":bool(manual),"busy":changing or bool(active)}
                if manual:
                    data.update(manual[1])
            return self.send(200, data)
        if self.path == "/api/runs":
            return self.send(200, history())
        if self.path.startswith("/api/runs/") and self.path.endswith("/report"):
            return self.analysis(self.path.split("/")[-2], generate=False)
        if self.path.startswith("/api/runs/"):
            run_id = self.path.rsplit("/", 1)[-1]
            with lock:
                current = (active | {"events": list(active["events"])}) if active and active["id"] == run_id else None
                if current is None and latest and latest["id"] == run_id:
                    current = latest
            result = current or read_record(run_id)
            return self.send(200, result) if result else self.send(404, {"error": "运行记录不存在。"})
        if self.path == "/api/evaluation":
            try:
                return self.send(200, evaluation())
            except (OSError, ValueError):
                return self.send(500, {"error": "评测文件暂时无法读取。"})
        return self.send(404, {"error": "接口不存在。"})

    def do_POST(self):
        if self.path.startswith("/api/runs/") and self.path.endswith("/report"):
            if self.headers.get_content_type() != "application/json":
                return self.send(415, {"error":"请求必须为 JSON。"})
            return self.analysis(self.path.split("/")[-2], generate=True)
        if self.path not in {"/api/run", "/api/runs", "/api/injection", "/api/injection/reset"} or self.headers.get_content_type() != "application/json":
            return self.send(404, {"error": "接口不存在。"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 6144:
                raise ValueError()
            data = json.loads(self.rfile.read(size))
            if self.path in ("/api/injection", "/api/injection/reset"):
                if not isinstance(data,dict):
                    raise ValueError()
                try:
                    plan = fault_plan(data.get("faults")) if self.path == "/api/injection" else None
                except ValueError as error:
                    return self.send(400, {"error":str(error)})
                return self.send(*change_injection(plan))
            case, strategy = data["case"], data["strategy"]
            if (case not in CASES and not (self.path == "/api/runs" and case == "custom")) or strategy not in STRATEGIES:
                raise ValueError()
        except (ValueError, TypeError, KeyError):
            return self.send(400, {"error": "请选择有效的场景和策略。"})
        symptom = data.get("symptom","")
        feedback = data.get("feedback","")
        prior_id = data.get("prior_run_id")
        if not all(isinstance(value,str) and len(value)<=240 for value in (symptom,feedback)):
            return self.send(400, {"error":"症状与反馈分别最多 240 字。"})
        prior = read_record(prior_id) if isinstance(prior_id,str) else None
        if prior_id is not None and (not prior or prior["phase"]!="completed" or prior["case"]!=case):
            return self.send(400, {"error":"请选择同一场景的一条已完成记录。"})
        if feedback.strip() and not prior:
            return self.send(400, {"error":"请先选择反馈对应的诊断记录。"})
        if prior and strategy=="rules":
            return self.send(422, {"error":"按反馈调整检测计划需要选择已配置的模型策略。"})
        symptom = symptom.strip() or (prior.get("symptom") if prior else None) or SYMPTOM
        configured = models_configured()
        required = {"rules": [], "7b_only": ["small"], "30b_only": ["large"],
                    "adaptive": ["small", "large"]}
        if not all(configured[tier] for tier in required[strategy]):
            return self.send(422, {"error": "该策略需要先配置对应的 vLLM 地址和模型 ID。"})
        try:
            record, done = begin(case,strategy,symptom,prior,feedback.strip())
        except ValueError as error:
            return self.send(409, {"error":str(error)})
        if record is None:
            return self.send(409, {"error": "已有诊断运行中，请稍后再试。"})
        if self.path == "/api/runs":
            return self.send(202, {"id": record["id"]})
        # Preserve synchronous responses for existing CLI and API consumers.
        done.wait()
        if record["phase"] == "completed":
            return self.send(200, record["result"])
        return self.send(503, {"error": record["error"]})

    def analysis(self, run_id, generate):
        run = read_record(run_id)
        if not run or run["phase"] != "completed":
            return self.send(404, {"error":"需要一条已经完成并保存的诊断记录。"})
        tier = model_tier()
        available = bool(tier and run["result"]["probes"])
        if not generate:
            try:
                return self.send(200, load_report(run) | {"model_available":available})
            except (OSError, ValueError):
                return self.send(500, {"error":"报告文件无法读取。"})
        if not available:
            return self.send(422, {"error":"深入分析需要配置 35B 模型，并且本次有实测证据。"})
        run_id = run["id"]
        with lock:
            if run_id in analyzing:
                return self.send(409, {"error":"这份报告正在生成。"})
            analyzing.add(run_id)
        try:
            report = deep_online_report(run, settings()["LARGE_MODEL_ID"])
            ANALYSES.mkdir(parents=True,exist_ok=True)
            path = report_path(run_id)
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
            temporary.replace(path)
        except (OSError, RuntimeError) as error:
            logger.warning("35B report transport failed for %s: %s", run_id, type(error).__name__)
            return self.send(503, {"error":"35B 模型接口暂不可达。实测记录仍可查看。"})
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            logger.warning("Report validation failed for %s: %s", run_id, type(error).__name__)
            return self.send(502, {"error":"35B 输出未通过报告格式或证据校验。实测记录仍可查看。"})
        finally:
            with lock:
                analyzing.discard(run_id)
        return self.send(200, report | {"model_available":True})


if __name__ == "__main__":
    port = int(os.environ.get("NETDIAG_PORT", "8000"))
    with ThreadingHTTPServer(("127.0.0.1", port), Api) as server:
        print(f"http://127.0.0.1:{port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            if manual and not active and not changing:
                manual[0].__exit__()


