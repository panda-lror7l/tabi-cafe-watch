#!/usr/bin/env python3
"""확정 방송 시작 10분 전 -> 디스코드 알림 (GitHub Actions용)

- stellive-calendar 가 배포하는 확정 방송 일정을 읽어, 지금부터 5~15분 뒤에
  시작하는 방송을 찾아 한 번만 알립니다. (StelLight 기준, 비공식 팬 제작 데이터)
- 아래 환경변수 또는 schedule_config.json 에서 설정을 읽습니다.
  SCHEDULE_MEMBERS        : 지켜볼 멤버 (쉼표 구분, 기본 "아라하시 타비")
  SCHEDULE_WEBHOOK_URL    : 있으면 이 웹훅으로 전송 (기본 없음)
  SCHEDULE_NOTIFY_ENABLED : true 이고 봇 토큰/채널이 있으면 기존 봇으로 전송
  SCHEDULE_SOURCE_URL     : 일정 데이터 주소 (기본은 stellive-calendar 공개 주소)
  SCHEDULE_WINDOW_MIN     : 방송 시작 몇 분 전부터 알릴지 하한 (기본 5)
  SCHEDULE_WINDOW_MAX     : ... 상한 (기본 15)
- 기본은 꺼짐(schedule_config.json 의 notify_enabled=false)이라 아무것도 보내지 않습니다.
- 일정 데이터를 3번 연속 받지 못하면 상태 파일의 guard 에 기록하고 점검 알림을 보냅니다.
- 같은 방송은 한 번만 알립니다. 이 기록은 schedule_state.json(단독 실행) 또는
  chzzk_state.json 안의 schedule 항목(치지직 워크플로에서 함께 돌 때)에 남습니다.
- python3 schedule_watch.py --test : 지금 기준으로 잡히는 방송과 보낼 내용을 출력만 합니다.
"""
import json
import os
import sys
import urllib.request
from datetime import date, datetime, timedelta, timezone

import bot_guard

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.path.join(HERE, "schedule_state.json")
CONFIG_PATH = os.path.join(HERE, "schedule_config.json")
UA = "Mozilla/5.0"
KST = timezone(timedelta(hours=9))
DEFAULT_SOURCES = [
    "https://panda-lror7l.github.io/stellive-calendar/schedules.ics",
    "https://raw.githubusercontent.com/panda-lror7l/stellive-calendar/main/data/schedules.json",
]
DEFAULT_MEMBERS = ["아라하시 타비"]
SITE_URL = "https://stellight.fans"
KEEP_DAYS = 3  # 지난 알림 기록을 남겨 두는 기간


def to_int(x, default=0):
    try:
        return int(x)
    except Exception:
        return default


def split_list(text):
    return [x.strip() for x in (text or "").split(",") if x.strip()]


def load_config():
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception as e:
        print(f"schedule_config.json 을 읽지 못했습니다: {e}")
        return {}


CONFIG = load_config()


def setting(env_name, key, default=""):
    raw = os.getenv(env_name)
    if raw is not None and raw.strip():
        return raw.strip()
    value = CONFIG.get(key)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple)):
        return ",".join(str(v).strip() for v in value if str(v).strip())
    return default if value is None else str(value).strip()


MEMBERS = [m for m in split_list(setting("SCHEDULE_MEMBERS", "members", ""))] or list(DEFAULT_MEMBERS)
WEBHOOK_URL = os.getenv("SCHEDULE_WEBHOOK_URL", "").strip() or str(CONFIG.get("webhook_url") or "").strip()
NOTIFY_ENABLED = setting("SCHEDULE_NOTIFY_ENABLED", "notify_enabled", "false").lower() in ("1", "true", "yes", "on")
MENTION = setting("SCHEDULE_MENTION", "mention", "none").strip().lower()
SOURCE_URL = setting("SCHEDULE_SOURCE_URL", "source_url", "")
WINDOW_FROM = max(0, to_int(setting("SCHEDULE_WINDOW_MIN", "window_min", "5"), 5))
WINDOW_TO = max(1, to_int(setting("SCHEDULE_WINDOW_MAX", "window_max", "15"), 15))
if WINDOW_TO <= WINDOW_FROM:
    WINDOW_TO = WINDOW_FROM + 1

