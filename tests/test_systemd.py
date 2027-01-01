import os
import tempfile
import unittest

from cronxray.rules import LintOptions
from cronxray.systemd import is_valid_oncalendar, lint_timer, parse_timer_text


def lint(text, source="demo.timer", check_files=False):
    tf = parse_timer_text(text, source)
    return lint_timer(tf, lang="zh", opts=LintOptions(check_files=check_files))


def rules(findings):
    return [f.rule for f in findings]


VALID = """[Unit]
Description=Demo

[Timer]
OnCalendar=*-*-* 03:30:00
Persistent=true

[Install]
WantedBy=timers.target
"""


class OnCalendarTest(unittest.TestCase):
    def test_valid(self):
        for value in [
            "*-*-* 03:30:00", "Mon..Fri 09:00", "daily", "hourly", "weekly",
            "2027-01-01 08:00", "03:30", "Mon,Fri *-*-* 08:00:00", "*-*-* *:*:00",
            "Sat,Sun 12:00", "*-01-01", "*-*-* 03:00 UTC",
        ]:
            with self.subTest(value=value):
                self.assertTrue(is_valid_oncalendar(value))

    def test_invalid(self):
        for value in ["", "nonsense", "99:00", "25:00:00", "*-*-* 12:99:00",
                      "Fri..Mon 99:00", "12345", "Mon 2027-13-40 25:00"]:
            with self.subTest(value=value):
                self.assertFalse(is_valid_oncalendar(value))


class TimerLintTest(unittest.TestCase):
    def test_valid_timer(self):
        self.assertEqual(lint(VALID), [])

    def test_no_trigger(self):
        text = "[Unit]\nDescription=x\n\n[Timer]\n\n[Install]\nWantedBy=timers.target\n"
        found = lint(text)
        self.assertIn("TIMER001", rules(found))
        self.assertEqual([f for f in found if f.rule == "TIMER001"][0].severity, "error")

    def test_invalid_oncalendar(self):
        text = VALID.replace("*-*-* 03:30:00", "Fri..Mon 99:00")
        self.assertIn("TIMER002", rules(lint(text)))

    def test_not_persistent(self):
        text = VALID.replace("Persistent=true\n", "")
        self.assertIn("TIMER004", rules(lint(text)))
        text_true = VALID.replace("Persistent=true", "Persistent=True")
        self.assertNotIn("TIMER004", rules(lint(text_true)))
        text_onboot = VALID.replace("OnCalendar=*-*-* 03:30:00\nPersistent=true", "OnBootSec=15min")
        self.assertNotIn("TIMER004", rules(lint(text_onboot)))

    def test_missing_service(self):
        self.assertIn("TIMER003", rules(lint(VALID, source="missing.timer", check_files=True)))

    def test_install_wantedby(self):
        text = VALID.replace("[Install]\nWantedBy=timers.target\n", "")
        self.assertIn("TIMER005", rules(lint(text)))
        self.assertEqual([f for f in lint(text) if f.rule == "TIMER005"][0].severity, "info")

    def test_unit_override(self):
        text = VALID.replace("OnCalendar=", "Unit=worker.service\nOnCalendar=")
        self.assertIn("TIMER003", rules(lint(text, source="missing.timer", check_files=True)))

    def test_file_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            timer_path = os.path.join(tmp, "demo.timer")
            service_path = os.path.join(tmp, "demo.service")
            with open(timer_path, "w") as fh:
                fh.write(VALID)
            with open(service_path, "w") as fh:
                fh.write("[Service]\nExecStart=/bin/true\n")
            from cronxray.systemd import parse_timer_file

            tf = parse_timer_file(timer_path)
            found = lint_timer(tf, lang="zh", opts=LintOptions(check_files=True))
            self.assertEqual(found, [])
            os.unlink(service_path)
            found = lint_timer(tf, lang="zh", opts=LintOptions(check_files=True))
            self.assertIn("TIMER003", rules(found))


if __name__ == "__main__":
    unittest.main()
