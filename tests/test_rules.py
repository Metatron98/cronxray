import os
import stat
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from cronxray.parser import parse_crontab_text
from cronxray.rules import LintOptions, filter_ignored, lint_cron_text

NOW = datetime(2027, 1, 1, 11, 0, tzinfo=timezone(timedelta(hours=8)))


def lint(text, dialect="user", check_files=False, lang="zh"):
    parsed = parse_crontab_text(text, "test.cron", dialect=dialect)
    return lint_cron_text(parsed, lang=lang, opts=LintOptions(check_files=check_files, now=NOW))


def rules(findings):
    return [f.rule for f in findings]


class CronRulesTest(unittest.TestCase):
    def test_clean_file(self):
        text = 'MAILTO=""\n0 2 * * * /bin/true >/dev/null 2>&1\n'
        self.assertEqual(lint(text), [])

    def test_bad_expression(self):
        found = lint("99 2 * * * /bin/true >/dev/null 2>&1\n")
        self.assertEqual(rules(found), ["CRON001"])
        self.assertEqual(found[0].severity, "error")

    def test_redirect_mailto(self):
        found = lint("0 2 * * * /bin/true\n")
        self.assertIn("CRON002", rules(found))
        found = lint('MAILTO=""\n0 2 * * * /bin/true\n')
        self.assertNotIn("CRON002", rules(found))
        found = lint("MAILTO=ops\n0 2 * * * /bin/true\n")
        self.assertIn("CRON002", rules(found))

    def test_relative_command(self):
        found = lint("0 2 * * * backup.sh >/dev/null 2>&1\n")
        self.assertIn("CRON004", rules(found))
        found = lint("0 2 * * * /opt/backup.sh >/dev/null 2>&1\n")
        self.assertNotIn("CRON004", rules(found))
        found = lint("0 2 * * * if [ -f /tmp/x ]; then /bin/true; fi >/dev/null 2>&1\n")
        self.assertNotIn("CRON004", rules(found))

    def test_unescaped_percent(self):
        found = lint("0 3 * * * /opt/r.sh --stamp $(date +%Y%m%d) >/dev/null 2>&1\n")
        self.assertIn("CRON006", rules(found))
        found = lint("0 3 * * * /opt/r.sh --stamp $(date +\\%Y\\%m\\%d) >/dev/null 2>&1\n")
        self.assertNotIn("CRON006", rules(found))

    def test_trailing_comment(self):
        found = lint("0 3 * * * /opt/r.sh >/dev/null 2>&1 # cleanup\n")
        self.assertIn("CRON007", rules(found))
        found = lint('0 3 * * * /opt/r.sh --msg "a # b" >/dev/null 2>&1\n')
        self.assertNotIn("CRON007", rules(found))

    def test_env_spaced(self):
        found = lint("MAILTO = ops\n0 3 * * * /opt/r.sh >/dev/null 2>&1\n")
        self.assertIn("CRON008", rules(found))
        found = lint("MAILTO=ops\n0 3 * * * /opt/r.sh >/dev/null 2>&1\n")
        self.assertNotIn("CRON008", rules(found))

    def test_missing_newline(self):
        found = lint("0 3 * * * /opt/r.sh >/dev/null 2>&1")
        self.assertIn("CRON009", rules(found))

    def test_never_fires(self):
        found = lint("0 0 31 2 * /opt/r.sh >/dev/null 2>&1\n")
        self.assertIn("CRON010", rules(found))
        self.assertEqual([f for f in found if f.rule == "CRON010"][0].severity, "error")

    def test_every_minute(self):
        found = lint("* * * * * /opt/r.sh >/dev/null 2>&1\n")
        self.assertIn("CRON011", rules(found))
        self.assertEqual([f for f in found if f.rule == "CRON011"][0].severity, "info")

    def test_duplicate(self):
        text = "15 1 * * * /opt/s.sh >/dev/null 2>&1\n15 1 * * * /opt/s.sh >/dev/null 2>&1\n"
        found = lint(text)
        self.assertIn("CRON012", rules(found))
        f = [x for x in found if x.rule == "CRON012"][0]
        self.assertIn("1", f.message)

    def test_dom_dow_or(self):
        found = lint("0 9 13 * 5 /opt/r.sh >/dev/null 2>&1\n")
        self.assertIn("CRON016", rules(found))
        found = lint("0 9 13 * * /opt/r.sh >/dev/null 2>&1\n")
        self.assertNotIn("CRON016", rules(found))

    def test_herd(self):
        text = (
            "0 0 * * * /opt/a.sh >/dev/null 2>&1\n"
            "0 0 * * * /opt/b.sh >/dev/null 2>&1\n"
            "0 0 * * * /opt/c.sh >/dev/null 2>&1\n"
        )
        found = lint(text)
        herd = [f for f in found if f.rule == "CRON003"]
        self.assertEqual(len(herd), 1)
        self.assertEqual(herd[0].line, 1)
        self.assertIn("1, 2, 3", herd[0].message)
        two = "0 0 * * * /opt/a.sh >/dev/null 2>&1\n0 0 * * * /opt/b.sh >/dev/null 2>&1\n"
        self.assertNotIn("CRON003", rules(lint(two)))

    def test_system_dialect_root(self):
        found = lint("0 1 * * * root /bin/true >/dev/null 2>&1\n", dialect="system")
        self.assertEqual(found, [])

    def test_errors_are_sorted_by_line(self):
        text = "99 1 * * * /bin/true >/dev/null 2>&1\n* * * * * /bin/true >/dev/null 2>&1\n"
        found = lint(text)
        self.assertEqual([f.line for f in found], sorted(f.line for f in found))

    def test_english_messages(self):
        found = lint("* * * * * /bin/true >/dev/null 2>&1\n", lang="en")
        self.assertIn("every minute", found[0].message)


