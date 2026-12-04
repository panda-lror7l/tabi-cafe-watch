#!/usr/bin/env python3
"""알림 카드에 넣는 시각 표기 도우미.

디스코드는 <t:유닉스초:R> 을 그 자리에서 사용자 언어의 상대 시각(방금 전, 3분 전)으로
그려 주고, 메시지가 오래돼도 읽는 시점 기준으로 다시 계산합니다.
그래서 카드에는 한국 시간 절대 시각과 이 태그를 함께 넣습니다.
"""
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
STYLES = ("t", "T", "d", "D", "f", "F", "R")
LABEL_FORMAT = "%Y-%m-%d %H:%M"


def to_unix(dt):
    """datetime -> 유닉스 초 (초 단위로 버림)."""
    return int(dt.timestamp())


def tag(dt, style="R"):
    """디스코드 시각 태그. 예: <t:1796292276:R> -> 3분 전"""
    if style not in STYLES:
        style = "R"
    return f"<t:{to_unix(dt)}:{style}>"


def relative(dt, now=None):
    """태그가 그려지지 않는 곳(로그 등)에서 쓰는 한국어 상대 시각."""
    now = now or datetime.now(KST)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    if now.tzinfo is None:
        now = now.replace(tzinfo=KST)
    seconds = int((now - dt).total_seconds())
    if seconds < 0:
        return "곧"
    if seconds < 60:
        return "방금 전"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes}분 전"
    hours = minutes // 60
    if hours < 24:
        return f"{hours}시간 전"
    days = hours // 24
    if days < 30:
        return f"{days}일 전"
    months = days // 30
    if months < 12:
        return f"{months}개월 전"
    return f"{days // 365}년 전"


def field_value(dt, fmt=LABEL_FORMAT):
    """카드 필드에 넣을 문자열: 한국 시간 절대 시각 · 상대 시각 태그."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return f"{dt.astimezone(KST).strftime(fmt)} · {tag(dt)}"


def parse_text(text):
    """'2026-12-03 20:00:00' 처럼 시간대가 없는 시각은 한국 시간으로 읽습니다."""
    text = (text or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=KST)