TOKEN = os.getenv("DISCORD_TOKEN", "").strip()
CHANNEL_ID = os.getenv("DISCORD_CHANNEL_ID", "").strip()
DISCORD_API = "https://discord.com/api/v10"
DISCORD_UA = "DiscordBot (https://github.com/panda-lror7l/tabi-cafe-watch, 1.1)"


# ---------- 상태 ----------

def load_state(path=STATE_PATH):
    try:
        with open(path, encoding="utf-8") as f:
            st = json.load(f)
    except FileNotFoundError:
        st = {}
    except Exception as e:
        print(f"상태 파일을 읽지 못했습니다 ({path}): {e}")
        st = {}
    if not isinstance(st, dict):
        st = {}
    st.setdefault("notified", {})
    st.setdefault("heartbeat", "")
    return st


def save_state(st, path=STATE_PATH):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=2)
        f.write("\n")


def prune_notified(st, now):
    """오래된 기록을 지워 파일이 계속 커지지 않게 합니다."""
    limit = (now - timedelta(days=KEEP_DAYS)).isoformat(timespec="seconds")
    old = [k for k, v in st["notified"].items() if not isinstance(v, str) or v < limit]
    for k in old:
        del st["notified"][k]


# ---------- 일정 데이터 ----------

def http_get(url, retries=2):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9"})
    last = None
    for _ in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:
            last = e
    raise last


def parse_dt(value, all_day_zone=KST):
    v = (value or "").strip()
    if not v:
        return None
    try:
        if v.endswith("Z"):
            return datetime.strptime(v, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).astimezone(KST)
        if len(v) == 8:
            return datetime.strptime(v, "%Y%m%d").replace(tzinfo=all_day_zone)
        return datetime.strptime(v, "%Y%m%dT%H%M%S").replace(tzinfo=KST)
    except ValueError:
        return None


def parse_iso(value):
    text = (value or "").strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt.replace(tzinfo=KST) if dt.tzinfo is None else dt.astimezone(KST)


def ics_unescape(text):
    return (text or "").replace("\\n", "\n").replace("\\N", "\n").replace("\\,", ",").replace("\\;", ";")


def unfold_ics(text):
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out = []
    for ln in lines:
        if ln[:1] in (" ", "\t") and out:
            out[-1] += ln[1:]
        else:
            out.append(ln)
    return out


def event_from_ics(ev):
    start = parse_dt(ev.get("DTSTART", ""))
    summary = ics_unescape(ev.get("SUMMARY", "")).strip()
    desc = ics_unescape(ev.get("DESCRIPTION", ""))
    lines = [x.strip() for x in desc.split("\n") if x.strip()]
    member = ""
    if lines and lines[0].endswith("확정 방송"):
        member = lines[0][: -len("확정 방송")].strip()
    title = summary
    if " · " in summary:
        head, tail = summary.split(" · ", 1)
        member = member or head.strip()
        title = tail.strip()
    if not start or not member:
        return None
    remark = next((x[len("비고:"):].strip() for x in lines if x.startswith("비고:")), "")
    return {
        "id": (ev.get("UID", "").split("@")[0] or "") or f"{member}|{start.isoformat()}",
        "member": " ".join(member.split()),
        "title": title or "(제목 없음)",
        "remark": remark,
        "start": start,
        "url": ev.get("URL") or SITE_URL,
    }


def parse_ics(text):
    items = []
    ev = None
    for line in unfold_ics(text):
        if line == "BEGIN:VEVENT":
            ev = {}
            continue
        if line == "END:VEVENT":
            if ev is not None:
                item = event_from_ics(ev)
                if item:
                    items.append(item)
            ev = None
            continue
        if ev is None or ":" not in line:
            continue
        key, _, value = line.partition(":")
        ev[key.split(";")[0].upper()] = value
    return items


def items_from_json(data):
    items = []
    for s in (data.get("schedules") or []):
        start = parse_iso(s.get("start"))
        member = " ".join(str(s.get("member") or "").split())
        if not start or not member:
            continue
        items.append({
            "id": f"stellight-{s.get('id')}",
            "member": member,
            "title": str(s.get("title") or "(제목 없음)"),
            "remark": str(s.get("remark") or ""),
            "start": start,
            "url": str(s.get("url") or SITE_URL),
        })
    return items


def parse_source(url, text):
    if url.lower().endswith(".ics") or text.lstrip().startswith("BEGIN:VCALENDAR"):
        return parse_ics(text)
    return items_from_json(json.loads(text))


