import os
import sys
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import discord_time

UTC = timezone.utc
KST = 9 * 60 * 60
WRITTEN = datetime(2026, 12, 3, 19, 4, tzinfo=timezone(timedelta(seconds=KST)))


def kst(*args):
    return datetime(*args, tzinfo=timezone(timedelta(hours=9)))


class TagTest(unittest.TestCase):
    def test_relative_tag(self):
        self.assertEqual(discord_time.tag(WRITTEN), "<t:1796292240:R>")

    def test_other_styles(self):
        self.assertEqual(discord_time.tag(WRITTEN, "f"), "<t:1796292240:f>")
        self.assertEqual(discord_time.tag(WRITTEN, "R"), "<t:1796292240:R>")

    def test_unknown_style_falls_back_to_relative(self):
        self.assertEqual(discord_time.tag(WRITTEN, "x"), "<t:1796292240:R>")

    def test_naive_time_is_kst(self):
        self.assertEqual(discord_time.tag(datetime(2026, 12, 3, 19, 4)), "<t:1796292240:R>")


class RelativeTest(unittest.TestCase):
    def label(self, seconds):
        now = WRITTEN + timedelta(seconds=seconds)
        return discord_time.relative(WRITTEN, now=now)

    def test_just_now(self):
        self.assertEqual(self.label(0), "방금 전")
        self.assertEqual(self.label(59), "방금 전")

    def test_minutes(self):
        self.assertEqual(self.label(60), "1분 전")
        self.assertEqual(self.label(180), "3분 전")
        self.assertEqual(self.label(3599), "59분 전")

    def test_hours(self):
        self.assertEqual(self.label(3600), "1시간 전")
        self.assertEqual(self.label(3600 * 5 + 120), "5시간 전")

    def test_days(self):
        self.assertEqual(self.label(86400), "1일 전")
        self.assertEqual(self.label(86400 * 3), "3일 전")

    def test_months_and_years(self):
        self.assertEqual(self.label(86400 * 40), "1개월 전")
        self.assertEqual(self.label(86400 * 400), "1년 전")

    def test_future_time(self):
        self.assertEqual(self.label(-30), "곧")


class FieldValueTest(unittest.TestCase):
    def test_absolute_and_relative(self):
        self.assertEqual(discord_time.field_value(WRITTEN), "2026-12-03 19:04 · <t:1796292240:R>")

    def test_utc_time_is_shown_in_kst(self):
        value = discord_time.field_value(datetime(2026, 12, 3, 10, 4, tzinfo=UTC))
        self.assertEqual(value, "2026-12-03 19:04 · <t:1796292240:R>")

    def test_custom_format(self):
        self.assertEqual(discord_time.field_value(WRITTEN, "%m-%d %H:%M"), "12-03 19:04 · <t:1796292240:R>")


class ParseTest(unittest.TestCase):
    def test_kst_without_timezone(self):
        self.assertEqual(discord_time.parse_text("2026-12-03 20:00:00"), kst(2026, 12, 3, 20, 0))

    def test_iso_with_offset(self):
        self.assertEqual(discord_time.parse_text("2026-12-03T20:00:00+09:00"), kst(2026, 12, 3, 20, 0))

    def test_utc_suffix(self):
        self.assertEqual(discord_time.parse_text("2026-12-03T11:00:00Z"),
                         datetime(2026, 12, 3, 11, 0, tzinfo=UTC))

    def test_empty_and_unknown(self):
        self.assertIsNone(discord_time.parse_text(""))
        self.assertIsNone(discord_time.parse_text("   "))
        self.assertIsNone(discord_time.parse_text("어제 밤"))
        self.assertIsNone(discord_time.parse_text(None))


if __name__ == "__main__":
    unittest.main()
