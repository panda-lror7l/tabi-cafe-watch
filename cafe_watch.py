#!/usr/bin/env python3
"""네이버 카페 특정 작성자 새 글 -> 디스코드 봇(tabi bot) 알림 (GitHub Actions용)

- 설정은 환경변수로 받습니다 (cafe.yml 에서 지정)
  DISCORD_TOKEN      : 디스코드 봇 토큰 (Secrets)
  DISCORD_CHANNEL_ID : 알림을 보낼 채널 ID (Secrets)
  MENTION_TYPE       : everyone(기본) / here / role:역할ID / none
  INCLUDE_KEYWORDS   : 제목에 이 단어가 있어야 알림 (쉼표 구분, 비우면 전체)
  EXCLUDE_KEYWORDS   : 제목에 이 단어가 있으면 알림 안 함 (쉼표 구분)
  SHOW_PREVIEW       : 공개 글 본문 미리보기 (기본 true)
  PREVIEW_LENGTH     : 미리보기 글자 수 (기본 120)
- 최신 1~3페이지(최대 150건)를 확인합니다 (perPage 최대 50, CAFE_PAGES 로 조절)
- 알림 카드에는 게시판, 작성 시간(한국 시간 + 상대 시각), 본문 미리보기, 썸네일이 들어갑니다.
  (본문을 공개로 읽을 수 없는 글은 제목만 보냅니다)
- 이미 본 글 목록은 state.json 에 저장합니다
- 3번 연속 실패하면 state.json 의 guard 에 기록하고 디스코드로 점검 알림을 보냅니다
  (같은 문제는 3시간에 한 번만, 한 번 성공하면 카운터 초기화)
- 처음 실행할 때는 기존 글을 알림 없이 기록만 합니다
- python3 cafe_watch.py --test  : 최근 5페이지에서 지난 글 하나를 찾아 [테스트] 표시로 전송
"""
import html as html_lib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

import bot_guard
import discord_time


def to_int(x):
    try:
        return int(x)
    except Exception:
        return 0


def split_list(text):
    return [x.strip() for x in (text or "").split(",") if x.strip()]


CLUB_ID = os.getenv("CAFE_CLUB_ID", "29424353")
CAFE_NAME = os.getenv("CAFE_URL_NAME", "tteokbokk1")
WRITERS = [w.strip().lower() for w in os.getenv("CAFE_WRITERS", "아라하시 타비").split(",") if w.strip()]
TOKEN = os.getenv("DISCORD_TOKEN", "").strip()
CHANNEL_ID = os.getenv("DISCORD_CHANNEL_ID", "").strip()
MENTION_TYPE = os.getenv("MENTION_TYPE", "everyone").strip().lower()
INCLUDE_KEYWORDS = [k.lower() for k in split_list(os.getenv("INCLUDE_KEYWORDS", ""))]
EXCLUDE_KEYWORDS = [k.lower() for k in split_list(os.getenv("EXCLUDE_KEYWORDS", ""))]
SHOW_PREVIEW = os.getenv("SHOW_PREVIEW", "true").strip().lower() not in ("0", "false", "no", "off")
PREVIEW_LENGTH = max(40, min(to_int(os.getenv("PREVIEW_LENGTH", "120")) or 120, 400))

API = "https://apis.naver.com/cafe-web/cafe2/ArticleListV2dot1.json"
ARTICLE_API = "https://apis.naver.com/cafe-web/cafe-articleapi/v2.1/cafes/{club}/articles/{article}?useCafeId=true&requestFrom=A"
DISCORD_API = "https://discord.com/api/v10"
DISCORD_UA = "DiscordBot (https://github.com/panda-lror7l/tabi-cafe-watch, 1.1)"
STATE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state.json")
UA = "Mozilla/5.0"
KST = timezone(timedelta(hours=9))
HEARTBEAT_DAYS = 7  # 저장소 활동이 끊겨 스케줄이 꺼지지 않게 주 1회 기록
PAGES = int(os.getenv("CAFE_PAGES", "3"))  # 확인할 페이지 수 (perPage=50 이 최대, 3페이지 = 최신 150건)
PAGE_DELAY = 0.3  # 페이지 사이 대기(초)
SEEN_LIMIT = 1000  # state.json 에 남겨 두는 최근 글 수 (3페이지보다 충분히 크게)


def load_state():
    st = {}
    if os.path.exists(STATE_PATH):
        try:
            with open(STATE_PATH, encoding="utf-8") as f:
                st = json.load(f)
        except Exception:
            st = {}
    st.setdefault("seen", [])
    st.setdefault("heartbeat", "")
    return st


