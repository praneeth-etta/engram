"""Decide in plain code whether a session has enough signal to be worth distilling (HANDOFF.md section 6).

Each detector returns evidence strings. The session passes when the weighted score reaches PASS_SCORE.
Weights and thresholds are tunables, to revisit after real use.
"""
import re
import shlex

WEIGHTS = {"error_recovery": 2, "correction": 2, "infra_files": 2, "repeated": 1, "dependency": 1, "long": 1}
PASS_SCORE = 2
REPEAT_MIN = 3          # same file edited, or same command run, this many times
LONG_PROMPTS = 15       # typed prompts in the main session
LONG_EDITS = 20         # files written, through edit tools or Bash
LONG_CALLS = 40         # tool calls of any kind

EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
_CORRECTION = re.compile(
    r"^(no|nope|wrong|undo|revert|stop)\b|that'?s (not|wrong)|not what i|\bactually\b|\brevert\b|\bundo\b|"
    r"\bdon'?t do that\b|\bwhy did you\b", re.I)
_INFRA = re.compile(
    r"(\.tf|\.tfvars|\.hcl)$|(^|/)Dockerfile[^/]*$|(^|/)docker-compose[^/]*\.ya?ml$|(^|/)\.github/workflows/|"
    r"\.gitlab-ci\.ya?ml$|(^|/)Jenkinsfile$|(^|/)(k8s|kubernetes|helm|charts|deploy|infra|terraform|cloudformation)/|"
    r"(^|/)serverless\.ya?ml$|(^|/)Chart\.yaml$|(^|/)\.env\.(example|sample|template)$|"
    r"(^|[/_.-])(iam|policy|policies|auth|oauth2?|oidc|saml|sso|cognito|keycloak|okta)([/_.-]|$)", re.I)
_DEP_FILES = re.compile(
    r"(^|/)(requirements[^/]*\.txt|pyproject\.toml|package\.json|go\.mod|Cargo\.toml|Gemfile|pom\.xml|build\.gradle)$")
_DEP_CMD = re.compile(
    r"\b(pip3? install|uv (add|pip install)|poetry add|npm (install|i) \S|yarn add|pnpm add|cargo add|go get|"
    r"gem install|bundle add|composer require|dotnet add \S+ package)\b")
_ENGRAM_CLI = "/src/engram/cli.py"


_HEREDOC = re.compile(r"""<<-?\s*(['"]?)(\w+)\1[^\n]*\n.*?\n[ \t]*\2[ \t]*(?=\n|$)""", re.S)
_PATH = r"""(["']?)([\w~./+-]*[\w/])\1"""   # path-shaped: no ':' '=' or other code punctuation at the end
_REDIRECT = re.compile(r"(?:^|\s)\d?>>?\s*" + _PATH + r"(?=$|[\s;&|)])", re.M)
_TEE = re.compile(r"\btee\s+(?:-a\s+)?" + _PATH)
_SED_I = re.compile(r"""\bsed\s+-i\S*\s+(?:'[^']*'|"[^"]*"|\S+)\s+""" + _PATH)
_CP_MV = re.compile(r"\b(?:cp|mv)\s+(?:-\S+\s+)*\S+\s+" + _PATH)


def _strip_heredocs(cmd):
    """Keep the line that opens a heredoc, drop its body: bodies are data, not commands."""
    return _HEREDOC.sub(lambda m: m.group(0).split("\n", 1)[0], cmd)


def _file(call):
    return call.input.get("file_path") or call.input.get("notebook_path") or ""


def _written(call):
    """Files a tool call writes: edit tools directly, Bash through redirects, tee, sed -i, cp, mv."""
    if call.name in EDIT_TOOLS:
        f = _file(call)
        return [f] if f else []
    if call.name != "Bash":
        return []
    cmd = _strip_heredocs(call.input.get("command", ""))
    found = [m[1] for rx in (_REDIRECT, _TEE, _SED_I, _CP_MV) for m in rx.findall(cmd)]
    return [f for f in found if not f.startswith("/dev/")]


def _targets(call):
    """What a tool call acts on, for matching a failure to a later success."""
    if call.name == "Bash":
        cmd = call.input.get("command", "")
        try:
            words = shlex.split(cmd)
        except ValueError:
            words = cmd.split()
        paths = {w.rstrip(";&|") for w in words if ("/" in w or "." in w) and not w.startswith("-")}
        return paths | {cmd.strip()}
    f = _file(call)
    return {f} if f else set()


def _own(call):
    return call.name == "Bash" and _ENGRAM_CLI in call.input.get("command", "")


def signals(events):
    """Map of signal name to evidence list, for the signals that fired."""
    calls = {e.id: e for e in events if e.kind == "tool_call" and not _own(e)}
    results = [(calls[e.id], e) for e in events if e.kind == "tool_result" and e.id in calls]
    out = {}

    rec = []
    for i, (call, res) in enumerate(results):
        if not res.is_error:
            continue
        t = _targets(call)
        for later_call, later in results[i + 1:]:
            if not later.is_error and later_call.name == call.name and t & _targets(later_call):
                rec.append(f"{call.name} failed, later succeeded: {sorted(t & _targets(later_call))[0][:80]}")
                break
    if rec:
        out["error_recovery"] = rec

    prompts = [e.text for e in events if e.kind == "prompt" and e.agent is None]
    corr = [p[:80] for p in prompts if _CORRECTION.search(p)]
    if corr:
        out["correction"] = corr

    written = [f for c in calls.values() for f in _written(c)]
    infra = sorted({f for f in written if _INFRA.search(f)})
    if infra:
        out["infra_files"] = infra

    counts = {}
    for f in written:
        counts[("file", f)] = counts.get(("file", f), 0) + 1
    for c in calls.values():
        if c.name == "Bash":
            k = ("cmd", c.input.get("command", "").strip())
            counts[k] = counts.get(k, 0) + 1
    rep = [f"{kind} x{n}: {what[:80]}" for (kind, what), n in counts.items() if n >= REPEAT_MIN and what]
    if rep:
        out["repeated"] = rep

    dep = sorted({f for f in written if _DEP_FILES.search(f)})
    dep += [c.input.get("command", "")[:80] for c in calls.values()
            if c.name == "Bash" and _DEP_CMD.search(c.input.get("command", ""))]
    if dep:
        out["dependency"] = dep

    if len(prompts) >= LONG_PROMPTS or len(written) >= LONG_EDITS or len(calls) >= LONG_CALLS:
        out["long"] = [f"{len(prompts)} prompts, {len(written)} files written, {len(calls)} tool calls"]
    return out


def score(sig):
    return sum(WEIGHTS[k] for k in sig)


def passes(events):
    """(passed, signals) for a parsed session."""
    sig = signals(events)
    return score(sig) >= PASS_SCORE, sig
