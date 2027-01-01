import os
import tempfile
import unittest

from cronxray.parser import (
    detect_dialect,
    has_unescaped_percent,
    parse_crontab_file,
    parse_crontab_text,
)


class ParserTest(unittest.TestCase):
    def test_user_dialect(self):
        text = "# comment\n\nMAILTO=ops\n0 2 * * * /opt/backup.sh >/dev/null 2>&1\n"
        p = parse_crontab_text(text, "user.cron", dialect="user")
        self.assertEqual(len(p.jobs), 1)
        self.assertEqual(p.env_value("MAILTO"), "ops")
        job = p.jobs[0]
        self.assertEqual(job.command, "/opt/backup.sh >/dev/null 2>&1")
        self.assertEqual(job.user, None)
        self.assertEqual(job.expr_raw, "0 2 * * *")
        self.assertIsNotNone(job.expr)
        self.assertEqual(job.lineno, 4)
        self.assertTrue(p.ends_with_newline)

    def test_system_dialect(self):
        p = parse_crontab_text("0 1 * * * root /opt/x.sh\n", "/etc/crontab", dialect="system")
        job = p.jobs[0]
        self.assertEqual(job.user, "root")
        self.assertEqual(job.command, "/opt/x.sh")

    def test_env_quotes_and_spaces(self):
        p = parse_crontab_text('MAILTO=""\nMAILTO = ops\n', "x", dialect="user")
        self.assertEqual(p.env[0].value, "")
        self.assertEqual(p.env[1].value, "ops")
        self.assertTrue(p.env[1].spaced)
        self.assertEqual([i["rule"] for i in p.issues], ["CRON008"])

    def test_macro_lines(self):
        p = parse_crontab_text("@daily /opt/x.sh >/dev/null\n@reboot /opt/boot.sh >/dev/null\n", "x", dialect="user")
        self.assertEqual(p.jobs[0].macro, "@daily")
        self.assertIsNotNone(p.jobs[0].expr)
        self.assertEqual(p.jobs[1].macro, "@reboot")
        self.assertIsNone(p.jobs[1].expr)
        p2 = parse_crontab_text("@daily root /opt/x.sh\n", "/etc/crontab", dialect="system")
        self.assertEqual(p2.jobs[0].user, "root")
        self.assertEqual(p2.jobs[0].command, "/opt/x.sh")

    def test_macro_system_missing_user(self):
        p = parse_crontab_text("@daily /opt/x.sh\n", "/etc/crontab", dialect="system")
        self.assertEqual(len(p.jobs), 0)
        self.assertEqual(p.issues[0]["rule"], "CRON001")
        self.assertEqual(p.issues[0]["data"]["kind"], "MACRO_USER")

    def test_short_line_issue(self):
        p = parse_crontab_text("0 2 * * /opt/x.sh\n", "x", dialect="user")
        self.assertEqual(p.jobs, [])
        self.assertEqual(p.issues[0]["data"]["kind"], "SHORT")

    def test_invalid_expr_recorded(self):
        p = parse_crontab_text("99 2 * * * /opt/x.sh\n", "x", dialect="user")
        self.assertEqual(len(p.jobs), 1)
        self.assertIsNotNone(p.jobs[0].parse_error)

    def test_missing_trailing_newline(self):
        p = parse_crontab_text("0 2 * * * /opt/x.sh", "x", dialect="user")
        self.assertFalse(p.ends_with_newline)
        self.assertEqual(p.last_lineno, 1)
        p2 = parse_crontab_text("0 2 * * * /opt/x.sh\n", "x", dialect="user")
        self.assertTrue(p2.ends_with_newline)

    def test_crlf_and_indentation(self):
        p = parse_crontab_text("  0 2 * * * /opt/x.sh  \r\n", "x", dialect="user")
        self.assertEqual(p.jobs[0].command, "/opt/x.sh")
        self.assertEqual(p.jobs[0].lineno, 1)

    def test_percent_helper(self):
        self.assertTrue(has_unescaped_percent("date +%Y%m%d"))
        self.assertFalse(has_unescaped_percent(r"date +\%Y\%m\%d"))
        self.assertTrue(has_unescaped_percent("echo 100%"))
        self.assertTrue(has_unescaped_percent(r"echo 100\% %"))

    def test_detect_dialect(self):
        self.assertEqual(detect_dialect("/etc/crontab"), "system")
        self.assertEqual(detect_dialect("/etc/cron.d/backup"), "system")
        self.assertEqual(detect_dialect("/var/spool/cron/crontabs/root"), "user")
        self.assertEqual(detect_dialect("examples/messy.crontab"), "user")

    def test_parse_file(self):
        with tempfile.NamedTemporaryFile("w", suffix=".cron", delete=False) as fh:
            fh.write("*/5 * * * * /opt/x.sh >/dev/null 2>&1\n")
            path = fh.name
        try:
            p = parse_crontab_file(path)
            self.assertEqual(len(p.jobs), 1)
            self.assertEqual(p.dialect, "user")
        finally:
            os.unlink(path)


if __name__ == "__main__":
    unittest.main()
