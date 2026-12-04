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

    def test_close_notice_off_by_default(self):
        with mock.patch.dict(os.environ, {"CHZZK_NOTIFY_ON_CLOSE": ""}), \
                mock.patch.object(chzzk_watch, "CONFIG", {}):
            self.assertFalse(chzzk_watch.flag_setting("CHZZK_NOTIFY_ON_CLOSE", "notify_on_close", False))

    def test_close_notice_from_config(self):
        with mock.patch.dict(os.environ, {"CHZZK_NOTIFY_ON_CLOSE": ""}), \
                mock.patch.object(chzzk_watch, "CONFIG", {"notify_on_close": True}):
            self.assertTrue(chzzk_watch.flag_setting("CHZZK_NOTIFY_ON_CLOSE", "notify_on_close", False))

    def test_close_notice_env_overrides_config(self):
        with mock.patch.dict(os.environ, {"CHZZK_NOTIFY_ON_CLOSE": "false"}), \
                mock.patch.object(chzzk_watch, "CONFIG", {"notify_on_close": True}):
            self.assertFalse(chzzk_watch.flag_setting("CHZZK_NOTIFY_ON_CLOSE", "notify_on_close", False))

    def test_repo_config_keeps_close_notice_off(self):
        with open(os.path.join(ROOT, "chzzk_config.json"), encoding="utf-8") as f:
            config = json.load(f)
        self.assertIs(config["notify_on_close"], False)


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


class CloseDurationTest(unittest.TestCase):
    def test_formats_hours_and_minutes(self):
        cases = {
            3 * 3600 + 12 * 60: "약 3시간 12분",
            42 * 60: "약 42분",
            2 * 3600: "약 2시간",
            10 * 3600 + 30 * 60: "약 10시간 30분",
        }
        for seconds, expected in cases.items():
            self.assertEqual(chzzk_watch.format_duration(seconds), expected)

    def test_under_one_minute(self):
        for seconds in (0, 1, 29, -30):
            self.assertEqual(chzzk_watch.format_duration(seconds), "1분 미만")

    def test_rounds_to_nearest_minute(self):
        self.assertEqual(chzzk_watch.format_duration(59 * 60 + 40), "약 1시간")
        self.assertEqual(chzzk_watch.format_duration(3 * 3600 + 12 * 60 + 29), "약 3시간 12분")

    def test_duration_text_reads_state_date_as_kst(self):
        now = at(2026, 12, 4, 13, 12)
        self.assertEqual(chzzk_watch.duration_text("2026-12-04 20:00:00", now), "약 2시간 12분 방송")

    def test_duration_text_accepts_iso_with_offset(self):
        now = at(2026, 12, 4, 13, 12)
        self.assertEqual(chzzk_watch.duration_text("2026-12-04T20:00:00+09:00", now), "약 2시간 12분 방송")

    def test_duration_text_without_or_broken_date(self):
        now = at(2026, 12, 4, 13, 12)
        for raw in ("", "   ", "어제 밤"):
            self.assertEqual(chzzk_watch.duration_text(raw, now), "확인할 수 없음")


