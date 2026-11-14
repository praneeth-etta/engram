"""SessionEnd hook: append the ended session to the queue. Nothing else; the budget is about 1.5 s.

Standard library only, no engram imports. Exits 0 with no output whatever happens.
"""
import os
import sys


def main():
    if os.environ.get("ENGRAM_DISTILLING") == "1":
        return
    import json
    import time
    data_dir = os.environ.get("CLAUDE_PLUGIN_DATA")
    if not data_dir:
        return
    payload = json.loads(sys.stdin.read())
    entry = {k: payload.get(k) for k in ("session_id", "transcript_path", "cwd", "reason")}
    if not entry["session_id"] or not entry["transcript_path"]:
        return
    entry["t"] = time.time()
    os.makedirs(data_dir, exist_ok=True)
    with open(os.path.join(data_dir, "queue.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        pass
    sys.exit(0)
