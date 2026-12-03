import json
import os
import sys
import unittest
from datetime import datetime, timedelta
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import schedule_watch

FIXTURES = os.path.join(ROOT, "tests", "fixtures")

TABI_ICS = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
UID:stellight-16400@stellive-calendar.panda-lror7l.github.io
DTSTART;TZID=Asia/Seoul:20261203T155500
DTEND;TZID=Asia/Seoul:20261203T165500
SUMMARY:🧭 저챗 + 공응연식 공포 진단 방송
DESCRIPTION:아라하시 타비 확정 방송\\n저챗 + 공응연식
  공포 진단 방송\\n시작: 2026.12.03 (목) 15:55 KST\\n출처: StelLight
CATEGORIES:확정 방송
URL:https://stellight.fans
END:VEVENT
BEGIN:VEVENT
UID:stellight-16382@stellive-calendar.panda-lror7l.github.io
DTSTART;TZID=Asia/Seoul:20261202T141000
SUMMARY:🥔 강지 · 저챗 + 전력적 팀 전투
DESCRIPTION:강지 확정 방송\\n저챗 + 전력적 팀 전투\\n비고: w. 쩡혁
END:VEVENT
END:VCALENDAR
"""


def kst(*args):
    return datetime(*args, tzinfo=schedule_watch.KST)


class ParseTest(unittest.TestCase):
    def test_folded_lines_and_fields(self):
        items = schedule_watch.parse_ics(TABI_ICS)
        self.assertEqual(len(items), 2)
        tabi = next(i for i in items if i["member"] == "아라하시 타비")
        self.assertEqual(tabi["id"], "stellight-16400")
        self.assertEqual(tabi["title"], "🧭 저챗 + 공응연식 공포 진단 방송")
        self.assertEqual(tabi["start"], kst(2026, 12, 3, 15, 55))
        self.assertEqual(tabi["url"], "https://stellight.fans")

    def test_summary_member_and_remark(self):
        items = schedule_watch.parse_ics(TABI_ICS)
        gangji = next(i for i in items if i["member"] == "강지")
        self.assertEqual(gangji["title"], "저챗 + 전력적 팀 전투")
        self.assertEqual(gangji["remark"], "w. 쩡혁")

    def test_real_published_ics(self):
        with open(os.path.join(FIXTURES, "schedules.ics"), encoding="utf-8") as f:
            items = schedule_watch.parse_ics(f.read())
        self.assertGreaterEqual(len(items), 20)
        tabi = [i for i in items if i["member"] == "아라하시 타비"]
        self.assertTrue(tabi)
        self.assertTrue(all(i["start"].utcoffset() == timedelta(hours=9) for i in items))

    def test_real_published_json(self):
        with open(os.path.join(FIXTURES, "schedules.json"), encoding="utf-8") as f:
            text = f.read()
        items = schedule_watch.parse_source("https://example.com/schedules.json", text)
        self.assertGreaterEqual(len(items), 20)
        tabi = [i for i in items if i["member"] == "아라하시 타비"]
        self.assertTrue(tabi)
        self.assertTrue(all(i["start"].tzinfo is not None for i in items))
        self.assertTrue(all(i["id"].startswith("stellight-") for i in items))


class WindowTest(unittest.TestCase):
    def setUp(self):
        self.items = [{
            "id": "stellight-1", "member": "아라하시 타비", "title": "테스트",
            "remark": "", "start": kst(2026, 12, 3, 19, 30), "url": "https://stellight.fans",
        }]

    def test_ten_minutes_before_is_due(self):
        due = schedule_watch.due_items(self.items, kst(2026, 12, 3, 19, 20))
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0][1], 10)

    def test_window_edges(self):
        self.assertEqual(len(schedule_watch.due_items(self.items, kst(2026, 12, 3, 19, 15))), 1)
        self.assertEqual(len(schedule_watch.due_items(self.items, kst(2026, 12, 3, 19, 25))), 1)
        self.assertEqual(len(schedule_watch.due_items(self.items, kst(2026, 12, 3, 19, 26))), 0)
        self.assertEqual(len(schedule_watch.due_items(self.items, kst(2026, 12, 3, 19, 14))), 0)

    def test_started_already(self):
        self.assertEqual(len(schedule_watch.due_items(self.items, kst(2026, 12, 3, 19, 31))), 0)

    def test_other_member_skipped(self):
        other = dict(self.items[0], member="아카네 리제")
        self.assertEqual(len(schedule_watch.due_items([other], kst(2026, 12, 3, 19, 20))), 0)

    def test_members_setting(self):
        with mock.patch.object(schedule_watch, "MEMBERS", ["아라하시 타비", "아카네 리제"]):
            other = dict(self.items[0], member="아카네 리제")
            self.assertEqual(len(schedule_watch.due_items([other], kst(2026, 12, 3, 19, 20))), 1)


class PayloadTest(unittest.TestCase):
    def test_payload(self):
        item = {
            "id": "stellight-1", "member": "아라하시 타비", "title": "저챗 방송",
            "remark": "w. 히나", "start": kst(2026, 12, 3, 19, 30), "url": "https://stellight.fans",
        }
        with mock.patch.object(schedule_watch, "MENTION", "none"):
            payload = schedule_watch.build_payload(item, 10)
        embed = payload["embeds"][0]
        self.assertEqual(embed["title"], "아라하시 타비 방송 10분 전")
        self.assertEqual(embed["description"], "저챗 방송")
        fields = {f["name"]: f["value"] for f in embed["fields"]}
        self.assertEqual(fields["시작"], "12-03 19:30 KST")
        self.assertEqual(fields["남은 시간"], "10분 후")
        self.assertEqual(fields["비고"], "w. 히나")
        self.assertNotIn("content", payload)
        self.assertEqual(payload["components"][0]["components"][0]["url"], "https://stellight.fans")


class RunTest(unittest.TestCase):
    def setUp(self):
        self.item = {
            "id": "stellight-16400", "member": "아라하시 타비", "title": "테스트 방송",
            "remark": "", "start": kst(2026, 12, 3, 19, 30), "url": "https://stellight.fans",
        }
        self.payloads = []

    def _run(self, state, now, ready=(True, "테스트")):
        send = mock.Mock(side_effect=lambda p: self.payloads.append(p) or 200)
        with mock.patch.object(schedule_watch, "fetch_schedules", return_value=([self.item], "test")), \
                mock.patch.object(schedule_watch, "delivery_ready", return_value=ready), \
                mock.patch.object(schedule_watch, "send_payload", send):
            result = schedule_watch.run(state, now=now)
        return result, send

    def test_sends_once(self):
        state = {}
        result, send = self._run(state, kst(2026, 12, 3, 19, 20))
        self.assertEqual(result["sent"], 1)
        self.assertEqual(send.call_count, 1)
        again, send2 = self._run(state, kst(2026, 12, 3, 19, 22))
        self.assertEqual(again["sent"], 0)
        self.assertEqual(send2.call_count, 0)

    def test_not_in_window_sends_nothing(self):
        result, send = self._run({}, kst(2026, 12, 3, 18, 0))
        self.assertEqual((result["due"], result["sent"]), (0, 0))
        self.assertEqual(send.call_count, 0)

    def test_disabled_sends_nothing(self):
        result, send = self._run({}, kst(2026, 12, 3, 19, 20), ready=(False, "꺼짐"))
        self.assertEqual(result["sent"], 0)
        self.assertEqual(send.call_count, 0)

    def test_dry_run_sends_nothing(self):
        state = {}
        with mock.patch.object(schedule_watch, "fetch_schedules", return_value=([self.item], "test")), \
                mock.patch.object(schedule_watch, "send_payload") as send:
            result = schedule_watch.run(state, now=kst(2026, 12, 3, 19, 20), do_send=False)
        self.assertEqual(send.call_count, 0)
        self.assertEqual(result["due"], 1)
        self.assertEqual(state["notified"], {})

    def test_old_records_pruned(self):
        state = {"notified": {"old@202601010000": "2026-01-01T09:00:00+09:00"}}
        self._run(state, kst(2026, 12, 3, 19, 20))
        self.assertNotIn("old@202601010000", state["notified"])

    def test_failure_retries_next_time(self):
        state = {}
        with mock.patch.object(schedule_watch, "fetch_schedules", return_value=([self.item], "test")), \
                mock.patch.object(schedule_watch, "delivery_ready", return_value=(True, "테스트")), \
                mock.patch.object(schedule_watch, "send_payload", side_effect=RuntimeError("boom")):
            result = schedule_watch.run(state, now=kst(2026, 12, 3, 19, 20))
        self.assertEqual(result["sent"], 0)
        self.assertEqual(state["notified"], {})


class DeliveryTest(unittest.TestCase):
    def test_default_off(self):
        with mock.patch.object(schedule_watch, "WEBHOOK_URL", ""), \
                mock.patch.object(schedule_watch, "NOTIFY_ENABLED", False), \
                mock.patch.object(schedule_watch, "TOKEN", "t"), \
                mock.patch.object(schedule_watch, "CHANNEL_ID", "1"):
            ready, _ = schedule_watch.delivery_ready()
        self.assertFalse(ready)

    def test_webhook_only(self):
        with mock.patch.object(schedule_watch, "WEBHOOK_URL", "https://discord.com/api/webhooks/x"):
            ready, how = schedule_watch.delivery_ready()
        self.assertTrue(ready)
        self.assertEqual(how, "웹훅")

    def test_bot_when_enabled(self):
        with mock.patch.object(schedule_watch, "WEBHOOK_URL", ""), \
                mock.patch.object(schedule_watch, "NOTIFY_ENABLED", True), \
                mock.patch.object(schedule_watch, "TOKEN", "t"), \
                mock.patch.object(schedule_watch, "CHANNEL_ID", "1"):
            self.assertTrue(schedule_watch.delivery_ready()[0])


if __name__ == "__main__":
    unittest.main()
