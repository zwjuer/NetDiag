import json
import os
import urllib.request
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from lab import LINK_IDS, SYMPTOM, path_links

from agent_engine import run_agent

def settings():
    pairs = {}
    path = Path(os.environ.get("NETDIAG_ENV_FILE", ".env"))
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                pairs[key.strip()] = value.strip().strip("'\x22")
    return pairs | dict(os.environ)

_usage = ContextVar("model_usage", default=None)


@contextmanager
def capture_usage():
    entries = []
    token = _usage.set(entries)
    try:
        yield entries
    finally:
        _usage.reset(token)


def complete(tier, messages, max_tokens=512, json_object=False):
    cfg = settings()
    base, model, key = (cfg.get(f"{tier}_MODEL_{field}") for field in ("BASE_URL","ID","API_KEY"))
    if not base or not model:
        raise RuntimeError(f"Missing {tier} vLLM URL or model ID")
    request = {"model":model,"messages":messages,"temperature":0,"max_tokens":max_tokens}
    if json_object:
        request["response_format"] = {"type":"json_object"}
    data = json.dumps(request).encode()
    headers={"Content-Type":"application/json"}
    if key:
        headers["Authorization"]="Bearer "+key
    with urllib.request.urlopen(urllib.request.Request(base.rstrip("/")+"/chat/completions",data,headers),timeout=45) as resp:
        response = json.load(resp)
    entries = _usage.get()
    if entries is not None:
        usage = response.get("usage") or {}
        keys = ("prompt_tokens", "completion_tokens", "total_tokens")
        entries.append({key: usage[key] for key in keys}
                       if all(type(usage.get(key)) is int for key in keys) else None)
    return response["choices"][0]["message"]["content"]

def summarize_findings(finish, findings, suggestion=""):
    primary = findings[0] if len(findings)==1 else {}
    kind = primary.get("type","multiple" if findings else "normal")
    evidence = sorted({item_id for item in findings for item_id in item["evidence"]})
    return finish(kind,primary.get("location"),evidence,suggestion) | {"findings":findings}


def survey_custom_network(probe):
    findings = []
    down = set()
    for edge in LINK_IDS:
        state = probe("ip_link", *edge.split(":"))
        if state.get("link_up") is False:
            down.add(edge)
            findings.append(dict(type="link_down",location=edge,evidence=[state["id"]]))
    for source,target,edge in [("h1","h3","s1:s2"),("h3","h4","s2:s3")]:
        if down.intersection(path_links(source,target)):
            continue
        observed = probe("ping",source,target)
        kind, ids = None, [observed["id"]]
        if observed["loss"] == 100:
            state = probe("ip_link", *edge.split(":"))
            ids.append(state["id"])
            admin = state.get("link_up")
            kind = "link_down" if admin is False else "packet_loss" if admin is True else None
        elif observed["loss"]:
            kind = "packet_loss"
        elif (observed["rtt"] or 0) >= 18:
            kind = "high_latency"
        if kind:
            findings.append(dict(type=kind,location=edge,evidence=ids))
    for tool, host, kind, service in [("dig","h3","dns_error","dns"),("curl","h4","web_error","http")]:
        observed = probe(tool,host,host)
        if not observed["ok"]:
            findings.append(dict(type=kind,location=f"{host}/{service}",evidence=[observed["id"]]))
    return findings

def diagnose(lab, strategy, emit=None, multiple=False, symptom=None, feedback=None, fast_verify=False):
    logs, events = [], []
    calls = {"SMALL":0,"LARGE":0}
    def notify(kind, **details):
        if emit is not None:
            emit(kind, **details)

    def probe(name,source,target):
        probe_id = len(logs) + 1
        notify("probe_started", id=probe_id, name=name, source=source, target=target)
        result = dict(lab.probe(name,source,target), id=probe_id)
        logs.append(result)
        notify("probe", probe=result)
        return result
    def finish(kind,location=None,evidence=None,suggestion=""):
        return dict(fault_type=kind, location=location, evidence=evidence or [],
                    suggestion=suggestion, probes=logs, events=events, model_calls=calls)

    if strategy=="rules" and multiple:
        findings = survey_custom_network(probe)
        return summarize_findings(finish,findings)
    if strategy=="rules":
        for source,target,edge in [("h1","h3","s1:s2"),("h3","h4","s2:s3")]:
            a=probe("ping",source,target)
            if a["loss"]==100:
                state = probe("ip_link", *edge.split(":"))
                if state.get("link_up") is False:
                    return finish("link_down", edge, [len(logs)-1, len(logs)])
                if state.get("link_up") is True:
                    return finish("packet_loss", edge, [len(logs)-1, len(logs)])
                return finish("unknown", evidence=[len(logs)-1, len(logs)])
            if a["loss"]:
                return finish("packet_loss",edge,[len(logs)])
            if (a["rtt"] or 0)>40:
                return finish("high_latency",edge,[len(logs)])
        dns=probe("dig","h1","h3")
        web=probe("curl","h1","h4")
        if not dns["ok"] and web["ok"]:
            return finish("dns_error","h3/dns",[3,4])
        if dns["ok"] and not web["ok"]:
            return finish("web_error","h4/http",[3,4])
        return finish("normal" if dns["ok"] and web["ok"] else "unknown",evidence=[1,2,3,4])

    with capture_usage() as usage:
        result = run_agent(strategy, symptom or SYMPTOM, feedback, probe, notify, finish,
                           logs, events, calls, complete, fast_verify=fast_verify, multiple=multiple)
    result["usage"] = usage
    if not (multiple and fast_verify and logs):
        return result

    def observe_once(name,source,target):
        existing = next((row for row in reversed(logs)
                         if (row["name"],row["source"],row["target"]) == (name,source,target)
                         and row.get("status") != "timeout"),None)
        return existing if existing is not None else probe(name,source,target)

    notify("agent_plan",message="分别复核其余链路及 DNS、HTTP 服务，检查是否有并存故障。")
    verified = {item["location"]:item for item in result.get("findings",[])}
    for item in survey_custom_network(observe_once):
        previous = verified.get(item["location"])
        if previous and previous["type"] == item["type"]:
            item["evidence"] = sorted(set(previous["evidence"]) | set(item["evidence"]))
        verified[item["location"]] = item
    if not verified:
        return result
    findings = list(verified.values())
    notify("agent_assessment",message=f"复核完成，已确认 {len(findings)} 处故障。")
    if findings == result.get("findings"):
        return result
    advice = "逐一处理已确认的位置，再分别复测链路连通性和相应服务。"
    return summarize_findings(finish,findings,advice) | {"decision_source":"verified_observations", "usage":usage}