def fetch_schedules(sources=None):
    """일정 주소를 차례로 시도해 처음 성공한 목록을 돌려줍니다."""
    for url in (sources or ([SOURCE_URL] if SOURCE_URL else DEFAULT_SOURCES)):
        try:
            items = parse_source(url, http_get(url))
        except Exception as e:
            print(f"일정 조회 실패: {url} ({type(e).__name__}: {e})")
            continue
        print(f"일정 {len(items)}건: {url}")
        return items, url
    raise RuntimeError("확정 방송 일정을 받지 못했습니다")


# ---------- 알림 ----------

def is_member(name):
    target = " ".join((name or "").split()).lower()
    return any(" ".join(m.split()).lower() == target for m in MEMBERS)


def due_items(items, now):
    found = []
    for it in items:
        if not is_member(it["member"]):
            continue
        minutes = (it["start"] - now).total_seconds() / 60
        if WINDOW_FROM <= minutes <= WINDOW_TO:
            found.append((it, max(0, round(minutes))))
    return sorted(found, key=lambda x: x[0]["start"])


def upcoming(items, now, hours=6):
    out = []
    for it in items:
        if not is_member(it["member"]):
            continue
        minutes = (it["start"] - now).total_seconds() / 60
        if 0 <= minutes <= hours * 60:
            out.append((it, round(minutes)))
    return sorted(out, key=lambda x: x[0]["start"])


def mention_parts(mention_type=None):
    kind = (mention_type or MENTION).strip().lower()
    if kind in ("none", "off", "없음"):
        return "", {"parse": []}
    if kind == "here":
        return "@here", {"parse": ["everyone"]}
    if kind.startswith("role:"):
        role_id = kind.split(":", 1)[1].strip().lstrip("<@&").rstrip(">")
        if role_id.isdigit():
            return f"<@&{role_id}>", {"parse": [], "roles": [role_id]}
    return "@everyone", {"parse": ["everyone"]}


def build_payload(item, minutes):
    start = item["start"].astimezone(KST)
    embed = {
        "author": {"name": "확정 방송 알림"},
        "title": f"{item['member']} 방송 {minutes}분 전",
        "description": item["title"] if len(item["title"]) <= 300 else item["title"][:299] + "…",
        "url": item["url"],
        "color": 0x5EC6D8,
        "fields": [
            {"name": "시작", "value": start.strftime("%m-%d %H:%M") + " KST", "inline": True},
            {"name": "남은 시간", "value": f"{minutes}분 후", "inline": True},
        ],
        "footer": {"text": "StelLight 확정 방송 · 비공식 팬 제작 데이터"},
    }
    if item.get("remark"):
        embed["fields"].append({"name": "비고", "value": item["remark"][:200], "inline": False})
    content, allowed = mention_parts()
    payload = {"embeds": [embed], "allowed_mentions": allowed}
    if content:
        payload["content"] = content
    payload["components"] = [
        {"type": 1, "components": [{"type": 2, "style": 5, "label": "일정 보기 ↗", "url": item["url"]}]}
    ]
    return payload


def delivery_ready():
    """보낼 수 있는 설정인지 확인합니다. (가능 여부, 설명)"""
    if WEBHOOK_URL:
        return True, "웹훅"
    if NOTIFY_ENABLED and TOKEN and CHANNEL_ID:
        return True, "디스코드 봇"
    if NOTIFY_ENABLED:
        return False, "SCHEDULE_NOTIFY_ENABLED 는 켜져 있지만 DISCORD_TOKEN/DISCORD_CHANNEL_ID 가 없습니다"
    return False, "확정 방송 알림이 꺼져 있습니다 (schedule_config.json notify_enabled 또는 SCHEDULE_WEBHOOK_URL)"


def post_json(url, payload, headers=None):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.status


def send_payload(payload):
    if WEBHOOK_URL:
        sep = "&" if "?" in WEBHOOK_URL else "?"
        return post_json(f"{WEBHOOK_URL}{sep}wait=true", payload, {"User-Agent": DISCORD_UA})
    return post_json(
        f"{DISCORD_API}/channels/{CHANNEL_ID}/messages",
        payload,
        {"Authorization": f"Bot {TOKEN}", "User-Agent": DISCORD_UA},
    )


def send_alert(payload):
    """점검 알림은 지금 설정된 수단으로만 보냅니다. (보낼 곳이 없으면 그대로 알립니다)"""
    ready, how = delivery_ready()
    if not ready:
        raise RuntimeError(how)
    return send_payload(payload)


