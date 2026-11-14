"""SessionStart hook: gate and condense queued sessions, then maybe show one line to the user.

The line goes out as JSON systemMessage, which the user sees and the model does not (HANDOFF.md
section 12). Plain stdout would go into the model's context, so nothing else is ever printed.
Exits 0 whatever happens; internal errors go to errors.log in the data directory.
"""
import os
import sys


def main():
    if os.environ.get("ENGRAM_DISTILLING") == "1":
        return
    data_dir = os.environ.get("CLAUDE_PLUGIN_DATA")
    if not data_dir:
        return
    try:
        sys.stdin.read()  # payload not needed yet; drain it
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
        from engram import pipeline
        msg = pipeline.on_session_start(data_dir)
    except BaseException:
        import time
        import traceback
        try:
            os.makedirs(data_dir, exist_ok=True)
            with open(os.path.join(data_dir, "errors.log"), "a", encoding="utf-8") as f:
                f.write(f"--- {time.strftime('%Y-%m-%dT%H:%M:%S')} session_start\n{traceback.format_exc()}")
        except BaseException:
            pass
        return
    if msg:
        import json
        sys.stdout.write(json.dumps({"systemMessage": msg}) + "\n")


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        pass
    sys.exit(0)
