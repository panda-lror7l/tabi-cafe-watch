#!/usr/bin/env python3
"""알림 봇이 연속으로 실패하면 디스코드로 점검 알림을 보냅니다.

- cafe_watch.py, chzzk_watch.py, schedule_watch.py 가 함께 씁니다.
- 각 상태 파일의 guard 항목에 연속 실패 횟수, 마지막 오류, 마지막 알림 시각을 남깁니다.
- FAIL_THRESHOLD 번 연속 실패하면 한 번 알리고, 같은 문제로 계속 실패해도
  ALERT_COOLDOWN_MIN 안에서는 다시 알리지 않습니다.
- 한 번이라도 성공하면 카운터와 알림 기록을 지워서 다음 실패를 새로 셉니다.
"""
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
FAIL_THRESHOLD = 3          # 연속 실패 몇 번부터 알릴지
ALERT_COOLDOWN_MIN = 180    # 점검 알림을 다시 보내기까지 기다리는 시간
ERROR_LIMIT = 300           # 알림에 넣을 오류 문구 길이


def ensure(st):
    guard = st.get("guard")
    if not isinstance(guard, dict):
        guard = {}
        st["guard"] = guard
    guard.setdefault("fails", 0)
    guard.setdefault("first_fail_at", "")
    guard.setdefault("last_error", "")
    guard.setdefault("alerted_at", "")
    return guard


def parse_iso(text):
    try:
        dt = datetime.fromisoformat(str(text))
    except Exception:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def error_text(error):
    if isinstance(error, BaseException):
        text = f"{type(error).__name__}: {error}"
    else:
        text = str(error or "")
    text = " ".join(text.split())
    return text[:ERROR_LIMIT] or "알 수 없는 오류"


def cooling(guard, now, cooldown_min):
    at = parse_iso(guard.get("alerted_at"))
    return bool(at) and (now - at) < timedelta(minutes=cooldown_min)


def success(st, save=None):
    """성공한 실행을 기록합니다. 실패 기록을 지웠으면 True."""
    guard = ensure(st)
    changed = bool(guard["fails"] or guard["first_fail_at"] or guard["last_error"] or guard["alerted_at"])
    guard["fails"] = 0
    guard["first_fail_at"] = ""
    guard["last_error"] = ""
    guard["alerted_at"] = ""
    if changed and save:
        save(st)
    return changed


def notice(name, fails, error, first_fail_at=""):
    embed = {
        "color": 0xE74C3C,
        "title": f"🚨 {name} 점검 필요",
        "description": f"{fails}번 연속 실패했어요. 마지막 오류: {error_text(error)}",
        "footer": {"text": "tabi-cafe-watch 자동 점검 알림"},
    }
    since = parse_iso(first_fail_at)
    if since:
        embed["fields"] = [
            {"name": "연속 실패 시작", "value": since.astimezone(KST).strftime("%m-%d %H:%M") + " KST", "inline": True},
            {"name": "연속 실패", "value": f"{fails}번", "inline": True},
        ]
    return {"embeds": [embed]}


def failure(st, error, name, send=None, save=None, now=None,
            threshold=FAIL_THRESHOLD, cooldown_min=ALERT_COOLDOWN_MIN):
    """실패를 기록하고 필요하면 점검 알림을 보냅니다. (알림을 보냈는지, 연속 실패 횟수)"""
    now = now or datetime.now(timezone.utc)
    guard = ensure(st)
    guard["fails"] += 1
    guard["last_error"] = error_text(error)
    if not guard["first_fail_at"]:
        guard["first_fail_at"] = now.isoformat(timespec="seconds")

    alerted = False
    if guard["fails"] >= threshold and not cooling(guard, now, cooldown_min):
        if send is None:
            print(f"점검 알림 생략 (보낼 곳 없음): {name} {guard['fails']}번 연속 실패 ({guard['last_error']})")
        else:
            try:
                send(notice(name, guard["fails"], guard["last_error"], guard["first_fail_at"]))
                guard["alerted_at"] = now.isoformat(timespec="seconds")
                alerted = True
                print(f"점검 알림 전송: {name} {guard['fails']}번 연속 실패 ({guard['last_error']})")
            except Exception as e:
                print(f"점검 알림 전송 실패: {e}")

    if save:
        save(st)
    return alerted, guard["fails"]
