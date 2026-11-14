"""M0 spike only. Appends the raw hook payload plus context to dumps/hooks.dump.jsonl.

Behaviour per experiment is chosen by dumps/spike.json (optional), e.g.
  {"start_stdout": "TOKEN", "start_system_message": "TOKEN",
   "spawn_worker": true, "end_ticks": true}
Always exits 0.
"""
import json, os, sys, time, subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DUMPS = os.path.join(ROOT, "dumps")
OUT = os.path.join(DUMPS, "hooks.dump.jsonl")


def append(rec):
    with open(OUT, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")
        f.flush()


def main():
    event = sys.argv[1] if len(sys.argv) > 1 else "?"
    if os.environ.get("ENGRAM_DISTILLING") == "1":
        append({"event": event, "t": time.time(), "guarded_exit": True})  # 4b: proves guard path ran
        return
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw)
    except Exception:
        payload = {"_unparsed": raw}
    try:
        with open(os.path.join(DUMPS, "spike.json"), encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        cfg = {}
    env = {k: os.environ.get(k) for k in (
        "CLAUDE_PLUGIN_ROOT", "CLAUDE_PLUGIN_DATA", "CLAUDE_PROJECT_DIR",
        "CLAUDE_ENV_FILE", "ENGRAM_DISTILLING", "CLAUDE_CODE_ENTRYPOINT", "CLAUDECODE")}
    append({"event": event, "t": time.time(), "pid": os.getpid(), "ppid": os.getppid(),
            "argv": sys.argv, "env": env, "payload": payload})

    if event == "SessionStart":
        if cfg.get("spawn_worker"):
            log = open(os.path.join(DUMPS, "worker.log"), "a")
            subprocess.Popen([sys.executable, "-c",
                "import time,os;open(%r,'a').write('worker start %%f pid %%d\\n'%%(time.time(),os.getpid()));"
                "time.sleep(%d);open(%r,'a').write('worker done %%f\\n'%%time.time())"
                % (os.path.join(DUMPS, "worker.log"), int(cfg.get("worker_sleep", 20)), os.path.join(DUMPS, "worker.log"))],
                stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True, close_fds=True)
            append({"event": "worker_spawned", "t": time.time()})
        if cfg.get("start_system_message"):
            print(json.dumps({"systemMessage": cfg["start_system_message"]}))
        elif cfg.get("start_stdout"):
            print(cfg["start_stdout"])

    if event == "SessionEnd" and cfg.get("end_ticks"):
        t0 = time.time()
        while time.time() - t0 < 10:
            time.sleep(0.25)
            append({"event": "SessionEnd_tick", "elapsed": round(time.time() - t0, 3)})


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
