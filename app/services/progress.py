"""레벨 · XP · 스트릭 규칙(듀오링고형). 서버가 XP를 정하고 저장한다.

웹 `src/lib/level.ts`가 같은 곡선을 쓴다 — 바꾸면 둘 다 바꾸고 tests/test_progress.py를 맞춘다.
"""
from __future__ import annotations

from datetime import date, timedelta
import re

# 활동 종류별 (한 번에 주는 XP, 하루 상한 XP). 상한을 넘은 활동도 횟수는 기록된다.
# game은 정답 수만큼(한 판 최대 15) 따로 계산해 넘긴다.
XP_RULES: dict[str, tuple[int, int]] = {
    "step": (20, 2000),  # 학습 단계 완료(AI 분석 성공)
    "chest": (15, 150),
    "game": (15, 75),  # 하루 5판 × 최대 15
    "mock": (50, 250),
    "goal": (10, 10),
}
ACTIVITY_KINDS = tuple(XP_RULES)
DAILY_GOAL = 3  # 하루 활동 3번이면 목표 달성

# 이전(브라우저에만 저장하던) XP · 스트릭을 서버로 한 번 옮길 때의 상한.
LEGACY_XP_CAP = 5000
LEGACY_STREAK_CAP = 60


def xp_to_next(level: int) -> int:
    """level → level+1 에 필요한 XP. 레벨이 오를수록 통이 커진다(1→2: 60, 10→11: 약 1,340)."""
    return round(60 * level**1.35)


def level_from_xp(total_xp: int) -> tuple[int, int, int]:
    """누적 XP → (레벨, 이번 레벨에서 쌓은 XP, 다음 레벨까지 필요한 XP). 상한 없음."""
    level, rest = 1, max(0, int(total_xp))
    while rest >= (need := xp_to_next(level)):
        rest -= need
        level += 1
    return level, rest, need


def _day(key: str) -> date:
    return date(int(key[:4]), int(key[4:6]), int(key[6:8]))


def previous_day(key: str) -> str:
    return (_day(key) - timedelta(days=1)).strftime("%Y%m%d")


def next_streak(streak: int, last_day: str | None, today: str) -> int:
    """오늘 활동했을 때의 스트릭. 어제도 했으면 +1, 오늘 이미 했으면 그대로, 아니면 1."""
    if last_day == today:
        return max(1, streak)
    if last_day == previous_day(today):
        return streak + 1
    return 1


def current_streak(streak: int, last_day: str | None, today: str) -> int:
    """보여 줄 스트릭: 어제나 오늘 활동했으면 이어지고, 그보다 오래됐으면 0."""
    return streak if last_day in (today, previous_day(today)) else 0


NICKNAME_RE = re.compile(r"^[0-9A-Za-z가-힣_]{2,12}$")
_BANNED = ("admin", "운영자", "관리자", "dailyopic", "데일리오픽", "시발", "씨발", "병신", "fuck", "shit")


def nickname_error(nickname: str) -> str | None:
    """닉네임 검사. 문제가 있으면 사용자에게 보여 줄 문구를 돌려준다."""
    if not NICKNAME_RE.match(nickname):
        return "닉네임은 2~12자의 한글 · 영문 · 숫자 · 밑줄(_)만 쓸 수 있어요."
    lowered = nickname.lower()
    if any(word in lowered for word in _BANNED):
        return "쓸 수 없는 단어가 들어 있어요."
    return None
