import json
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import bot_guard
import cafe_watch
import chzzk_watch
import schedule_watch

UTC = timezone.utc
START = datetime(2026, 12, 4, 0, 0, tzinfo=UTC)


def at(minutes):
    return START + timedelta(minutes=minutes)


class GuardStateTest(unittest.TestCase):
    def test_ensure_creates_defaults(self):
        st = {}
        guard = bot_guard.ensure(st)
        self.assertEqual(guard["fails"], 0)
        self.assertEqual(st["guard"]["last_error"], "")
        self.assertIs(bot_guard.ensure(st), guard)

    def test_ensure_replaces_broken_value(self):
        st = {"guard": "이상한 값"}
        self.assertEqual(bot_guard.ensure(st)["fails"], 0)

    def test_success_without_failures_is_no_change(self):
        self.assertFalse(bot_guard.success({}))

    def test_success_clears_failures_and_alert(self):
        st = {"guard": {"fails": 4, "first_fail_at": at(0).isoformat(), "last_error": "boom", "alerted_at": at(1).isoformat()}}
        self.assertTrue(bot_guard.success(st))
        self.assertEqual(st["guard"], {"fails": 0, "first_fail_at": "", "last_error": "", "alerted_at": ""})

    def test_success_calls_save(self):
        save = mock.Mock()
        with mock.patch.object(bot_guard, "success", wraps=bot_guard.success):
            pass
        st = {"guard": {"fails": 1}}
        bot_guard.success(st, save=save)
        save.assert_called_once_with(st)

    def test_state_round_trip(self):
        st = {}
        bot_guard.failure(st, RuntimeError("boom"), "봇", now=at(0))
        again = json.loads(json.dumps(st, ensure_ascii=False))
        self.assertEqual(again["guard"]["fails"], 1)
        self.assertEqual(again["guard"]["last_error"], "RuntimeError: boom")

    def test_error_text(self):
        self.assertEqual(bot_guard.error_text(RuntimeError("a\n b")), "RuntimeError: a b")
        self.assertEqual(bot_guard.error_text(None), "알 수 없는 오류")
        self.assertLessEqual(len(bot_guard.error_text("가" * 500)), bot_guard.ERROR_LIMIT)


class GuardAlertTest(unittest.TestCase):
    def setUp(self):
        self.st = {}
        self.sent = []
        self.send = mock.Mock(side_effect=lambda p: self.sent.append(p))

    def fail(self, minutes, name="카페 알림 봇", send=None):
        return bot_guard.failure(self.st, RuntimeError("HTTP 500"), name,
                                 send=self.send if send is None else send, now=at(minutes))

    def test_no_alert_before_threshold(self):
        self.fail(0)
        self.fail(5)
        self.assertFalse(self.st["guard"].get("alerted_at"))
        self.assertEqual(self.sent, [])

    def test_alert_on_threshold(self):
        self.fail(0)
        self.fail(5)
        alerted, fails = self.fail(10)
        self.assertTrue(alerted)
        self.assertEqual(fails, 3)
        self.assertEqual(len(self.sent), 1)
        self.assertTrue(self.st["guard"]["alerted_at"])

    def test_notice_content(self):
        self.fail(0)
        self.fail(5)
        self.fail(10)
        payload = self.sent[0]
        embed = payload["embeds"][0]
        self.assertIn("점검 필요", embed["title"])
        self.assertIn("3번 연속 실패", embed["description"])
        self.assertIn("HTTP 500", embed["description"])
        self.assertNotIn("content", payload)
        self.assertNotIn("allowed_mentions", payload)
        fields = {f["name"]: f["value"] for f in embed["fields"]}
        self.assertEqual(fields["연속 실패"], "3번")
        self.assertEqual(fields["연속 실패 시작"], "12-04 09:00 KST")

    def test_no_repeat_inside_cooldown(self):
        self.fail(0)
        self.fail(5)
        self.fail(10)
        self.fail(20)
        self.fail(30)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.st["guard"]["fails"], 5)

    def test_repeat_after_cooldown(self):
        self.fail(0)
        self.fail(5)
        self.fail(10)
        self.fail(10 + bot_guard.ALERT_COOLDOWN_MIN)
        self.assertEqual(len(self.sent), 2)
        self.assertIn("4번 연속 실패", self.sent[1]["embeds"][0]["description"])

    def test_send_failure_keeps_counting(self):
        self.fail(0)
        self.fail(5)
        send = mock.Mock(side_effect=RuntimeError("디스코드도 죽음"))
        alerted, fails = self.fail(10, send=send)
        self.assertFalse(alerted)
        self.assertEqual(fails, 3)
        self.assertEqual(self.st["guard"]["alerted_at"], "")
        self.assertTrue(send.called)

    def test_send_none_is_skipped(self):
        self.fail(0)
        self.fail(5)
        alerted, _ = bot_guard.failure(self.st, RuntimeError("x"), "봇", send=None, now=at(10))
        self.assertFalse(alerted)

    def test_save_called_on_failure(self):
        save = mock.Mock()
        bot_guard.failure(self.st, RuntimeError("x"), "봇", send=self.send, save=save, now=at(0))
        save.assert_called_once_with(self.st)

    def test_recovery_then_new_alert(self):
        self.fail(0)
        self.fail(5)
        self.fail(10)
        bot_guard.success(self.st)
        self.fail(15)
        self.fail(20)
        self.assertEqual(len(self.sent), 1)
        self.fail(25)
        self.assertEqual(len(self.sent), 2)


