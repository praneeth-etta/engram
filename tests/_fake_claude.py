"""A stand-in `claude` executable for tests, so no test ever calls a model.

install(dir) writes <dir>/bin/claude and returns the bin dir to put first on PATH. The fake appends
{argv, cwd, ENGRAM_DISTILLING} to $FAKE_CLAUDE_LOG, sleeps $FAKE_CLAUDE_SLEEP seconds, and prints the
JSON that `claude -p --output-format json` prints, with $FAKE_CLAUDE_REPLY as the result.
`claude -p /usage` prints $FAKE_CLAUDE_USAGE instead (default: 10% of the week used) and is not logged, so
counting the log counts distil calls only.
"""
import os
import stat
import sys

SCRIPT = '''#!{python}
import json, os, sys, time
if sys.argv[1:] == ["-p", "/usage"]:   # plan usage: no model call, no cost
    print(os.environ.get("FAKE_CLAUDE_USAGE", "Current session: 1% used\\nCurrent week (all models): 10% used"))
    sys.exit(0)
log = os.environ.get("FAKE_CLAUDE_LOG")
if log:
    with open(log, "a") as f:
        f.write(json.dumps({{"argv": sys.argv[1:], "cwd": os.getcwd(),
                            "distilling": os.environ.get("ENGRAM_DISTILLING")}}) + "\\n")
time.sleep(float(os.environ.get("FAKE_CLAUDE_SLEEP", "0")))
reply = os.environ.get("FAKE_CLAUDE_REPLY", '{{"cards": []}}')
print(json.dumps({{"type": "result", "is_error": False, "result": reply, "total_cost_usd": 0.001}}))
'''


def install(base):
    bin_dir = os.path.join(base, "bin")
    os.makedirs(bin_dir, exist_ok=True)
    path = os.path.join(bin_dir, "claude")
    with open(path, "w") as f:
        f.write(SCRIPT.format(python=sys.executable))
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
    return bin_dir
