import os
import unittest

import _path  # noqa: F401
from engram.transcript import gate, parse
from engram.transcript.parse import Event

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "transcripts")
n = 0


def call(name, **inp):
    global n
    n += 1
    return Event("tool_call", name=name, id=f"t{n}", input=inp)


def res(c, err=False):
    return Event("tool_result", id=c.id, is_error=err, text="x")


def prompt(t):
    return Event("prompt", text=t)


def run(*pairs):
    """pairs of (call, is_error) -> events"""
    ev = []
    for c, err in pairs:
        ev += [c, res(c, err)]
    return ev


class FixtureGateTest(unittest.TestCase):
    def check(self, rel, expect_pass, expect_signals):
        ok, sig = gate.passes(parse.parse_session(os.path.join(FIX, rel)))
        self.assertEqual(set(sig), expect_signals, sig)
        self.assertEqual(ok, expect_pass)

    def test_error_recovery_fixture_passes(self):
        self.check("error_recovery/d9243d7c-1726-4da8-acae-f62e59181d93.jsonl", True, {"error_recovery"})

    def test_tomllib_fixture_passes(self):
        # Failure and fix share read_cfg.py; engram's own CLI calls are ignored.
        self.check("skill_note_find/0953ac6d-0513-4e99-a6ae-da6ad16ec9e0.jsonl", True, {"error_recovery"})

    def test_headless_fixture_has_no_signal(self):
        self.check("headless_subagent/9a2303bc-3eae-47d2-9250-3107d302ce5c.jsonl", False, set())


class SignalTest(unittest.TestCase):
    def test_error_without_recovery_is_not_a_signal(self):
        ev = run((call("Bash", command="make deploy"), True), (call("Bash", command="ls src/"), False))
        self.assertNotIn("error_recovery", gate.signals(ev))

    def test_recovery_on_same_file(self):
        ev = run((call("Edit", file_path="app/main.py"), True), (call("Edit", file_path="app/main.py"), False))
        self.assertIn("error_recovery", gate.signals(ev))

    def test_correction(self):
        for t in ["no, use the other bucket", "That's wrong", "please revert that", "actually keep v2", "undo it"]:
            with self.subTest(t=t):
                self.assertIn("correction", gate.signals([prompt(t)]))
        for t in ["now add tests", "know what? ship it", "is this not obvious"]:
            with self.subTest(t=t):
                self.assertNotIn("correction", gate.signals([prompt(t)]))

    def test_infra_files(self):
        for f in ["infra/cognito.tf", "Dockerfile", "svc/Dockerfile.prod", ".github/workflows/ci.yml",
                  "app/auth/oidc.py", "app/auth/views.py", "deploy/values.yaml", ".env.example", "policies/iam-role.json"]:
            with self.subTest(f=f):
                self.assertEqual(gate.signals(run((call("Write", file_path=f), False)))["infra_files"], [f])
        for f in ["src/app.py", "README.md", "docs/authors.md", "lib/policyholder.py"]:
            with self.subTest(f=f):
                self.assertNotIn("infra_files", gate.signals(run((call("Write", file_path=f), False))))

    def test_reading_infra_is_not_touching_it(self):
        self.assertNotIn("infra_files", gate.signals(run((call("Read", file_path="main.tf"), False))))

    def test_repeated(self):
        ev = run(*[(call("Edit", file_path="a.py"), False)] * 1, (call("Edit", file_path="a.py"), False),
                 (call("Edit", file_path="a.py"), False))
        self.assertEqual(gate.signals(ev)["repeated"], ["file x3: a.py"])

    def test_dependency(self):
        self.assertIn("dependency", gate.signals(run((call("Bash", command="pip install httpx"), False))))
        self.assertIn("dependency", gate.signals(run((call("Edit", file_path="web/package.json"), False))))
        self.assertNotIn("dependency", gate.signals(run((call("Bash", command="npm install"), False))))

    def test_bash_writes_count_as_file_changes(self):
        cases = {
            "cat > infra/main.tf <<'EOF'\nresource x\nEOF": "infra/main.tf",
            "echo httpx >> requirements.txt": "requirements.txt",
            "sed -i 's/a/b/' .github/workflows/ci.yml && git diff": ".github/workflows/ci.yml",
            "cp -f tmpl/Dockerfile svc/Dockerfile": "svc/Dockerfile",
            "printf x | tee -a deploy/values.yaml": "deploy/values.yaml",
        }
        for cmd, f in cases.items():
            with self.subTest(cmd=cmd[:20]):
                self.assertEqual(gate._written(call("Bash", command=cmd)), [f])
        self.assertEqual(gate._written(call("Bash", command="make 2>&1 >/dev/null; ls -la; a=$((1>2))")), [])

    def test_heredoc_bodies_and_code_are_not_writes(self):
        cmd = ("cat > tests/test_x.py <<'EOF'\ncases = {'cat > infra/main.tf': 1}\ndef f(a) -> str:\n    x = a >= b\nEOF\n"
               "python3 - <<EOF2\nopen('Dockerfile', 'w')\nprint(1 > 0)\nEOF2\necho done")
        self.assertEqual(gate._written(call("Bash", command=cmd)), ["tests/test_x.py"])

    def test_long_by_tool_calls(self):
        ev = run(*[(call("Read", file_path=f"f{i}.py"), False) for i in range(gate.LONG_CALLS)])
        self.assertIn("long", gate.signals(ev))

    def test_long(self):
        self.assertIn("long", gate.signals([prompt(f"step {i}") for i in range(gate.LONG_PROMPTS)]))

    def test_engram_cli_calls_ignored(self):
        cli = "python3 \"/x/src/engram/cli.py\" write-card"
        ev = run((call("Bash", command=cli), True), (call("Bash", command=cli), False))
        self.assertEqual(gate.signals(ev), {})

    def test_scoring(self):
        weak = run((call("Bash", command="pip install httpx"), False))
        self.assertEqual(gate.passes(weak)[0], False)
        strong = weak + run((call("Write", file_path="main.tf"), False))
        self.assertEqual(gate.passes(strong)[0], True)


if __name__ == "__main__":
    unittest.main()