class CafeWatchGuardTest(unittest.TestCase):
    def setUp(self):
        self.state = {"seen": [], "heartbeat": "2026-12-04"}
        self.sent = []
        patches = [
            mock.patch.object(sys, "argv", ["cafe_watch.py"]),
            mock.patch.object(cafe_watch, "load_state", side_effect=lambda: self.state),
            mock.patch.object(cafe_watch, "save_state", side_effect=lambda st: None),
            mock.patch.object(cafe_watch, "bot_ready", return_value=None),
            mock.patch.object(cafe_watch, "send_discord",
                              side_effect=lambda p: self.sent.append(p) or (200, "{}")),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_three_network_failures_send_one_alert(self):
        with mock.patch.object(cafe_watch, "fetch_pages", side_effect=RuntimeError("HTTP 500")):
            codes = [cafe_watch.main() for _ in range(4)]
        self.assertEqual(codes, [1, 1, 1, 1])
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.state["guard"]["fails"], 4)
        self.assertIn("카페 알림 봇", self.sent[0]["embeds"][0]["title"])

    def test_empty_list_counts_as_failure(self):
        with mock.patch.object(cafe_watch, "fetch_pages", return_value=[]):
            self.assertEqual(cafe_watch.main(), 1)
        self.assertEqual(self.state["guard"]["fails"], 1)
        self.assertEqual(self.sent, [])

    def test_success_resets_counter(self):
        with mock.patch.object(cafe_watch, "fetch_pages", side_effect=RuntimeError("HTTP 500")):
            cafe_watch.main()
        article = {"id": "1", "subject": "다른 사람 글", "nickname": "아무개", "writer_id": "",
                   "menu": "⭐│타비", "written": None, "image": None,
                   "url": "https://cafe.naver.com/tteokbokk1/1"}
        with mock.patch.object(cafe_watch, "fetch_pages", return_value=[article]):
            self.assertEqual(cafe_watch.main(), 0)
        self.assertEqual(self.state["guard"]["fails"], 0)
        self.assertEqual(self.sent, [])


class ChzzkWatchGuardTest(unittest.TestCase):
    def setUp(self):
        self.state = {}
        self.sent = []
        patches = [
            mock.patch.object(chzzk_watch, "load_state", side_effect=self._load),
            mock.patch.object(chzzk_watch, "save_state", side_effect=lambda st: None),
            mock.patch.object(chzzk_watch, "send_discord",
                              side_effect=lambda p: self.sent.append(p) or (200, "{}")),
            mock.patch.object(chzzk_watch.schedule_watch, "run", return_value={"changed": False}),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def _load(self):
        for key, value in (("was_live", False), ("last_open_date", ""), ("last_title", ""),
                           ("last_title_notified_at", ""), ("heartbeat", "2026-12-04")):
            self.state.setdefault(key, value)
        return self.state

    def test_three_failures_send_one_alert(self):
        with mock.patch.object(chzzk_watch, "fetch_live_status", side_effect=RuntimeError("치지직 API 오류")):
            codes = [chzzk_watch.main() for _ in range(4)]
        self.assertEqual(codes, [1, 1, 1, 1])
        self.assertEqual(len(self.sent), 1)
        self.assertIn("치지직 알림 봇", self.sent[0]["embeds"][0]["title"])
        self.assertEqual(self.state["guard"]["fails"], 4)

    def test_success_resets_guard(self):
        self.state["guard"] = {"fails": 2, "first_fail_at": at(0).isoformat(), "last_error": "x", "alerted_at": ""}
        body = {"status": "CLOSE", "liveTitle": "지난 방송", "openDate": "2026-12-03 20:00:00"}
        with mock.patch.object(chzzk_watch, "fetch_live_status", return_value=body):
            self.assertEqual(chzzk_watch.main(), 0)
        self.assertEqual(self.state["guard"]["fails"], 0)


class ScheduleWatchGuardTest(unittest.TestCase):
    def setUp(self):
        self.state = {"notified": {}, "heartbeat": "2026-12-04"}
        self.sent = []
        patches = [
            mock.patch.object(schedule_watch, "delivery_ready", return_value=(True, "테스트")),
            mock.patch.object(schedule_watch, "send_payload",
                              side_effect=lambda p: self.sent.append(p) or 200),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_run_records_failure_and_raises(self):
        with mock.patch.object(schedule_watch, "fetch_schedules", side_effect=RuntimeError("일정 API 오류")):
            with self.assertRaises(RuntimeError):
                schedule_watch.run(self.state, now=at(0))
        self.assertEqual(self.state["guard"]["fails"], 1)
        self.assertEqual(self.sent, [])

    def test_three_failures_send_one_alert(self):
        with mock.patch.object(schedule_watch, "fetch_schedules", side_effect=RuntimeError("일정 API 오류")):
            for minute in (0, 5, 10, 15):
                with self.assertRaises(RuntimeError):
                    schedule_watch.run(self.state, now=at(minute))
        self.assertEqual(len(self.sent), 1)
        self.assertIn("확정 방송 알림", self.sent[0]["embeds"][0]["title"])

    def test_json_change_detected_for_guard(self):
        with mock.patch.object(schedule_watch, "fetch_schedules", side_effect=RuntimeError("x")):
            with self.assertRaises(RuntimeError):
                schedule_watch.run(self.state, now=at(0))
        self.assertIn("guard", self.state)

    def test_send_alert_skipped_when_not_configured(self):
        st = {"notified": {}}
        with mock.patch.object(schedule_watch, "delivery_ready", return_value=(False, "알림이 꺼져 있습니다")):
            with mock.patch.object(schedule_watch, "fetch_schedules", side_effect=RuntimeError("x")):
                for minute in (0, 5, 10):
                    with self.assertRaises(RuntimeError):
                        schedule_watch.run(st, now=at(minute))
        self.assertEqual(st["guard"]["fails"], 3)
        self.assertEqual(st["guard"]["alerted_at"], "")


if __name__ == "__main__":
    unittest.main()
