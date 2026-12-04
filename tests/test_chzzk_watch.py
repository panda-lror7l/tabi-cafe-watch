import json
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import chzzk_watch

UTC = timezone.utc
OPEN_DATE = "2026-12-03 20:00:00"


def at(*args):
    return datetime(*args, tzinfo=UTC)


class SettingTest(unittest.TestCase):
    def test_off_by_default_without_config(self):
        with mock.patch.dict(os.environ, {"CHZZK_NOTIFY_TITLE_CHANGE": ""}), \
                mock.patch.object(chzzk_watch, "CONFIG", {}):
            self.assertFalse(chzzk_watch.flag_setting("CHZZK_NOTIFY_TITLE_CHANGE", "notify_title_change", False))

    def test_config_true(self):
        with mock.patch.dict(os.environ, {"CHZZK_NOTIFY_TITLE_CHANGE": ""}), \
                mock.patch.object(chzzk_watch, "CONFIG", {"notify_title_change": True}):
            self.assertTrue(chzzk_watch.flag_setting("CHZZK_NOTIFY_TITLE_CHANGE", "notify_title_change", False))

    def test_env_overrides_config(self):
        with mock.patch.dict(os.environ, {"CHZZK_NOTIFY_TITLE_CHANGE": "false"}), \
                mock.patch.object(chzzk_watch, "CONFIG", {"notify_title_change": True}):
            self.assertFalse(chzzk_watch.flag_setting("CHZZK_NOTIFY_TITLE_CHANGE", "notify_title_change", False))

    def test_cooldown_default_is_ten_minutes(self):
        with mock.patch.dict(os.environ, {"CHZZK_TITLE_COOLDOWN_MIN": ""}), \
                mock.patch.object(chzzk_watch, "CONFIG", {}):
            self.assertEqual(chzzk_watch.number_setting("CHZZK_TITLE_COOLDOWN_MIN", "title_change_cooldown_minutes", 10), 10)

    def test_cooldown_from_config(self):
        with mock.patch.dict(os.environ, {"CHZZK_TITLE_COOLDOWN_MIN": ""}), \
                mock.patch.object(chzzk_watch, "CONFIG", {"title_change_cooldown_minutes": 30}):
            self.assertEqual(chzzk_watch.number_setting("CHZZK_TITLE_COOLDOWN_MIN", "title_change_cooldown_minutes", 10), 30)

    def test_repo_config_turns_notice_on(self):
        with open(os.path.join(ROOT, "chzzk_config.json"), encoding="utf-8") as f:
            config = json.load(f)
        self.assertIs(config["notify_title_change"], True)
        self.assertEqual(config["title_change_cooldown_minutes"], 10)


class TitleChangeReasonTest(unittest.TestCase):
    def state(self, title="원래 제목", notified="2026-12-03T10:00:00+00:00"):
        return {"last_title": title, "last_title_notified_at": notified}

    def check(self, st, title, now, enabled=True, cooldown=10):
        return chzzk_watch.title_change_reason(st, title, now, enabled=enabled, cooldown_min=cooldown)

    def test_same_title_is_ignored(self):
        ok, reason = self.check(self.state(), "원래 제목", at(2026, 12, 3, 11, 0))
        self.assertFalse(ok)
        self.assertIn("같은 제목", reason)

    def test_empty_title_is_ignored(self):
        ok, _ = self.check(self.state(), "   ", at(2026, 12, 3, 11, 0))
        self.assertFalse(ok)

    def test_disabled(self):
        ok, _ = self.check(self.state(), "새 제목", at(2026, 12, 3, 11, 0), enabled=False)
        self.assertFalse(ok)

    def test_first_observation_without_previous_title(self):
        ok, _ = self.check({"last_title": ""}, "새 제목", at(2026, 12, 3, 11, 0))
        self.assertFalse(ok)

    def test_change_after_cooldown(self):
        ok, reason = self.check(self.state(), "새 제목", at(2026, 12, 3, 10, 10))
        self.assertTrue(ok)
        self.assertIn("새 제목", reason)

    def test_change_inside_cooldown(self):
        ok, _ = self.check(self.state(), "새 제목", at(2026, 12, 3, 10, 9, 59))
        self.assertFalse(ok)

    def test_change_without_notified_time(self):
        ok, _ = self.check(self.state(notified=""), "새 제목", at(2026, 12, 3, 10, 1))
        self.assertTrue(ok)

    def test_broken_notified_time_is_treated_as_missing(self):
        ok, _ = self.check(self.state(notified="어제"), "새 제목", at(2026, 12, 3, 10, 1))
        self.assertTrue(ok)

    def test_title_is_trimmed(self):
        ok, _ = self.check(self.state("원래 제목"), "  원래 제목  ", at(2026, 12, 3, 11, 0))
        self.assertFalse(ok)


