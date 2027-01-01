import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from cronxray.cli import main

EXAMPLES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "examples")


def run(args, stdin=None):
    out, err = io.StringIO(), io.StringIO()
    old_stdin = None
    import sys

    if stdin is not None:
        old_stdin = sys.stdin
        sys.stdin = io.StringIO(stdin)
    try:
        with redirect_stdout(out), redirect_stderr(err):
            code = main(args)
    finally:
        if old_stdin is not None:
            sys.stdin = old_stdin
    return code, out.getvalue(), err.getvalue()


class CheckCliTest(unittest.TestCase):
    def test_examples_json(self):
        messy = os.path.join(EXAMPLES, "messy.crontab")
        code, out, err = run(["check", messy, "--format", "json", "--no-file-check", "--no-color"])
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertEqual(data["summary"]["error"], 2)
        rules = {f["rule"] for f in data["findings"]}
        for rule in ["CRON002", "CRON003", "CRON004", "CRON006", "CRON007", "CRON008",
                     "CRON010", "CRON011", "CRON012", "CRON016"]:
            self.assertIn(rule, rules)
        # CRON008 line 3, CRON010 line 23
        by_rule = {f["rule"]: f for f in data["findings"]}
        self.assertEqual(by_rule["CRON008"]["line"], 3)
        self.assertEqual(by_rule["CRON010"]["line"], 23)
        self.assertEqual(err, "")

    def test_fail_on(self):
        messy = os.path.join(EXAMPLES, "messy.crontab")
        code, _, _ = run(["check", messy, "--no-file-check", "--fail-on", "never", "--no-color"])
        self.assertEqual(code, 0)
        code, _, _ = run(["check", messy, "--no-file-check", "--fail-on", "error", "--no-color"])
        self.assertEqual(code, 1)

    def test_clean_file_exit_zero(self):
        with tempfile.NamedTemporaryFile("w", suffix=".cron", delete=False) as fh:
            fh.write('MAILTO=""\n0 2 * * * /bin/true >/dev/null 2>&1\n')
            path = fh.name
        try:
            code, out, _ = run(["check", path, "--lang", "zh", "--no-color"])
            self.assertEqual(code, 0)
            self.assertIn("未发现问题", out)
        finally:
            os.unlink(path)

    def test_ignore_rule(self):
        messy = os.path.join(EXAMPLES, "messy.crontab")
        code, out, _ = run(["check", messy, "--format", "json", "--no-file-check", "--ignore", "CRON010,CRON006", "--fail-on", "never"])
        data = json.loads(out)
        rules = {f["rule"] for f in data["findings"]}
        self.assertNotIn("CRON010", rules)
        self.assertNotIn("CRON006", rules)
        self.assertEqual(data["summary"]["error"], 0)
        self.assertEqual(code, 0)

    def test_sarif(self):
        messy = os.path.join(EXAMPLES, "messy.crontab")
        code, out, _ = run(["check", messy, "--format", "sarif", "--no-file-check", "--fail-on", "never"])
        data = json.loads(out)
        self.assertEqual(data["version"], "2.1.0")
        run0 = data["runs"][0]
        self.assertEqual(run0["tool"]["driver"]["name"], "cronxray")
        self.assertTrue(run0["results"])
        self.assertIn("locations", run0["results"][0])

    def test_system_dialect_example(self):
        path = os.path.join(EXAMPLES, "etc-crontab")
        code, out, _ = run(["check", path, "--dialect", "system", "--format", "json", "--no-file-check", "--fail-on", "never"])
        data = json.loads(out)
        rules = {f["rule"] for f in data["findings"]}
        self.assertIn("CRON001", rules)
        # The normal line 8 entry must be clean
        lines = [f["line"] for f in data["findings"]]
        self.assertNotIn(8, lines)

    def test_timer_examples(self):
        code, out, _ = run(["check", EXAMPLES, "--no-file-check", "--format", "json", "--fail-on", "never"])
        data = json.loads(out)
        files = data["files"]
        self.assertIn(os.path.join(EXAMPLES, "disk-report.timer"), files)
        self.assertIn(os.path.join(EXAMPLES, "broken.timer"), files)
        self.assertNotIn(os.path.join(EXAMPLES, "disk-report.service"), files)
        broken_rules = {f["rule"] for f in data["findings"] if f["source"].endswith("broken.timer")}
        self.assertEqual(broken_rules, {"TIMER002", "TIMER004", "TIMER005"})
        disk = [f for f in data["findings"] if f["source"].endswith("disk-report.timer")]
        self.assertEqual(disk, [])

    def test_missing_path(self):
        code, _, err = run(["check", "/no/such/file"])
        self.assertEqual(code, 2)
        self.assertIn("路径不存在", err)

    def test_stdin(self):
        code, out, _ = run(["check", "-", "--format", "json", "--no-file-check", "--fail-on", "never"],
                           stdin="* * * * * /bin/true >/dev/null 2>&1\n")
        data = json.loads(out)
        self.assertEqual(data["files"], ["<stdin>"])
        self.assertIn("CRON011", {f["rule"] for f in data["findings"]})

    def test_no_crontab_falls_back_gracefully(self):
        # If the host has no user crontab, `crontab -l` either fails (exit 2)
        # or succeeds with empty output (exit 0, clean).
        code, out, err = run(["check", "--no-color", "--fail-on", "never"])
        self.assertIn(code, (0, 2))
        if code == 2:
            self.assertTrue(err)


class ExplainCliTest(unittest.TestCase):
    def test_explain_json(self):
        code, out, _ = run(["explain", "*/15 9-17 * * 1-5", "--from", "2027-01-01T11:07:00+08:00", "-n", "3", "--json", "--lang", "zh"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["canonical"], "*/15 9-17 * * 1-5")
        self.assertEqual(len(data["next_runs"]), 3)
        self.assertTrue(data["next_runs"][0].startswith("2027-01-01T11:15:00"))
        self.assertIn("每 15 分钟", data["description"])

    def test_explain_text(self):
        code, out, _ = run(["explain", "@daily", "--from", "2027-01-01T11:00:00+08:00", "--lang", "en"])
        self.assertEqual(code, 0)
        self.assertIn("daily at 00:00", out)
        self.assertIn("2027-01-02 00:00 (Sat)", out)

    def test_invalid_expr(self):
        code, _, err = run(["explain", "99 99 * * *"])
        self.assertEqual(code, 2)
        self.assertIn("无效", err)

    def test_never_fires_text(self):
        code, out, _ = run(["explain", "0 0 31 2 *", "--lang", "zh"])
        self.assertEqual(code, 0)
        self.assertIn("永远不会触发", out)

    def test_rules_list(self):
        code, out, _ = run(["rules", "--lang", "zh"])
        self.assertEqual(code, 0)
        for rule in ["CRON002", "CRON016", "TIMER004"]:
            self.assertIn(rule, out)


if __name__ == "__main__":
    unittest.main()