def save_state(st):
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=2)
        f.write("\n")


def http(url, data=None, headers=None, retries=2):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, **(headers or {})})
    last = None
    for i in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            last = e
            if e.code == 429:
                time.sleep(min(float(e.headers.get("Retry-After", "2")), 10))
            elif 400 <= e.code < 500:
                raise
        except Exception as e:
            last = e
        time.sleep(2)
    raise last


def fetch_articles(per_page=50, page=1):
    q = urllib.parse.urlencode({
        "search.clubid": CLUB_ID,
        "search.queryType": "lastArticle",
        "search.page": str(page),
        "search.perPage": str(per_page),
    })
    raw = http(f"{API}?{q}", headers={"Accept-Language": "ko-KR,ko;q=0.9"})
    data = json.loads(raw.decode("utf-8"))
    items = ((data.get("message") or {}).get("result") or {}).get("articleList") or []
    out = []
    for a in items:
        aid = a.get("articleId")
        if not aid:
            continue
        out.append({
            "id": str(aid),
            "subject": a.get("subject") or "",
            "nickname": a.get("writerNickname") or a.get("nickname") or "",
            "writer_id": str(a.get("writerId") or a.get("memberKey") or ""),
            "menu": html_lib.unescape(a.get("menuName") or ""),
            "written": to_int(a.get("writeDateTimestamp")) or None,
            "image": a.get("representImage") or None,
            "url": f"https://cafe.naver.com/{CAFE_NAME}/{aid}",
        })
    return out


def fetch_pages(pages=PAGES):
    """1~pages 페이지를 순서대로 받아 id 기준 중복을 제거한 목록을 돌려줍니다."""
    out = []
    ids = set()
    for page in range(1, pages + 1):
        failed = False
        try:
            arts = fetch_articles(page=page)
        except Exception as e:
            print(f"{page}페이지 조회 실패: {e}")
            arts, failed = [], True
        added = 0
        for a in arts:
            if a["id"] in ids:
                continue
            ids.add(a["id"])
            out.append(a)
            added += 1
        print(f"{page}페이지 {len(arts)}건 확인 (새로 추가 {added}건)")
        if not arts and not failed:
            break  # 더 볼 글이 없음
        if page < pages:
            time.sleep(PAGE_DELAY)
    return out


def watched(a):
    return a["nickname"].strip().lower() in WRITERS or a["writer_id"].strip().lower() in WRITERS


def keyword_ok(subject):
    """제목에 포함/제외 키워드를 적용합니다. 둘 다 비어 있으면 모두 통과."""
    text = (subject or "").lower()
    if INCLUDE_KEYWORDS and not any(k in text for k in INCLUDE_KEYWORDS):
        return False
    if EXCLUDE_KEYWORDS and any(k in text for k in EXCLUDE_KEYWORDS):
        return False
    return True


def written_time(a):
    ms = a.get("written")
    if not ms:
        return None
    try:
        return datetime.fromtimestamp(ms / 1000, KST)
    except (OverflowError, OSError, ValueError):
        return None


def written_label(a):
    dt = written_time(a)
    return dt.strftime("%Y-%m-%d %H:%M") if dt else ""


def written_field(a):
    """카드에 넣을 작성 시각: '2026-12-03 19:04 · 3일 전'"""
    dt = written_time(a)
    return f"{written_label(a)} · {discord_time.tag(dt)}" if dt else ""


def html_to_text(body):
    body = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", " ", body, flags=re.S | re.I)
    body = re.sub(r"<br\s*/?>", "\n", body, flags=re.I)
    body = re.sub(r"</(p|div|li|h[1-6])>", "\n", body, flags=re.I)
    body = re.sub(r"<[^>]+>", "", body)
    body = html_lib.unescape(body).replace("\u200b", "").replace("\xa0", " ")
    body = re.sub(r"[ \t]+", " ", body)
    return " ".join(body.split())


def fetch_preview(article_id):
    """공개로 읽을 수 있는 글이면 본문 앞부분을, 아니면 빈 문자열을 돌려줍니다."""
    if not SHOW_PREVIEW or not CLUB_ID.isdigit():
        return ""
    try:
        raw = http(ARTICLE_API.format(club=CLUB_ID, article=article_id),
                   headers={"Accept": "application/json", "Referer": "https://cafe.naver.com/"})
        data = json.loads(raw.decode("utf-8"))
        result = data.get("result")
        if not isinstance(result, dict):
            # 회원 전용 카페는 result 자리에 "0004" 같은 코드가 옵니다
            return ""
        article = result.get("article") or {}
        if article.get("isReadable") is False:
            return ""
        text = html_to_text(article.get("contentHtml") or "")
    except Exception as e:
        print(f"본문 미리보기 생략: {article_id} ({e})")
        return ""
    if len(text) > PREVIEW_LENGTH:
        text = text[:PREVIEW_LENGTH].rstrip() + "…"
    return text


