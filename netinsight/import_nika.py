"""Import verified observations exported from a NIKA case."""
import argparse
import json
from pathlib import Path
from urllib.parse import urlparse

from replay import DATA

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    item = json.loads(args.file.read_text(encoding="utf-8-sig"))
    source = urlparse(item["source"])
    if source.scheme != "https" or not (
        source.netloc == "github.com" and source.path.startswith("/sands-lab/nika") or
        source.netloc == "huggingface.co" and source.path.startswith("/datasets/nika-bench/") or
        source.netloc == "zenodo.org" and source.path.rstrip("/") == "/records/17971675"
    ):
        parser.error("source must link to the original NIKA case or capture")
    ids = set()
    for obs in item["observations"]:
        if obs["id"] in ids or not obs.get("tool") or "output" not in obs:
            parser.error("each observation needs an id, tool and original output")
        ids.add(obs["id"])
    if not ids or not item.get("name"):
        parser.error("case name and observations are required")
    DATA.mkdir(exist_ok=True)
    dst = DATA / f"{args.file.stem}.json"
    with dst.open("x",encoding="utf-8") as handle:
        json.dump(item, handle, ensure_ascii=False, indent=2)

if __name__ == "__main__":
    main()