def key_of(item):
    return f"{item['id']}@{item['start'].astimezone(KST).strftime('%Y%m%d%H%M')}"


def run(state=None, now=None, do_send=True):
    """state 를 그 자리에서 갱신하고 결과를 돌려줍니다.

    반환: {"checked": 확인한 전체 일정, "due": 알림 대상, "sent": 보낸 건수, "changed": 상태 변경}
    """
    now = (now or datetime.now(KST)).astimezone(KST)
    st = state if state is not None else load_state()
    if not isinstance(st.get("notified"), dict):
        st["notified"] = {}
    st.setdefault("heartbeat", "")
    before = json.dumps(st, sort_keys=True, ensure_ascii=False)
    prune_notified(st, now)

    try:
        items, _ = fetch_schedules()
    except Exception as e:
        bot_guard.failure(st, e, "확정 방송 알림", send=send_alert, now=now)
        raise
    bot_guard.success(st)
    due = due_items(items, now)
    print(f"지켜보는 멤버: {', '.join(MEMBERS)} · 알림 구간: 시작 {WINDOW_FROM}~{WINDOW_TO}분 전")
    print(f"확인한 일정 {len(items)}건, 지금 알림 대상 {len(due)}건")

    sent = 0
    for item, minutes in due:
        key = key_of(item)
        if key in st["notified"]:
            print(f"이미 알린 방송: {item['member']} {item['start']:%m-%d %H:%M} {item['title'][:30]}")
            continue
        payload = build_payload(item, minutes)
        if not do_send:
            print(f"[출력만] {item['member']} {item['start']:%m-%d %H:%M} ({minutes}분 후) {item['title']}")
            continue
        ready, how = delivery_ready()
        if not ready:
            print(f"알림을 보내지 않습니다: {how}")
            break
        try:
            code = send_payload(payload)
        except Exception as e:
            # 전송에 실패한 방송은 기록하지 않아서 다음 실행 때 다시 시도합니다
            print(f"알림 전송 실패: {item['member']} {item['start']:%m-%d %H:%M} ({e})")
            break
        st["notified"][key] = now.isoformat(timespec="seconds")
        sent += 1
        print(f"알림 전송 (HTTP {code}, {how}): {item['member']} {item['start']:%m-%d %H:%M} ({minutes}분 후)")

    today = date.today()
    try:
        last = date.fromisoformat(st["heartbeat"])
    except Exception:
        last = None
    if last is None or today - last >= timedelta(days=7):
        st["heartbeat"] = today.isoformat()

    changed = json.dumps(st, sort_keys=True, ensure_ascii=False) != before
    return {"checked": len(items), "due": len(due), "sent": sent, "changed": changed}


def main():
    if "--test" in sys.argv:
        now = datetime.now(KST)
        try:
            items, url = fetch_schedules()
        except Exception as e:
            print("실패:", type(e).__name__, e)
            return 1
        ready, how = delivery_ready()
        print(f"지금 시각: {now:%Y-%m-%d %H:%M} KST · 데이터: {url}")
        print(f"지켜보는 멤버: {', '.join(MEMBERS)} · 알림 구간: 시작 {WINDOW_FROM}~{WINDOW_TO}분 전")
        print(f"전송 수단: {how}")
        due = due_items(items, now)
        if due:
            for item, minutes in due:
                payload = build_payload(item, minutes)
                print(f"[알림 대상] {item['member']} · {item['title'][:40]} · {minutes}분 후")
                print(json.dumps(payload["embeds"][0], ensure_ascii=False, indent=2))
        else:
            print("지금 알림 구간에 들어온 방송은 없습니다.")
        print("\n앞으로 6시간 안에 시작하는 방송:")
        for item, minutes in upcoming(items, now):
            print(f"  {item['start']:%m-%d %H:%M} ({minutes}분 후) {item['member']} · {item['title'][:40]}")
        print("\n(--test 는 아무것도 보내지 않습니다)")
        return 0

    st = load_state()
    try:
        result = run(st)
    except Exception as e:
        print("실패:", type(e).__name__, e)
        save_state(st)
        return 1
    if result["changed"]:
        save_state(st)
    print(f"결과: 확인 {result['checked']}건, 알림 대상 {result['due']}건, 전송 {result['sent']}건")
    return 0


if __name__ == "__main__":
    sys.exit(main())