class ClosePayloadTest(unittest.TestCase):
    def setUp(self):
        self.live = {
            "liveTitle": "마무리 잡담",
            "openDate": OPEN_DATE,
            "liveCategory": "talk",
            "liveCategoryValue": "저챗",
            "status": "CLOSE",
        }
        self.channel = {"channelName": "아라하시 타비", "channelImageUrl": "https://example.com/c.jpg"}

    def test_embed(self):
        embed = chzzk_watch.build_close_payload(self.live, self.channel, "약 3시간 12분 방송")["embeds"][0]
        self.assertEqual(embed["title"], "🌙 방송 종료 · 마무리 잡담")
        self.assertEqual(embed["footer"]["text"], "CHZZK 방송 종료 알림")
        self.assertEqual(embed["author"]["name"], "아라하시 타비 · 방송 종료")
        fields = {f["name"]: f["value"] for f in embed["fields"]}
        self.assertEqual(fields["방송 시간"], "약 3시간 12분 방송")
        self.assertEqual(fields["방송 시작"], "2026-12-03 20:00 · <t:1796295600:R>")
        self.assertEqual(fields["카테고리"], "저챗")

    def test_card_has_no_timestamp_from_start(self):
        embed = chzzk_watch.build_close_payload(self.live, self.channel, "약 1시간 방송")["embeds"][0]
        self.assertNotIn("timestamp", embed)

    def test_no_mention(self):
        payload = chzzk_watch.build_close_payload(self.live, self.channel, "약 1시간 방송")
        self.assertNotIn("content", payload)
        self.assertNotIn("allowed_mentions", payload)

    def test_button_links_to_channel_not_live(self):
        payload = chzzk_watch.build_close_payload(self.live, self.channel, "약 1시간 방송")
        button = payload["components"][0]["components"][0]
        self.assertEqual(button["label"], "채널 가기")
        self.assertEqual(button["style"], 5)
        self.assertEqual(button["url"], chzzk_watch.CHANNEL_URL)

    def test_test_prefix(self):
        embed = chzzk_watch.build_close_payload(self.live, self.channel, "약 1시간 방송", test=True)["embeds"][0]
        self.assertTrue(embed["title"].startswith("[테스트] "))

    def test_without_channel_info(self):
        embed = chzzk_watch.build_close_payload(self.live, {}, "약 1시간 방송")["embeds"][0]
        self.assertEqual(embed["author"]["name"], "치지직 · 방송 종료")
        self.assertNotIn("thumbnail", embed)

    def test_missing_title_and_open_date(self):
        embed = chzzk_watch.build_close_payload({"liveTitle": ""}, {}, "확인할 수 없음")["embeds"][0]
        self.assertEqual(embed["title"], "🌙 방송 종료 · 생방송")
        fields = {f["name"]: f["value"] for f in embed["fields"]}
        self.assertEqual(fields["방송 시작"], "-")
        self.assertEqual(fields["카테고리"], "미설정")

    def test_long_title_fits_discord_limit(self):
        embed = chzzk_watch.build_close_payload({"liveTitle": "가" * 400}, {}, "약 1시간 방송")["embeds"][0]
        self.assertLessEqual(len(embed["title"]), 256)
        self.assertTrue(embed["title"].endswith("…"))
        test_embed = chzzk_watch.build_close_payload({"liveTitle": "가" * 400}, {}, "약 1시간 방송", test=True)["embeds"][0]
        self.assertLessEqual(len(test_embed["title"]), 256)

    def test_channel_icon_and_thumbnail(self):
        embed = chzzk_watch.build_close_payload(self.live, self.channel, "약 1시간 방송")["embeds"][0]
        self.assertEqual(embed["author"]["icon_url"], "https://example.com/c.jpg")
        self.assertEqual(embed["thumbnail"]["url"], "https://example.com/c.jpg")


