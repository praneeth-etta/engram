"""Run the distil prompt over the golden set. SPENDS MODEL USAGE: one headless claude call per case.

Run by hand only, after the developer agrees:
    python3 tests/golden/run_golden.py [--model sonnet] [--out DIR] [case ...]
Unit tests never run this file.
"""
import argparse
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import golden  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROMPT = os.path.join(ROOT, "prompts", "distill.md")

# Same task the /engram:review skill gives its subagent.
TASK = """Read the instructions in `{prompt}` and follow them exactly.
The digest file is `{digest}`.
Existing cards for this project:
{context}"""


def run_case(case, model):
    task = TASK.format(prompt=PROMPT, digest=case["digest"], context=case["context"] or "none")
    env = dict(os.environ, ENGRAM_DISTILLING="1")
    t0 = time.time()
    r = subprocess.run(["claude", "-p", "--model", model, "--allowedTools", "Read", "--output-format", "json", task],
                       capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, timeout=600)
    try:
        out = json.loads(r.stdout)
    except ValueError:
        out = {"result": r.stdout, "is_error": True}
    reply = (out.get("result") or "").strip()
    return {"case": case["name"], "reply": reply, "problems": golden.check(case["expect"], reply),
            "cost_usd": out.get("total_cost_usd"), "seconds": round(time.time() - t0, 1), "exit": r.returncode}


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
