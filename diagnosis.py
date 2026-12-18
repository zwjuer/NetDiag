import json
import os
import urllib.request
from pathlib import Path
from lab import EDGES, IPS, SYMPTOM, TYPES

BACKBONE = {"s1:s2", "s2:s3"}


def validated_findings(action, observations):
    findings = action.get("findings")
    if not isinstance(findings, list) or len(findings)>4:
        return None
    seen = set()
    for item in findings:
        kind, location, ids = item["type"],item["location"],item["evidence"]
        if kind in ("link_down","packet_loss","high_latency"):
            valid = location in BACKBONE
        else:
            valid = (kind,location) in {("dns_error","h3/dns"),("web_error","h4/http")}
        if not valid or location in seen or not isinstance(ids,list) or not ids:
            return None
        if not all(type(i) is int and 0<i<=len(observations) for i in ids):
            return None
        seen.add(location)
    if not findings:
        tested = {(p["name"],p["target"]) for p in observations if p["ok"]}
        if not {("ping","h3"),("ping","h4"),("dig","h3"),("curl","h4")} <= tested:
            return None
    return [{"type":item["type"],"location":item["location"],"evidence":item["evidence"]} for item in findings]

def settings():
    pairs = {}
    if Path(".env").exists():
        for line in Path(".env").read_text(encoding="utf-8-sig").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                pairs[key.strip()] = value.strip().strip("'\x22")
    return pairs | dict(os.environ)

def complete(tier, messages):
    cfg = settings()
    base, model, key = (cfg.get(f"{tier}_MODEL_{field}") for field in ("BASE_URL","ID","API_KEY"))
    if not base or not model:
        raise RuntimeError(f"Missing {tier} vLLM URL or model ID")
    data=json.dumps({"model":model,"messages":messages,"temperature":0,"max_tokens":512}).encode()
    headers={"Content-Type":"application/json"}
    if key:
        headers["Authorization"]="Bearer "+key
    with urllib.request.urlopen(urllib.request.Request(base.rstrip("/")+"/chat/completions",data,headers),timeout=45) as resp:
        return json.load(resp)["choices"][0]["message"]["content"]

def diagnose(lab, strategy, emit=None, multiple=False):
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

    plans={"7b_only":[("SMALL",6)],"30b_only":[("LARGE",6)],"adaptive":[("SMALL",3),("LARGE",6)]}
    for tier, cap in plans[strategy]:
        if tier=="LARGE" and strategy=="adaptive":
            events.append("7B → 30B: no supported 7B result; retaining observations")
            notify("model_switch", evidence_count=len(logs))
        for _ in range(cap-len(logs)+2):
            context = dict(symptom=SYMPTOM,edges=EDGES,observations=logs,remaining=cap-len(logs))
            messages=[{"role":"system","content":
                'Return raw JSON: {"tool":"ping|dig|curl|ip_link|iperf3","source":"h1","target":"h3"} '
                'or {"fault_type":"...","location":"...","evidence":[1],"suggestion":"..."}. '
                'IDs: use a:b for links, h3/dns and h4/http for services, null for normal. '
                'Use ping h1->h3 and h3->h4 to isolate the links; dig target h3, curl target h4. '
                'ip_link takes endpoints s1->s2 or s2->s3; iperf3 targets h4. '
                'Use independent evidence for service failures. Types: '+", ".join(TYPES)+', or unknown.'},
                {"role":"user","content":json.dumps(context)}]
            calls[tier]+=1
            if multiple:
                messages[0]["content"] += (
                    ' Consider independent faults. Diagnose both backbone links and both services. '
                    'For service isolation use dig h3->h3 and curl h4->h4. '
                    'Your final JSON must use {"findings":[{"type":"dns_error","location":"h3/dns","evidence":[3]}]}. '
                    'An empty findings list means healthy. List only findings supported by collected evidence.'
                )
            notify("model", tier=tier, attempt=calls[tier])
            try:
                action=json.loads(complete(tier,messages))
                if "tool" in action and len(logs)<cap:
                    probe(action["tool"],action["source"],action["target"])
                elif multiple:
                    findings = validated_findings(action, logs)
                    if findings is not None:
                        primary = findings[0] if len(findings)==1 else {}
                        kind = primary.get("type","multiple" if findings else "normal")
                        ids = sorted({i for item in findings for i in item["evidence"]})
                        return finish(kind, primary.get("location"), ids) | {"findings":findings}
                elif action.get("fault_type") in TYPES:
                    kind=action["fault_type"]
                    ids=action.get("evidence")
                    loc=action.get("location")
                    expected={"normal":[None],"dns_error":["h3/dns"],"web_error":["h4/http"]}.get(kind,["s1:s2","s2:s3"])
                    if loc in expected and isinstance(ids,list) and ids and all(type(i)==int and 0<i<=len(logs) for i in ids):
                        detected=[logs[i-1] for i in ids]
                        if kind in ("dns_error","web_error","normal") and not {"dig","curl"} <= {a["name"] for a in detected}:
                            continue
                        return finish(kind,loc,ids,str(action.get("suggestion",""))[:500])
            except (ValueError,KeyError,TypeError,AttributeError):
                continue
            except (RuntimeError,OSError) as e:
                events.append(f"{tier}: {type(e).__name__}")
                notify("model_error", tier=tier, error=type(e).__name__)
                break
    return finish("unknown")
