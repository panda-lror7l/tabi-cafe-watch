import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cafe_watch


class MentionTest(unittest.TestCase):
    def test_default_is_everyone(self):
        content, allowed = cafe_watch.mention_parts()
        self.assertEqual(content, "@everyone")
        self.assertEqual(allowed, {"parse": ["everyone"]})

    def test_here(self):
        self.assertEqual(cafe_watch.mention_parts("here")[0], "@here")

    def test_role(self):
        content, allowed = cafe_watch.mention_parts("role:123456789012345678")
        self.assertEqual(content, "<@&123456789012345678>")
        self.assertEqual(allowed, {"parse": [], "roles": ["123456789012345678"]})

    def test_role_with_wrapper(self):
        self.assertEqual(cafe_watch.mention_parts("role:<@&111>")[0], "<@&111>")

    def test_broken_role_falls_back_to_everyone(self):
        self.assertEqual(cafe_watch.mention_parts("role:abc")[0], "@everyone")

    def test_none(self):
        content, allowed = cafe_watch.mention_parts("none")
        self.assertEqual(content, "")
        self.assertEqual(allowed, {"parse": []})


class KeywordTest(unittest.TestCase):
    def setUp(self):
        self.patch = mock.patch.multiple(cafe_watch, INCLUDE_KEYWORDS=[], EXCLUDE_KEYWORDS=[])
        self.patch.start()

    def tearDown(self):
        self.patch.stop()

    def test_no_keywords_passes_everything(self):
        self.assertTrue(cafe_watch.keyword_ok("휴방 공지"))

    def test_include(self):
        with mock.patch.object(cafe_watch, "INCLUDE_KEYWORDS", ["방송"]):
            self.assertTrue(cafe_watch.keyword_ok("[공지] 오늘 방송 안내"))
            self.assertFalse(cafe_watch.keyword_ok("생일 축하"))

    def test_exclude_wins(self):
        with mock.patch.object(cafe_watch, "EXCLUDE_KEYWORDS", ["휴방"]):
            self.assertTrue(cafe_watch.keyword_ok("방송 공지"))
            self.assertFalse(cafe_watch.keyword_ok("오늘은 휴방입니다"))

    def test_case_insensitive(self):
        with mock.patch.object(cafe_watch, "INCLUDE_KEYWORDS", ["live"]):
            self.assertTrue(cafe_watch.keyword_ok("LIVE 예고"))


ARTICLE = {
    "id": "1155043",
    "subject": "오늘 방송 공지",
    "nickname": "아라하시 타비",
    "writer_id": "",
    "menu": "⭐│타비",
    "written": 1796292276200,
    "image": "https://example.com/thumb.jpg",
    "url": "https://cafe.naver.com/tteokbokk1/1155043",
}


class EmbedTest(unittest.TestCase):
    def test_extended_card(self):
        with mock.patch.object(cafe_watch, "fetch_preview", return_value="본문 미리보기입니다"):
            embed = cafe_watch.build_embed(ARTICLE)
        self.assertEqual(embed["title"], "오늘 방송 공지")
        self.assertEqual(embed["description"], "본문 미리보기입니다")
        self.assertEqual(embed["author"]["name"], "아라하시 타비님의 새 글")
        fields = {f["name"]: f["value"] for f in embed["fields"]}
        self.assertEqual(fields["게시판"], "⭐│타비")
        self.assertEqual(fields["작성"], "2026-12-03 19:04 · <t:1796292276:R>")
        self.assertTrue(embed["timestamp"].endswith("+09:00"))
        self.assertEqual(embed["image"]["url"], "https://example.com/thumb.jpg")

    def test_card_without_preview_keeps_title(self):
        with mock.patch.object(cafe_watch, "fetch_preview", return_value=""):
            embed = cafe_watch.build_embed(ARTICLE)
        self.assertNotIn("description", embed)

    def test_card_relative_tag_uses_written_time(self):
        with mock.patch.object(cafe_watch, "fetch_preview", return_value=""):
            embed = cafe_watch.build_embed(ARTICLE)
        field = next(f for f in embed["fields"] if f["name"] == "작성")
        # 디스코드가 읽는 시각 태그(<t:유닉스초:R>)가 글 작성 시각과 같은지
        self.assertIn(f"<t:{ARTICLE['written'] // 1000}:R>", field["value"])
        self.assertRegex(field["value"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2} · <t:\d+:R>$")

    def test_card_without_written_time_has_no_time_field(self):
        article = dict(ARTICLE, written=None)
        with mock.patch.object(cafe_watch, "fetch_preview", return_value=""):
            embed = cafe_watch.build_embed(article)
        self.assertNotIn("작성", [f["name"] for f in embed["fields"]])
        self.assertNotIn("timestamp", embed)

    def test_payload_keeps_button_and_everyone(self):
        payload = cafe_watch.embed(ARTICLE)
        self.assertEqual(payload["content"], "@everyone")
        self.assertEqual(payload["allowed_mentions"], {"parse": ["everyone"]})
        button = payload["components"][0]["components"][0]
        self.assertEqual(button["url"], ARTICLE["url"])
        self.assertEqual(button["style"], 5)

    def test_written_label_uses_kst(self):
        self.assertEqual(cafe_watch.written_label(ARTICLE), "2026-12-03 19:04")


class PreviewTest(unittest.TestCase):
    def _preview(self, body):
        with mock.patch.multiple(cafe_watch, CLUB_ID="29424353", SHOW_PREVIEW=True, PREVIEW_LENGTH=120), \
                mock.patch.object(cafe_watch, "http", return_value=body):
            return cafe_watch.fetch_preview("1155043")

    def test_public_article(self):
        body = '{"result": {"article": {"isReadable": true, "contentHtml": "<p>안녕<br>하세요</p>"}}}'.encode("utf-8")
        self.assertEqual(self._preview(body), "안녕 하세요")

    def test_member_only_code(self):
        self.assertEqual(self._preview('{"result": "0004"}'.encode("utf-8")), "")

    def test_not_readable(self):
        body = '{"result": {"article": {"isReadable": false, "contentHtml": "<p>x</p>"}}}'.encode("utf-8")
        self.assertEqual(self._preview(body), "")

    def test_http_error(self):
        with mock.patch.object(cafe_watch, "http", side_effect=RuntimeError("HTTP 401")):
            with mock.patch.object(cafe_watch, "CLUB_ID", "29424353"), \
                    mock.patch.object(cafe_watch, "SHOW_PREVIEW", True):
                self.assertEqual(cafe_watch.fetch_preview("1155043"), "")

    def test_clip(self):
        body = ('{"result": {"article": {"isReadable": true, "contentHtml": "<p>%s</p>"}}}'
                % ("가" * 200)).encode("utf-8")
        text = self._preview(body)
        self.assertTrue(text.endswith("…"))
        self.assertLessEqual(len(text), 121)


if __name__ == "__main__":
    unittest.main()