def clip(text, limit):
    text = text or ""
    return text if len(text) <= limit else text[: limit - 1] + "…"


def mention_parts(mention_type=None):
    """@everyone / @here / 역할 멘션 / 없음 을 (본문, allowed_mentions)로 만듭니다."""
    kind = (mention_type or MENTION_TYPE or "everyone").strip().lower()
    if kind in ("none", "off", "없음"):
        return "", {"parse": []}
    if kind == "here":
        return "@here", {"parse": ["everyone"]}
    if kind.startswith("role:"):
        role_id = kind.split(":", 1)[1].strip().lstrip("<@&").rstrip(">")
        if role_id.isdigit():
            return f"<@&{role_id}>", {"parse": [], "roles": [role_id]}
        print(f"MENTION_TYPE 의 역할 ID 가 숫자가 아니라 @everyone 으로 보냅니다: {mention_type!r}")
        return "@everyone", {"parse": ["everyone"]}
    return "@everyone", {"parse": ["everyone"]}


def bot_ready():
    """토큰/채널 설정 확인. 문제가 있으면 설명을 돌려줍니다."""
    if not TOKEN:
        return "DISCORD_TOKEN 이 비어 있습니다 (Secrets 확인)"
    if not CHANNEL_ID:
        return "DISCORD_CHANNEL_ID 가 비어 있습니다 (Secrets 확인)"
    return None


