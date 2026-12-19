import json
import os
import urllib.request
from pathlib import Path
from lab import SYMPTOM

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
        return json.load(resp)["choices"][0]["message"]["content"]

def diagnose(lab, strategy, emit=None, multiple=False, symptom=None, feedback=None):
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
        findings = []
        for source,target,edge in [("h1","h3","s1:s2"),("h3","h4","s2:s3")]:
            observed = probe("ping",source,target)
            kind, ids = None, [len(logs)]
            if observed["loss"] == 100:
                state = probe("ip_link", *edge.split(":"))
                ids.append(len(logs))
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
                findings.append(dict(type=kind,location=f"{host}/{service}",evidence=[len(logs)]))
        primary = findings[0] if len(findings)==1 else {}
        kind = primary.get("type","multiple" if findings else "normal")
        return finish(kind,primary.get("location"),[i for item in findings for i in item["evidence"]]) | {"findings": findings}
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

    return run_agent(strategy, symptom or SYMPTOM, feedback, probe, notify, finish,
                     logs, events, calls, complete)