class CloseNoticeRunTest(unittest.TestCase):
    def setUp(self):
        self.state = {}
        self.sent = []
        self.saved = []
        self.detail = {}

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
            mock.patch.object(chzzk_watch, "fetch_live_detail", side_effect=lambda: self.detail),
            mock.patch.object(chzzk_watch, "send_discord",
                              side_effect=lambda p: self.sent.append(p) or (200, "{}")),
            mock.patch.object(chzzk_watch.schedule_watch, "run", return_value={"changed": False}),
            mock.patch.object(chzzk_watch, "TITLE_NOTIFY_ENABLED", False),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def run_once(self, status="CLOSE", title="", open_date="", now=None, enabled=True, dry_run=False):
        body = {
            "status": status,
            "liveTitle": title,
            "openDate": open_date,
            "liveCategory": "talk",
            "liveCategoryValue": "저챗",
        }
        with mock.patch.object(chzzk_watch, "CLOSE_NOTIFY_ENABLED", enabled), \
                mock.patch.object(chzzk_watch, "fetch_live_status", return_value=body):
            return chzzk_watch.run_watch(now=now or at(2026, 12, 4, 13, 12), dry_run=dry_run)

    def live_state(self, **extra):
        st = {"was_live": True, "last_open_date": "2026-12-04 20:00:00",
              "last_title": "마무리 잡담", "last_title_notified_at": "", "heartbeat": "2026-12-04"}
        st.update(extra)
        self.state = st
        return st

    def test_sends_summary_with_duration_and_title(self):
        self.live_state()
        self.assertEqual(self.run_once(), 0)
        self.assertEqual(len(self.sent), 1)
        embed = self.sent[0]["embeds"][0]
        self.assertEqual(embed["title"], "🌙 방송 종료 · 마무리 잡담")
        fields = {f["name"]: f["value"] for f in embed["fields"]}
        self.assertEqual(fields["방송 시간"], "약 2시간 12분 방송")
        self.assertFalse(self.state["was_live"])

    def test_disabled_sends_nothing(self):
        self.live_state()
        self.assertEqual(self.run_once(enabled=False), 0)
        self.assertEqual(self.sent, [])
        self.assertFalse(self.state["was_live"])

    def test_sent_only_once(self):
        self.live_state()
        self.run_once()
        self.run_once()
        self.assertEqual(len(self.sent), 1)

    def test_status_title_wins(self):
        self.live_state()
        self.run_once(title="종료 직전 제목")
        self.assertEqual(self.sent[0]["embeds"][0]["title"], "🌙 방송 종료 · 종료 직전 제목")

    def test_detail_title_used_when_status_has_none(self):
        self.live_state()
        self.detail = {"liveTitle": "상세 제목"}
        self.run_once()
        self.assertEqual(self.sent[0]["embeds"][0]["title"], "🌙 방송 종료 · 상세 제목")

    def test_state_title_used_as_last_resort(self):
        self.live_state()
        self.run_once()
        self.assertEqual(self.sent[0]["embeds"][0]["title"], "🌙 방송 종료 · 마무리 잡담")

    def test_open_date_from_status_when_state_missing(self):
        self.live_state(last_open_date="")
        self.run_once(open_date="2026-12-04 20:00:00")
        fields = {f["name"]: f["value"] for f in self.sent[0]["embeds"][0]["fields"]}
        self.assertEqual(fields["방송 시간"], "약 2시간 12분 방송")

    def test_unknown_duration_when_open_date_missing(self):
        self.live_state(last_open_date="")
        self.run_once()
        fields = {f["name"]: f["value"] for f in self.sent[0]["embeds"][0]["fields"]}
        self.assertEqual(fields["방송 시간"], "확인할 수 없음")

    def test_no_everyone_mention(self):
        self.live_state()
        self.run_once()
        self.assertNotIn("content", self.sent[0])
        self.assertNotIn("allowed_mentions", self.sent[0])

    def test_send_failure_keeps_state_for_retry(self):
        self.live_state()
        with mock.patch.object(chzzk_watch, "send_discord", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                self.run_once()
        self.assertTrue(self.state["was_live"])

    def test_bot_not_ready_keeps_state(self):
        self.live_state()
        with mock.patch.object(chzzk_watch, "bot_ready", return_value="DISCORD_TOKEN 이 비어 있습니다"):
            self.assertEqual(self.run_once(), 1)
        self.assertEqual(self.sent, [])
        self.assertTrue(self.state["was_live"])

    def test_open_then_close_sends_start_and_summary(self):
        self.state = {"was_live": False, "last_open_date": "", "last_title": ""}
        self.run_once(status="OPEN", title="첫 방송", open_date="2026-12-04 22:00:00",
                      now=at(2026, 12, 4, 13, 5))
        self.run_once(status="CLOSE", title="", open_date="", now=at(2026, 12, 4, 14, 30))
        self.assertEqual(len(self.sent), 2)
        fields = {f["name"]: f["value"] for f in self.sent[1]["embeds"][0]["fields"]}
        self.assertEqual(fields["방송 시간"], "약 1시간 30분 방송")
        self.assertIn("🔴 첫 방송", self.sent[0]["embeds"][0]["title"])
        self.assertEqual(self.sent[1]["embeds"][0]["title"], "🌙 방송 종료 · 첫 방송")

    def test_close_keeps_last_open_date(self):
        self.live_state()
        self.run_once()
        self.assertEqual(self.state["last_open_date"], "2026-12-04 20:00:00")

    def test_dry_run_sends_nothing_on_close(self):
        self.live_state()
        self.assertEqual(self.run_once(dry_run=True), 0)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.saved, [])

    def test_dry_run_sends_nothing_on_start(self):
        self.state = {"was_live": False, "last_open_date": "", "last_title": ""}
        self.run_once(status="OPEN", title="새 방송", open_date="2026-12-04 22:00:00", dry_run=True)
        self.assertEqual(self.sent, [])
        self.assertEqual(self.saved, [])
        self.assertFalse(self.state["was_live"])


class MainModeTest(unittest.TestCase):
    def test_dry_run_failure_does_not_save_state(self):
        saved = []
        with mock.patch.object(chzzk_watch, "run_watch", side_effect=RuntimeError("boom")), \
                mock.patch.object(chzzk_watch, "save_state", side_effect=saved.append), \
                mock.patch.object(chzzk_watch.sys, "argv", ["chzzk_watch.py", "--dry-run"]):
            self.assertEqual(chzzk_watch.main(), 1)
        self.assertEqual(saved, [])

    def test_watch_failure_records_guard(self):
        recorded = []
        with mock.patch.object(chzzk_watch, "run_watch", side_effect=RuntimeError("boom")), \
                mock.patch.object(chzzk_watch, "load_state", return_value={}), \
                mock.patch.object(chzzk_watch, "save_state", side_effect=recorded.append), \
                mock.patch.object(chzzk_watch.sys, "argv", ["chzzk_watch.py"]):
            self.assertEqual(chzzk_watch.main(), 1)
        self.assertEqual(len(recorded), 1)
        self.assertEqual(recorded[0]["guard"]["fails"], 1)


if __name__ == "__main__":
    unittest.main()