def send_discord(payload):
    """봇 API로 채널에 메시지를 보냅니다. (HTTP 상태코드, 응답 본문)을 돌려줍니다."""
    url = f"{DISCORD_API}/channels/{CHANNEL_ID}/messages"
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bot {TOKEN}",
        "User-Agent": DISCORD_UA,
    }
    last = None
    for _ in range(3):
        req = urllib.request.Request(url, data=data, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            last = f"HTTP {e.code} {detail}"
            if e.code == 429:
                try:
                    wait = float(json.loads(detail).get("retry_after", 2))
                except Exception:
                    wait = 2
                time.sleep(min(wait, 10))
                continue
            if 400 <= e.code < 500:
                raise RuntimeError(last)
            time.sleep(2)
        except Exception as e:
            last = str(e)
            time.sleep(2)
    raise RuntimeError(f"전송 실패: {last}")


def build_embed(a):
    nick = a["nickname"] or a["writer_id"] or "작성자"
    embed = {
        "author": {"name": clip(f"{nick}님의 새 글", 256)},
        "title": clip(a["subject"] or "(제목 없음)", 256),
        "url": a["url"],
        "color": 0x5EC6D8,
        "footer": {"text": "네이버 카페"},
    }
    preview = fetch_preview(a["id"])
    if preview:
        embed["description"] = preview
    fields = []
    if a.get("menu"):
        fields.append({"name": "게시판", "value": clip(a["menu"], 100), "inline": True})
    label = written_field(a)
    if label:
        fields.append({"name": "작성", "value": label, "inline": True})
    if fields:
        embed["fields"] = fields
    written = written_time(a)
    if written:
        embed["timestamp"] = written.isoformat()
    if a.get("image"):
        embed["image"] = {"url": a["image"]}
    return embed


def embed(a):
    content, allowed = mention_parts()
    payload = {"embeds": [build_embed(a)], "allowed_mentions": allowed}
    if content:
        payload["content"] = content
    payload["components"] = [
        {
            "type": 1,
            "components": [
                {"type": 2, "style": 5, "label": "링크", "url": a["url"]},
            ],
        }
    ]
    return payload


def main():
    problem = bot_ready()

    if "--test" in sys.argv:
        if problem:
            print(problem)
            return 1
        # 최근 5페이지를 훑어 지켜보는 작성자의 가장 최근 글을 실제로 받아 전송합니다.
        found = None
        for page in range(1, 6):
            try:
                arts = fetch_articles(page=page)
            except Exception as e:
                print(f"{page}페이지 조회 실패: {e}")
                arts = []
            found = next((a for a in arts if watched(a)), None)
            print(f"{page}페이지 {len(arts)}건 확인" + (f" -> 발견 {found['id']}" if found else ""))
            if found:
                break
            time.sleep(1)

        if found:
            payload = embed(found)
            payload["embeds"][0]["title"] = "[테스트] " + payload["embeds"][0]["title"]
            status, _ = send_discord(payload)
            print(f"지난 글 알림 전송 완료 (HTTP {status}):", found["id"], found["subject"][:40])
        else:
            content, allowed = mention_parts()
            status, _ = send_discord({
                "content": f"{content} 카페 알림 테스트: 봇 연결이 정상입니다.".strip(),
                "allowed_mentions": allowed,
            })
            print(f"테스트 메시지 전송 완료 (HTTP {status}) (5페이지 안에서 지난 글을 찾지 못함)")
        return 0

    st = load_state()
    try:
        return watch(st, problem)
    except Exception as e:
        print("실패:", type(e).__name__, e)
        bot_guard.failure(st, e, "카페 알림 봇", send=send_discord, save=save_state)
        return 1


def watch(st, problem):
    seen = set(st["seen"])
    first = not seen
    prev_max = max((to_int(i) for i in seen), default=0)
    # 확인 페이지를 처음 늘리는 실행인지 (1페이지 -> 3페이지)
    prev_pages = to_int(st.get("seen_pages") or 1)
    expand = (not first) and prev_pages < PAGES

    articles = fetch_pages()
    if not articles:
        print("글 목록을 받지 못했습니다 (네이버 응답이 비어 있음)")
        bot_guard.failure(st, "글 목록을 받지 못했습니다 (네이버 응답이 비어 있음)", "카페 알림 봇",
                          send=send_discord, save=save_state)
        return 1

    new = [a for a in reversed(articles) if a["id"] not in seen]

    # 페이지를 늘린 첫 실행에서는, 예전에는 1페이지 밖이라 보이지 않던 기존 글이
    # 한꺼번에 '새 글'로 잡힙니다. 이 중 아직 기록에 없는 글을 로그로 남기고,
    # 지켜보는 작성자의 글이어도 새로 올라온 글(저장된 최신 id 이후)만 알립니다.
    old = []
    if expand:
        old = [a for a in new if to_int(a["id"]) <= prev_max]
        print(f"페이지 확장 첫 실행: 1~{PAGES}페이지에서 아직 기록 안 된 기존 글 {len(old)}건")
        for a in old:
            print(f"  기존 글 {a['id']} | {a['nickname'] or a['writer_id']} | {a['subject'][:40]}"
                  + ("  <- 지켜보는 작성자 (알림 생략)" if watched(a) else ""))
    skip_ids = {a["id"] for a in old}

    filtered = [a for a in new if watched(a) and a["id"] not in skip_ids and not keyword_ok(a["subject"])]
    for a in filtered:
        print(f"키워드 조건에 맞지 않아 알림 생략: {a['id']} | {a['subject'][:40]}")
    to_notify = [a for a in new if watched(a) and a["id"] not in skip_ids and keyword_ok(a["subject"])]
    if not first and to_notify and problem:
        print(problem)
        bot_guard.failure(st, problem, "카페 알림 봇", send=send_discord, save=save_state)
        return 1

    done = []
    for a in new:
        if first or not watched(a) or a["id"] in skip_ids or not keyword_ok(a["subject"]):
            done.append(a["id"])
            continue
        try:
            status, _ = send_discord(embed(a))
            done.append(a["id"])
            print(f"알림 전송 (HTTP {status}):", a["id"], a["subject"][:30])
        except Exception as e:
            # 전송에 실패한 글은 기록하지 않아서 다음 실행 때 다시 시도합니다
            print("알림 전송 실패:", a["id"], e)

    changed = False
    if done:
        st["seen"] = (st["seen"] + done)[-SEEN_LIMIT:]
        changed = True
        if first:
            print(f"초기 기록 완료 ({len(done)}건, 알림 없음)")
    if to_int(st.get("seen_pages") or 0) != PAGES:
        st["seen_pages"] = PAGES
        changed = True

    today = date.today()
    try:
        last = date.fromisoformat(st["heartbeat"])
    except Exception:
        last = None
    if last is None or today - last >= timedelta(days=HEARTBEAT_DAYS):
        st["heartbeat"] = today.isoformat()
        changed = True

    if bot_guard.success(st):
        changed = True
    if changed:
        save_state(st)
    print(f"확인한 글 {len(articles)}건, 새 글 {len(new)}건, 알림 대상 {len(to_notify)}건")
    return 0


if __name__ == "__main__":
    sys.exit(main())
