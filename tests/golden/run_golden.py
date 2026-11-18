"""Run the distil prompt over the golden set. SPENDS MODEL USAGE: one headless claude call per case.

Run by hand only, after the developer agrees:
    python3 tests/golden/run_golden.py [--model sonnet] [--out DIR] [case ...]
Unit tests never run this file.
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "src"))
import golden  # noqa: E402
from engram import distil  # noqa: E402


def run_case(case, model):
    t0 = time.time()
    context = [case["context"]] if case["context"] else []
    r = distil.run_claude(distil.build_task(case["digest"], context), model)
    problems = ([r["error"]] if r["error"] else []) + golden.check(case["expect"], r["reply"])
    return {"case": case["name"], "reply": r["reply"], "problems": problems,
            "cost_usd": r["cost_usd"], "seconds": round(time.time() - t0, 1), "exit": r["exit"]}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--model", default="sonnet")
    p.add_argument("--out", help="write full results as JSON here")
    p.add_argument("cases", nargs="*")
    a = p.parse_args()
    cases = [c for c in golden.load_cases() if not a.cases or c["name"] in a.cases]
    results = []
    for c in cases:
        res = run_case(c, a.model)
        results.append(res)
        status = "PASS" if not res["problems"] else "FAIL: " + "; ".join(res["problems"])
        print(f"{res['case']:<22} {status}   (${res['cost_usd']}, {res['seconds']}s)", flush=True)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=2)
    passed = sum(not r["problems"] for r in results)
    print(f"{passed}/{len(results)} passed, total ${sum(r['cost_usd'] or 0 for r in results):.3f}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