class TitlePayloadTest(unittest.TestCase):
    def setUp(self):
        self.live = {
            "liveTitle": "공포게임 시작",
            "openDate": OPEN_DATE,
            "liveCategory": "game",
            "liveCategoryValue": "공포게임",
            "status": "OPEN",
        }
        self.channel = {"channelName": "아라하시 타비", "channelImageUrl": "https://example.com/c.jpg"}

    def test_embed(self):
        payload = chzzk_watch.build_title_payload(self.live, self.channel, None, "저챗")
        embed = payload["embeds"][0]
        self.assertEqual(embed["title"], "📝 공포게임 시작")
        self.assertEqual(embed["description"], "이전 제목: 저챗")
        self.assertEqual(embed["footer"]["text"], "CHZZK 방제 변경 알림")
        self.assertEqual(embed["author"]["name"], "아라하시 타비 · 방제 변경")
        fields = {f["name"]: f["value"] for f in embed["fields"]}
        self.assertEqual(fields["카테고리"], "공포게임")
        self.assertEqual(fields["방송 시작"], "2026-12-03 20:00 · <t:1796295600:R>")
        self.assertEqual(embed["timestamp"], "2026-12-03T11:00:00+00:00")

    def test_start_field_without_open_time(self):
        live = dict(self.live, openDate="")
        embed = chzzk_watch.build_payload(live, self.channel, None)["embeds"][0]
        fields = {f["name"]: f["value"] for f in embed["fields"]}
        self.assertEqual(fields["방송 시작"], "-")
        self.assertNotIn("timestamp", embed)
        self.assertNotIn("timestamp", chzzk_watch.build_title_payload(live, self.channel, None)["embeds"][0])

    def test_start_field_keeps_unknown_format(self):
        live = dict(self.live, openDate="어제 밤")
        embed = chzzk_watch.build_payload(live, self.channel, None)["embeds"][0]
        fields = {f["name"]: f["value"] for f in embed["fields"]}
        self.assertEqual(fields["방송 시작"], "어제 밤")
        self.assertNotIn("timestamp", embed)

    def test_start_field_accepts_iso_with_offset(self):
        live = dict(self.live, openDate="2026-12-03T20:00:00+09:00")
        embed = chzzk_watch.build_payload(live, self.channel, None)["embeds"][0]
        fields = {f["name"]: f["value"] for f in embed["fields"]}
        self.assertEqual(fields["방송 시작"], "2026-12-03 20:00 · <t:1796295600:R>")
        self.assertEqual(embed["timestamp"], "2026-12-03T11:00:00+00:00")

    def test_no_mention(self):
        payload = chzzk_watch.build_title_payload(self.live, self.channel, None, "저챗")
        self.assertNotIn("content", payload)
        self.assertNotIn("allowed_mentions", payload)

    def test_button_links_to_live(self):
        payload = chzzk_watch.build_title_payload(self.live, self.channel, None, "저챗")
        button = payload["components"][0]["components"][0]
        self.assertEqual(button["label"], "방송 보기")
        self.assertEqual(button["style"], 5)
        self.assertEqual(button["url"], chzzk_watch.LIVE_URL)

    def test_description_skipped_for_same_or_missing_previous(self):
        for previous in ("", "공포게임 시작"):
            embed = chzzk_watch.build_title_payload(self.live, self.channel, None, previous)["embeds"][0]
            self.assertNotIn("description", embed)

    def test_test_prefix(self):
        embed = chzzk_watch.build_title_payload(self.live, self.channel, None, "저챗", test=True)["embeds"][0]
        self.assertTrue(embed["title"].startswith("[테스트] "))

    def test_thumbnail_and_channel_icon(self):
        embed = chzzk_watch.build_title_payload(self.live, self.channel, "https://example.com/t.jpg", "")["embeds"][0]
        self.assertEqual(embed["thumbnail"]["url"], "https://example.com/c.jpg")
        self.assertEqual(embed["image"]["url"], "https://example.com/t.jpg")

    def test_without_channel_info(self):
        embed = chzzk_watch.build_title_payload(self.live, {}, None, "")["embeds"][0]
        self.assertEqual(embed["author"]["name"], "치지직 · 방제 변경")
        self.assertNotIn("thumbnail", embed)


