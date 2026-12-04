#!/usr/bin/env python3
"""치지직 생방송 시작 -> 디스코드 봇(tabi bot) 알림 (GitHub Actions용)

- 설정은 환경변수로 받습니다 (chzzk.yml 에서 지정)
  DISCORD_TOKEN      : 디스코드 봇 토큰 (Secrets)
  DISCORD_CHANNEL_ID : 알림을 보낼 채널 ID (Secrets)
  CHZZK_CHANNEL_ID   : 지켜볼 치지직 채널 ID
- 방송이 켜진 순간(OPEN)에만 한 번 알립니다. 같은 방송이 계속 켜져 있으면 다시 보내지 않습니다.
- 방송 시작 시각은 한국 시간과 함께 디스코드 상대 시각(5분 전)으로 보입니다.
- 방송 중에 방제(liveTitle)가 바뀌면 바뀐 제목으로 한 번 더 알립니다.
  chzzk_config.json 의 notify_title_change=true 일 때만 동작하고(기본 꺼짐),
  같은 제목은 무시하며 title_change_cooldown_minutes(기본 10분) 안의 변경은 묶어서 보냅니다.
  마지막으로 알린 제목은 chzzk_state.json 의 last_title 에 남깁니다.
- 확정 방송 시작 10분 전 알림(schedule_watch.py)도 이 실행에서 함께 확인합니다.
- 연속 3번 실패하면 chzzk_state.json 의 guard 에 기록하고 디스코드로 점검 알림을 보냅니다.
- python3 chzzk_watch.py --test : 지금(또는 가장 최근) 방송 정보로 [테스트] 알림을 보냅니다.
- python3 chzzk_watch.py --test-title : 방제 변경 알림 모양을 [테스트]로 보냅니다.
  (--test, --test-title 은 chzzk_state.json 을 건드리지 않습니다)
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone

import bot_guard
import discord_time
import schedule_watch

CID = os.getenv("CHZZK_CHANNEL_ID", "a6c4ddb09cdb160478996007bff35296").strip()
TOKEN = os.getenv("DISCORD_TOKEN", "").strip()
CHANNEL_ID = os.getenv("DISCORD_CHANNEL_ID", "").strip()

API = "https://api.chzzk.naver.com"
DISCORD_API = "https://discord.com/api/v10"
DISCORD_UA = "DiscordBot (https://github.com/panda-lror7l/tabi-cafe-watch, 1.0)"
HERE = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.path.join(HERE, "chzzk_state.json")
CONFIG_PATH = os.path.join(HERE, "chzzk_config.json")
UA = "Mozilla/5.0"
LIVE_URL = f"https://chzzk.naver.com/live/{CID}"
HEARTBEAT_DAYS = 7  # 저장소 활동이 끊겨 스케줄이 꺼지지 않게 주 1회 기록


# ---------- 설정 ----------

def load_config():
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as e:
        print(f"chzzk_config.json 을 읽지 못했습니다: {e}")
        return {}


CONFIG = load_config()


def flag_setting(env_name, key, default=False):
    raw = os.getenv(env_name)
    if raw is not None and raw.strip():
        return raw.strip().lower() in ("1", "true", "yes", "on")
    value = CONFIG.get(key, default)
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def number_setting(env_name, key, default):
    raw = os.getenv(env_name)
    text = raw.strip() if raw is not None and raw.strip() else str(CONFIG.get(key, default)).strip()
    try:
        return max(0, int(float(text)))
    except Exception:
        return default


TITLE_NOTIFY_ENABLED = flag_setting("CHZZK_NOTIFY_TITLE_CHANGE", "notify_title_change", False)
TITLE_COOLDOWN_MIN = number_setting("CHZZK_TITLE_COOLDOWN_MIN", "title_change_cooldown_minutes", 10)


# ---------- 상태 ----------

def load_state():
    st = {}
    if os.path.exists(STATE_PATH):
        try:
            with open(STATE_PATH, encoding="utf-8") as f:
                st = json.load(f)
        except Exception:
            st = {}
    st.setdefault("was_live", False)
    st.setdefault("last_open_date", "")
    st.setdefault("last_title", "")
    st.setdefault("last_title_notified_at", "")
    st.setdefault("heartbeat", "")
    return st


def save_state(st):
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=2)
        f.write("\n")


def parse_iso(text):
    """상태에 저장한 시각을 읽습니다. 시간대가 없으면 UTC로 봅니다."""
    try:
        dt = datetime.fromisoformat(str(text))
    except Exception:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def title_change_reason(st, title, now, enabled=None, cooldown_min=None):
    """방제가 바뀌었을 때 알릴지 판단합니다. (알릴지, 이유) 를 돌려줍니다."""
    enabled = TITLE_NOTIFY_ENABLED if enabled is None else enabled
    cooldown_min = TITLE_COOLDOWN_MIN if cooldown_min is None else cooldown_min
    title = (title or "").strip()
    if not title:
        return False, "제목을 알 수 없음"
    if not enabled:
        return False, "방제 변경 알림 꺼짐"
    previous = (st.get("last_title") or "").strip()
    if not previous:
        return False, "비교할 이전 제목 없음"
    if title == previous:
        return False, "같은 제목"
    notified_at = parse_iso(st.get("last_title_notified_at"))
    if notified_at and (now - notified_at) < timedelta(minutes=cooldown_min):
        return False, f"쿨다운 {cooldown_min}분 안"
    return True, f"제목 변경 {previous!r} -> {title!r}"


# ---------- HTTP ----------

def http(url, headers=None, retries=2, want_bytes=False):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json", **(headers or {})})
    last = None
    for _ in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                body = r.read()
                return body if want_bytes else body.decode("utf-8", "replace")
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


def get_json(path):
    data = json.loads(http(f"{API}{path}", headers={"Accept-Language": "ko-KR,ko;q=0.9"}))
    if data.get("code") != 200:
        raise RuntimeError(f"치지직 응답 이상: code={data.get('code')} message={data.get('message')}")
    return data.get("content") or {}


def fetch_live_status():
    return get_json(f"/polling/v2/channels/{CID}/live-status")


def fetch_channel():
    return get_json(f"/service/v1/channels/{CID}")


def fetch_live_detail():
    return get_json(f"/service/v2/channels/{CID}/live-detail")


# ---------- 이미지 ----------

def template_url(tpl):
    """{type} 자리를 720(없으면 480)으로 바꿔 실제 이미지 URL을 만듭니다."""
    if not tpl:
        return None
    if "{type}" in tpl:
        return tpl.replace("{type}", "720")
    return tpl


def image_ok(url):
    """Discord가 그릴 수 있는 이미지인지 가볍게 확인합니다."""
    if not url or not url.startswith("http"):
        return False
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Range": "bytes=0-1023"})
        with urllib.request.urlopen(req, timeout=15) as r:
            ctype = (r.headers.get("Content-Type") or "").lower()
            r.read(1024)
            return r.status == 200 and ctype.startswith("image/")
    except Exception:
        return False


def live_thumb_url(detail):
    """라이브 썸네일 후보를 차례로 살펴보고 실제로 열리는 것 하나를 돌려줍니다."""
    if not detail:
        return None
    candidates = [template_url(detail.get("liveImageUrl")), template_url(detail.get("defaultThumbnailImageUrl"))]
    try:
        thumb = (json.loads(detail.get("livePlaybackJson") or "{}").get("thumbnail") or {})
        candidates.append(template_url(thumb.get("snapshotThumbnailTemplate")))
    except Exception:
        pass
    seen = set()
    for url in candidates:
        if url and url not in seen:
            seen.add(url)
            if image_ok(url):
                return url
    return None


# ---------- 디스코드 ----------

def bot_ready():
    if not TOKEN:
        return "DISCORD_TOKEN 이 비어 있습니다 (Secrets 확인)"
    if not CHANNEL_ID:
        return "DISCORD_CHANNEL_ID 가 비어 있습니다 (Secrets 확인)"
    return None


def send_discord(payload):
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


def open_date_field(live):
    """카드에 넣을 방송 시작 시각과 그 기준 datetime. 읽을 수 없으면 원래 문자열만."""
    raw = (live.get("openDate") or "").strip()
    dt = discord_time.parse_text(raw)
    if not dt:
        return raw or "-", None
    return discord_time.field_value(dt), dt


def add_start_field(embed, live):
    """'방송 시작' 칸에 절대 시각과 상대 시각을 넣고, 카드 하단 시각도 맞춥니다."""
    value, dt = open_date_field(live)
    embed["fields"].append({"name": "방송 시작", "value": value, "inline": True})
    if dt:
        embed["timestamp"] = dt.astimezone(timezone.utc).isoformat()
    return embed


def build_payload(live, channel, thumb, test=False):
    channel_name = (channel or {}).get("channelName") or "치지직"
    channel_image = (channel or {}).get("channelImageUrl") or None
    title = live.get("liveTitle") or "생방송"
    category = live.get("liveCategoryValue") or live.get("liveCategory") or "미설정"

    embed = {
        "color": 0x5EC6D8,
        "title": f"🔴 {title}",
        "url": LIVE_URL,
        "fields": [
            {"name": "카테고리", "value": category, "inline": True},
        ],
        "footer": {"text": "CHZZK 생방송 알림"},
    }
    add_start_field(embed, live)
    if test:
        embed["title"] = f"[테스트] {embed['title']}"
    if channel_image:
        embed["author"] = {"name": f"{channel_name} · 치지직 생방송", "icon_url": channel_image}
        embed["thumbnail"] = {"url": channel_image}
    else:
        embed["author"] = {"name": f"{channel_name} · 치지직 생방송"}
    if thumb:
        embed["image"] = {"url": thumb}

    return {
        "content": "@everyone",
        "allowed_mentions": {"parse": ["everyone"]},
        "embeds": [embed],
        "components": [
            {
                "type": 1,
                "components": [
                    {"type": 2, "style": 5, "label": "방송 보기", "url": LIVE_URL},
                ],
            }
        ],
    }


def clip(text, limit):
    text = text or ""
    return text if len(text) <= limit else text[: limit - 1] + "…"


def build_title_payload(live, channel, thumb, previous="", test=False):
    """방송 중 방제가 바뀌었을 때 보낼 알림. 시작 알림과 구분되게 색과 문구를 달리합니다."""
    channel_name = (channel or {}).get("channelName") or "치지직"
    channel_image = (channel or {}).get("channelImageUrl") or None
    title = clip(live.get("liveTitle") or "생방송", 250)
    category = live.get("liveCategoryValue") or live.get("liveCategory") or "미설정"

    embed = {
        "color": 0xF0A030,
        "title": f"📝 {title}",
        "url": LIVE_URL,
        "fields": [
            {"name": "카테고리", "value": category, "inline": True},
        ],
        "footer": {"text": "CHZZK 방제 변경 알림"},
    }
    add_start_field(embed, live)
    previous = clip((previous or "").strip(), 300)
    if previous and previous != title:
        embed["description"] = f"이전 제목: {previous}"
    if test:
        embed["title"] = f"[테스트] {embed['title']}"
    if channel_image:
        embed["author"] = {"name": f"{channel_name} · 방제 변경", "icon_url": channel_image}
        embed["thumbnail"] = {"url": channel_image}
    else:
        embed["author"] = {"name": f"{channel_name} · 방제 변경"}
    if thumb:
        embed["image"] = {"url": thumb}

    return {
        "embeds": [embed],
        "components": [
            {
                "type": 1,
                "components": [
                    {"type": 2, "style": 5, "label": "방송 보기", "url": LIVE_URL},
                ],
            }
        ],
    }


def describe(live, channel, thumb):
    return (
        f"상태={live.get('status')} 제목={live.get('liveTitle')!r} "
        f"시작={live.get('openDate')} 카테고리={live.get('liveCategoryValue') or live.get('liveCategory')} "
        f"채널={(channel or {}).get('channelName')} 썸네일={'있음' if thumb else '없음'}"
    )


# ---------- 실행 ----------

def run_test(problem):
    if problem:
        print(problem)
        return 1

    status = fetch_live_status()
    channel = fetch_channel()
    detail = {}
    try:
        detail = fetch_live_detail()
    except Exception as e:
        print("live-detail 조회 실패:", e)

    # 지금 방송 중이면 그 정보를, 아니면 가장 최근 방송 정보를 씁니다.
    live = {
        "liveTitle": status.get("liveTitle") or detail.get("liveTitle"),
        "openDate": status.get("openDate") or detail.get("openDate"),
        "liveCategory": status.get("liveCategory") or detail.get("liveCategory"),
        "liveCategoryValue": status.get("liveCategoryValue") or detail.get("liveCategoryValue"),
        "status": status.get("status"),
    }
    thumb = live_thumb_url(detail)

    if not live["liveTitle"]:
        status_code, _ = send_discord({
            "content": "@everyone 치지직 알림 테스트: 봇 연결이 정상입니다. (방송 기록이 아직 없음)",
            "allowed_mentions": {"parse": ["everyone"]},
        })
        print(f"테스트 메시지 전송 완료 (HTTP {status_code}) (방송 정보 없음)")
        return 0

    payload = build_payload(live, channel, thumb, test=True)
    status_code, _ = send_discord(payload)
    print(f"테스트 알림 전송 완료 (HTTP {status_code})")
    print(describe(live, channel, thumb))
    return 0


def run_watch(now=None):
    now = now or datetime.now(timezone.utc)
    st = load_state()
    changed = False
    try:
        if not isinstance(st.get("schedule"), dict):
            st["schedule"] = {}
        result = schedule_watch.run(st["schedule"])
        if result["changed"]:
            save_state(st)
            changed = True
    except Exception as e:
        print("확정 방송 알림 실패:", type(e).__name__, e)
        save_state(st)  # schedule_watch 가 남긴 연속 실패 기록

    status = fetch_live_status()
    is_live = status.get("status") == "OPEN"
    open_date = status.get("openDate") or ""
    print(f"치지직 상태: {status.get('status')} (was_live={st['was_live']}, last_open_date={st['last_open_date']!r})")

    if is_live:
        title = (status.get("liveTitle") or "").strip()
        should_notify = (not st["was_live"]) or (open_date != st["last_open_date"])
        if should_notify:
            problem = bot_ready()
            if problem:
                print(problem)
                bot_guard.failure(st, problem, "치지직 알림 봇", send=send_discord, save=save_state)
                return 1
            channel = {}
            detail = {}
            try:
                channel = fetch_channel()
            except Exception as e:
                print("채널 정보 조회 실패:", e)
            try:
                detail = fetch_live_detail()
            except Exception as e:
                print("live-detail 조회 실패:", e)
            live = {
                "liveTitle": title or detail.get("liveTitle"),
                "openDate": open_date,
                "liveCategory": status.get("liveCategory") or detail.get("liveCategory"),
                "liveCategoryValue": status.get("liveCategoryValue") or detail.get("liveCategoryValue"),
                "status": "OPEN",
            }
            thumb = live_thumb_url(detail)
            code, _ = send_discord(build_payload(live, channel, thumb))
            print(f"생방송 알림 전송 (HTTP {code}):", describe(live, channel, thumb))
            st["was_live"] = True
            st["last_open_date"] = open_date
            st["last_title"] = (live["liveTitle"] or "").strip()
            st["last_title_notified_at"] = ""  # 방제 변경 쿨다운은 변경 알림부터 셀니다
            changed = True
        else:
            ok, reason = title_change_reason(st, title, now)
            if ok:
                channel = {}
                detail = {}
                try:
                    channel = fetch_channel()
                except Exception as e:
                    print("채널 정보 조회 실패:", e)
                try:
                    detail = fetch_live_detail()
                except Exception as e:
                    print("live-detail 조회 실패:", e)
                live = {
                    "liveTitle": title,
                    "openDate": open_date,
                    "liveCategory": status.get("liveCategory") or detail.get("liveCategory"),
                    "liveCategoryValue": status.get("liveCategoryValue") or detail.get("liveCategoryValue"),
                    "status": "OPEN",
                }
                thumb = live_thumb_url(detail)
                previous = (st.get("last_title") or "").strip()
                code, _ = send_discord(build_title_payload(live, channel, thumb, previous))
                print(f"방제 변경 알림 전송 (HTTP {code}): {reason}")
                st["last_title"] = title
                st["last_title_notified_at"] = now.isoformat()
                changed = True
            else:
                if title and not (st.get("last_title") or "").strip():
                    # 예전 상태 파일에는 last_title 이 없으니 지금 제목을 기준점으로 남깁니다.
                    st["last_title"] = title
                    changed = True
                print(f"이미 알린 방송이라 알림을 보내지 않습니다 ({reason})")
    else:
        if st["was_live"]:
            st["was_live"] = False
            changed = True
            print("방송이 끝나 was_live 를 false 로 되돌립니다")
        else:
            print("방송 중이 아닙니다")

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
        print("chzzk_state.json 저장:", st)
    return 0


def run_test_title(problem):
    if problem:
        print(problem)
        return 1

    status = fetch_live_status()
    channel = fetch_channel()
    detail = {}
    try:
        detail = fetch_live_detail()
    except Exception as e:
        print("live-detail 조회 실패:", e)

    live = {
        "liveTitle": status.get("liveTitle") or detail.get("liveTitle") or "테스트 방송 제목",
        "openDate": status.get("openDate") or detail.get("openDate"),
        "liveCategory": status.get("liveCategory") or detail.get("liveCategory"),
        "liveCategoryValue": status.get("liveCategoryValue") or detail.get("liveCategoryValue"),
        "status": status.get("status"),
    }
    thumb = live_thumb_url(detail)
    payload = build_title_payload(live, channel, thumb, previous="이전 제목 예시", test=True)
    status_code, _ = send_discord(payload)
    print(f"방제 변경 테스트 알림 전송 완료 (HTTP {status_code})")
    print(describe(live, channel, thumb))
    return 0


def main():
    try:
        if "--test-title" in sys.argv:
            return run_test_title(bot_ready())
        if "--test" in sys.argv:
            return run_test(bot_ready())
        return run_watch()
    except Exception as e:
        print("실패:", type(e).__name__, e)
        try:
            bot_guard.failure(load_state(), e, "치지직 알림 봇", send=send_discord, save=save_state)
        except Exception as e2:
            print("실패 기록 중 오류:", e2)
        return 1


if __name__ == "__main__":
    sys.exit(main())
