import argparse
import csv
import json
import os
import sys
import time
from pathlib import Path
from diagnosis import complete, diagnose, settings
from lab import CASES, Lab

STRATEGIES=("rules","7b_only","30b_only","adaptive")

def run(case,strategy,emit=None,symptom=None,feedback=None,fast_verify=False):
    def phase(kind, **details):
        if emit is not None:
            emit(kind, **details)

    phase("baseline")
    with Lab() as lab:
        location=lab.inject(case)
        phase("injected", location=location)
        started=time.monotonic()
        phase("diagnosing")
        result=diagnose(lab,strategy,emit,symptom=symptom,feedback=feedback,fast_verify=fast_verify)
        elapsed=time.monotonic()-started
    phase("restoring", fault_type=result["fault_type"], location=result["location"])
    with Lab():
        pass
    return dict(case=case,strategy=strategy,seconds=round(elapsed,3),baseline_restored=True,
                expected=CASES[case][0],expected_location=location,**result)

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("command", choices=("run","check-models","benchmark","smoke"))
    ap.add_argument("--case",choices=CASES,default="web_error-1")
    ap.add_argument("--strategy",choices=STRATEGIES,default="rules")
    ap.add_argument("--full",action="store_true")
    ap.add_argument("--events", action="store_true", help="Stream JSONL progress for a single run")
    args=ap.parse_args()
    if args.command=="check-models":
        failed=False
        for tier in ("SMALL","LARGE"):
            try:
                answer=complete(tier,[{"role":"user","content":"Reply with OK."}])
                if not answer.strip():
                    raise ValueError("empty response")
                print(f"{tier}: inference response received")
            except Exception as exc:
                print(f"{tier}: {type(exc).__name__}")
                failed=True
        return int(failed)
    if args.command=="run":
        def stream(kind, **details):
            print(json.dumps(dict(kind=kind, **details)),flush=True)

        data=run(args.case,args.strategy,stream if args.events else None)
        for key in ("expected","expected_location"):
            del data[key]
        if args.events:
            stream("result", result=data)
        else:
            print(json.dumps(data))
        return 0
    cases=list(CASES) if args.full else [c for c in CASES if c.endswith("-1")]
    if args.command=="smoke":
        for case in cases:
            outcome=run(case,"rules")
            print(json.dumps(outcome),flush=True)
            if (outcome["fault_type"],outcome["location"])!=(outcome["expected"],outcome["expected_location"]):
                return 1
        return 0
    cfg=settings()
    if any(not cfg.get(f"{tier}_MODEL_{field}") for tier in ("SMALL","LARGE") for field in ("BASE_URL","ID")):
        print("Configure both vLLM endpoints before running the four-strategy benchmark.",file=sys.stderr)
        return 2
    folder=Path(os.environ.get("NETDIAG_REPORT_DIR", "reports"))/time.strftime("%Y%m%d-%H%M%S")
    folder.mkdir(parents=True)
    summary={}
    with (folder/"runs.jsonl").open("w",encoding="utf-8") as log:
        for strategy in STRATEGIES:
            rows=[]
            for case in cases:
                try:
                    row=run(case,strategy)
                except Exception as exc:
                    row=dict(case=case,strategy=strategy,error=type(exc).__name__)
                log.write(json.dumps(row)+"\n")
                log.flush()
                rows.append(row)
                print(strategy,case,row.get("fault_type",row.get("error")),flush=True)
            valid=[r for r in rows if "expected" in r]
            faulty=[r for r in valid if r["expected"]!="normal"]
            summary[strategy]=dict(attempted=len(rows), completed=len(valid),
                type_correct=sum(r["fault_type"]==r["expected"] for r in valid),
                fault_location_correct=sum(r["location"]==r["expected_location"] for r in faulty),
                fault_location_trials=len(faulty), unknown=sum(r["fault_type"]=="unknown" for r in valid),
                mean_seconds=round(sum(r["seconds"] for r in valid)/len(valid),3) if valid else None,
                probes=sum(len(r["probes"]) for r in valid),
                large_calls_runs=sum(r["model_calls"]["LARGE"]>0 for r in valid))
    with (folder/"summary.csv").open("w",encoding="utf-8",newline="") as handle:
        fields=["strategy",*next(iter(summary.values()))]
        table=csv.DictWriter(handle,fieldnames=fields)
        table.writeheader()
        table.writerows(dict(strategy=k,**v) for k,v in summary.items())
    print(folder)
    return 0

if __name__=="__main__":
    sys.exit(main())


