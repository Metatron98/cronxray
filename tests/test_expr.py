import unittest
from datetime import datetime, timedelta, timezone

from cronxray.expr import CronError, describe, next_runs, parse_cron_expr


TZ = timezone(timedelta(hours=8))


def dt(y, mo, d, h=0, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=TZ)


class ParseExprTest(unittest.TestCase):
    def test_basic_fields(self):
        e = parse_cron_expr("*/15 9-17 * * 1-5")
        self.assertEqual(e.minute.sorted_values(), [0, 15, 30, 45])
        self.assertEqual(e.hour.sorted_values(), list(range(9, 18)))
        self.assertEqual(e.dom.sorted_values(), list(range(1, 32)))
        self.assertEqual(e.month.sorted_values(), list(range(1, 13)))
        self.assertEqual(e.dow.sorted_values(), [1, 2, 3, 4, 5])
        self.assertTrue(e.minute.star)
        self.assertTrue(e.dom.star)
        self.assertFalse(e.hour.star)

    def test_names_and_dow_seven(self):
        e = parse_cron_expr("0 0 * JAN-MAR mon-fri")
        self.assertEqual(e.month.sorted_values(), [1, 2, 3])
        self.assertEqual(e.dow.sorted_values(), [1, 2, 3, 4, 5])
        e7 = parse_cron_expr("0 0 * * 7")
        self.assertEqual(e7.dow.sorted_values(), [0])

    def test_lists_ranges_steps(self):
        e = parse_cron_expr("5,10-20/5 */6 1 1,6 0")
        self.assertEqual(e.minute.sorted_values(), [5, 10, 15, 20])
        self.assertEqual(e.hour.sorted_values(), [0, 6, 12, 18])
        self.assertEqual(e.month.sorted_values(), [1, 6])

    def test_macros(self):
        self.assertEqual(parse_cron_expr("@daily").minute.sorted_values(), [0])
        self.assertEqual(parse_cron_expr("@weekly").dow.sorted_values(), [0])
        self.assertEqual(parse_cron_expr("@hourly").hour.sorted_values(), list(range(24)))
        with self.assertRaises(CronError):
            parse_cron_expr("@reboot")
        with self.assertRaises(CronError):
            parse_cron_expr("@every5m")

    def test_invalid(self):
        for bad in ["", "* * * *", "* * * * * *", "60 * * * *", "* 24 * * *", "* * 0 * *",
                    "* * * 13 *", "* * * * 8", "*/0 * * * *", "5-1 * * * *", "a * * * *",
                    "1--2 * * * *", "1,,2 * * * *"]:
            with self.subTest(bad=bad):
                with self.assertRaises(CronError):
                    parse_cron_expr(bad)


class NextRunsTest(unittest.TestCase):
    def test_step_weekdays(self):
        e = parse_cron_expr("*/15 9-17 * * 1-5")
        runs = next_runs(e, dt(2027, 1, 1, 11, 7), 5)
        self.assertEqual(
            runs,
            [dt(2027, 1, 1, 11, 15), dt(2027, 1, 1, 11, 30), dt(2027, 1, 1, 11, 45),
             dt(2027, 1, 1, 12, 0), dt(2027, 1, 1, 12, 15)],
        )

    def test_strictly_after_start(self):
        e = parse_cron_expr("0 * * * *")
        runs = next_runs(e, dt(2027, 1, 1, 11, 0), 1)
        self.assertEqual(runs, [dt(2027, 1, 1, 12, 0)])
        runs2 = next_runs(e, dt(2027, 1, 1, 11, 59) + timedelta(seconds=59), 1)
        self.assertEqual(runs2, [dt(2027, 1, 1, 12, 0)])

    def test_daily_across_midnight(self):
        e = parse_cron_expr("@daily")
        runs = next_runs(e, dt(2027, 1, 1, 11, 6), 2)
        self.assertEqual(runs, [dt(2027, 1, 2, 0, 0), dt(2027, 1, 3, 0, 0)])

    def test_never_fires(self):
        e = parse_cron_expr("0 0 31 2 *")
        self.assertEqual(next_runs(e, dt(2027, 1, 1), 1), [])

    def test_dom_dow_or_semantics(self):
        e = parse_cron_expr("0 9 13 * 5")
        runs = next_runs(e, dt(2027, 1, 1, 0, 0), 5)
        self.assertEqual(
            runs,
            [dt(2027, 1, 1, 9, 0), dt(2027, 1, 8, 9, 0), dt(2027, 1, 13, 9, 0),
             dt(2027, 1, 15, 9, 0), dt(2027, 1, 22, 9, 0)],
        )

    def test_dom_only(self):
        e = parse_cron_expr("30 2 1 * *")
        runs = next_runs(e, dt(2027, 1, 15), 2)
        self.assertEqual(runs, [dt(2027, 2, 1, 2, 30), dt(2027, 3, 1, 2, 30)])

    def test_count_zero(self):
        e = parse_cron_expr("* * * * *")
        self.assertEqual(next_runs(e, dt(2027, 1, 1), 0), [])

    def test_feb_29(self):
        e = parse_cron_expr("0 0 29 2 *")
        runs = next_runs(e, dt(2027, 1, 1), 1)
        self.assertEqual(runs, [dt(2028, 2, 29, 0, 0)])


class DescribeTest(unittest.TestCase):
    def test_zh(self):
        self.assertIn("周一至周五", describe(parse_cron_expr("*/15 9-17 * * 1-5"), "zh"))
        self.assertIn("每 15 分钟", describe(parse_cron_expr("*/15 9-17 * * 1-5"), "zh"))
        self.assertIn("日期与星期同时指定时按“或”匹配", describe(parse_cron_expr("0 9 13 * 5"), "zh"))
        self.assertEqual(describe(parse_cron_expr("* * * * *"), "zh"), "每分钟")
        self.assertIn("每天 00:00", describe(parse_cron_expr("@daily"), "zh"))

    def test_en(self):
        text = describe(parse_cron_expr("*/15 9-17 * * 1-5"), "en")
        self.assertIn("every 15 minutes", text)
        self.assertIn("Monday to Friday", text)
        self.assertIn("OR-ed", describe(parse_cron_expr("0 9 13 * 5"), "en"))


if __name__ == "__main__":
    unittest.main()