class FileCheckTest(unittest.TestCase):
    def test_path_missing_and_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            ok = os.path.join(tmp, "ok.sh")
            noexec = os.path.join(tmp, "noexec.sh")
            for path in (ok, noexec):
                with open(path, "w") as fh:
                    fh.write("#!/bin/sh\n")
            os.chmod(ok, 0o755)
            os.chmod(noexec, 0o644)
            missing = os.path.join(tmp, "missing.sh")
            text = (
                f"0 1 * * * {ok} >/dev/null 2>&1\n"
                f"0 2 * * * {noexec} >/dev/null 2>&1\n"
                f"0 3 * * * {missing} >/dev/null 2>&1\n"
            )
            found = lint(text, check_files=True)
            c5 = [f for f in found if f.rule == "CRON005"]
            self.assertEqual(len(c5), 2)
            self.assertIn("noexec.sh", c5[0].message)
            self.assertIn("missing.sh", c5[1].message)
            self.assertTrue(c5[0].hint.startswith("执行 chmod"))

    def test_interpreter_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = os.path.join(tmp, "job.py")
            with open(script, "w") as fh:
                fh.write("print(1)\n")
            found = lint(f"0 1 * * * /bin/sh {script} >/dev/null 2>&1\n", check_files=True)
            self.assertEqual([f for f in found if f.rule == "CRON005"], [])
            found = lint(f"0 1 * * * /bin/sh {script}.missing >/dev/null 2>&1\n", check_files=True)
            self.assertEqual(len([f for f in found if f.rule == "CRON005"]), 1)

    def test_check_files_can_be_disabled(self):
        found = lint("0 1 * * * /definitely/not/here.sh >/dev/null 2>&1\n", check_files=False)
        self.assertNotIn("CRON005", rules(found))


class FilterTest(unittest.TestCase):
    def test_filter_ignored(self):
        found = lint("* * * * * /bin/true >/dev/null 2>&1\n")
        self.assertIn("CRON011", rules(found))
        self.assertEqual(filter_ignored(found, ["cron011"]), [])


if __name__ == "__main__":
    unittest.main()
