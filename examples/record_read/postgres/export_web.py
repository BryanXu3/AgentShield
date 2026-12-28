"""Publish the checked, aggregate order outcomes as an offline JavaScript constant."""

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
from examples.record_read.postgres import verify  # noqa: E402

ASSET = ROOT / "web" / "orders-data.js"


def export():
    data = json.loads((HERE / "results.json").read_bytes())
    verify.validate(data)
    body = json.dumps(data, indent=2, ensure_ascii=True)
    return ("window.ORDER_READS = " + body + ";\n").encode()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")
    args = parser.parse_args()
    contents = export()
    if args.write:
        ASSET.write_bytes(contents)
    if ASSET.read_bytes() != contents:
        raise SystemExit("Order snapshot differs from the checked observations")
    print("Order snapshot matches 10 database cases and 11 isolated controls.")