class RunWatchTest(unittest.TestCase):
    def setUp(self):
        self.state = {}
        self.sent = []
        self.saved = []

        def fake_load():
            self.state.setdefault("was_live", False)
            self.state.setdefault("last_open_date", "")
            self.state.setdefault("last_title", "")
            self.state.setdefault("last_title_notified_at", "")
            self.state.setdefault("heartbeat", "")
            return self.state

        patches = [
            mock.patch.object(chzzk_watch, "load_state", side_effect=fake_load),
            mock.patch.object(chzzk_watch, "save_state", side_effect=self.saved.append),
            mock.patch.object(chzzk_watch, "bot_ready", return_value=None),
            mock.patch.object(chzzk_watch, "fetch_channel", return_value={"channelName": "아라하시 타비"}),
            mock.patch.object(chzzk_watch, "fetch_live_detail", return_value={}),
            mock.patch.object(chzzk_watch, "send_discord",
                              side_effect=lambda p: self.sent.append(p) or (200, "{}")),
            mock.patch.object(chzzk_watch.schedule_watch, "run", return_value={"changed": False}),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def run_once(self, title, status="OPEN", open_date=OPEN_DATE, now=None, enabled=True, cooldown=10):
        body = {
            "status": status,
            "liveTitle": title,
            "openDate": open_date,
            "liveCategory": "talk",
            "liveCategoryValue": "저챗",
        }
        with mock.patch.object(chzzk_watch, "TITLE_NOTIFY_ENABLED", enabled), \
                mock.patch.object(chzzk_watch, "TITLE_COOLDOWN_MIN", cooldown), \
                mock.patch.object(chzzk_watch, "fetch_live_status", return_value=body):
            return chzzk_watch.run_watch(now=now or at(2026, 12, 3, 11, 0))

    def test_start_notice_records_title(self):
        self.assertEqual(self.run_once("첫 방송"), 0)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("@everyone", self.sent[0]["content"])
        self.assertTrue(self.state["was_live"])
        self.assertEqual(self.state["last_title"], "첫 방송")
        self.assertEqual(self.state["last_title_notified_at"], "")
        self.assertEqual(len(self.saved), 1)

    def test_first_title_change_right_after_start_is_sent(self):
        self.run_once("첫 방송", now=at(2026, 12, 3, 11, 0))
        self.run_once("공포게임", now=at(2026, 12, 3, 11, 1))
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.sent[1]["embeds"][0]["title"], "📝 공포게임")
        self.assertEqual(self.state["last_title"], "공포게임")

    def test_title_change_after_cooldown_notifies_once(self):
        self.run_once("첫 방송", now=at(2026, 12, 3, 11, 0))
        self.run_once("첫 방송", now=at(2026, 12, 3, 11, 5))
        self.assertEqual(len(self.sent), 1)

        self.run_once("공포게임", now=at(2026, 12, 3, 11, 11))
        self.assertEqual(len(self.sent), 2)
        embed = self.sent[1]["embeds"][0]
        self.assertEqual(embed["title"], "📝 공포게임")
        self.assertEqual(embed["description"], "이전 제목: 첫 방송")
        self.assertEqual(self.state["last_title"], "공포게임")

        self.run_once("공포게임", now=at(2026, 12, 3, 11, 20))
        self.assertEqual(len(self.sent), 2)

    def test_title_change_inside_cooldown_is_held(self):
        self.run_once("첫 방송", now=at(2026, 12, 3, 11, 0))
        self.run_once("공포게임", now=at(2026, 12, 3, 11, 5))
        self.assertEqual(len(self.sent), 2)
        self.run_once("공포게임 2", now=at(2026, 12, 3, 11, 11))
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.state["last_title"], "공포게임")

        # 쿨다운이 지나면 그때의 최신 제목으로 한 번만 알립니다.
        self.run_once("공포게임 2", now=at(2026, 12, 3, 11, 15))
        self.assertEqual(len(self.sent), 3)
        self.assertEqual(self.sent[2]["embeds"][0]["title"], "📝 공포게임 2")

    def test_rapid_changes_are_bundled(self):
        self.run_once("첫 방송", now=at(2026, 12, 3, 11, 0))
        for minute in range(1, 10):
            self.run_once(f"제목 {minute}", now=at(2026, 12, 3, 11, minute))
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.sent[1]["embeds"][0]["title"], "📝 제목 1")
        self.run_once("제목 10", now=at(2026, 12, 3, 11, 16))
        self.assertEqual(len(self.sent), 3)
        self.assertEqual(self.sent[2]["embeds"][0]["title"], "📝 제목 10")

    def test_disabled_sends_nothing_extra(self):
        self.state = {"was_live": True, "last_open_date": OPEN_DATE,
                      "last_title": "첫 방송", "last_title_notified_at": at(2026, 12, 3, 10, 0).isoformat(),
                      "heartbeat": "2026-12-03"}
        self.run_once("공포게임", now=at(2026, 12, 3, 11, 0), enabled=False)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.state["last_title"], "첫 방송")

    def test_legacy_state_without_title_is_baselined(self):
        self.state = {"was_live": True, "last_open_date": OPEN_DATE, "heartbeat": "2026-12-03"}
        self.run_once("진행 중 방송", now=at(2026, 12, 3, 11, 0))
        self.assertEqual(self.sent, [])
        self.assertEqual(self.state["last_title"], "진행 중 방송")

    def test_new_stream_after_end_notifies_start_again(self):
        self.run_once("첫 방송", now=at(2026, 12, 3, 11, 0))
        self.run_once("첫 방송", status="CLOSE", now=at(2026, 12, 3, 13, 0))
        self.assertFalse(self.state["was_live"])
        self.run_once("두 번째 방송", open_date="2026-12-03 18:00:00", now=at(2026, 12, 3, 18, 1))
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.sent[1]["embeds"][0]["title"], "🔴 두 번째 방송")
        self.assertEqual(self.state["last_title"], "두 번째 방송")

    def test_new_open_date_notifies_even_if_state_said_live(self):
        self.state = {"was_live": True, "last_open_date": "2026-12-02 20:00:00",
                      "last_title": "어제 방송", "last_title_notified_at": at(2026, 12, 2, 20, 0).isoformat()}
        self.run_once("오늘 방송", now=at(2026, 12, 3, 11, 0))
        self.assertEqual(len(self.sent), 1)
        self.assertIn("@everyone", self.sent[0]["content"])

    def test_bot_not_ready_on_start(self):
        with mock.patch.object(chzzk_watch, "bot_ready", return_value="DISCORD_TOKEN 이 비어 있습니다"):
            self.assertEqual(self.run_once("첫 방송"), 1)
        self.assertEqual(self.sent, [])
        self.assertFalse(self.state.get("was_live", False))

    def test_send_failure_keeps_title_for_retry(self):
        self.state = {"was_live": True, "last_open_date": OPEN_DATE,
                      "last_title": "첫 방송", "last_title_notified_at": at(2026, 12, 3, 10, 0).isoformat()}
        with mock.patch.object(chzzk_watch, "send_discord", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                self.run_once("공포게임", now=at(2026, 12, 3, 11, 0))
        self.assertEqual(self.state["last_title"], "첫 방송")

    def test_title_change_does_not_touch_open_date(self):
        self.run_once("첫 방송", now=at(2026, 12, 3, 11, 0))
        self.run_once("공포게임", now=at(2026, 12, 3, 11, 11))
        self.assertEqual(self.state["last_open_date"], OPEN_DATE)


if __name__ == "__main__":
    unittest.main()
