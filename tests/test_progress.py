"""레벨 · XP · 스트릭 · 닉네임 · 날짜별 활동(서버 저장)."""
from __future__ import annotations

import asyncio

from fastapi.testclient import TestClient

from app.main import app
from app.services import progress as rules

USER_ID = "77777777-7777-4777-8777-777777777777"


def _headers(uid: str = USER_ID) -> dict[str, str]:
    return {"X-DailyOPIc-User-ID": uid, "X-Firebase-AppCheck": "test-app-check-token"}


def test_level_curve_grows_and_matches_web() -> None:
    # 웹 src/lib/level.ts 와 같은 값이어야 한다.
    assert [rules.xp_to_next(level) for level in (1, 2, 10, 50)] == [60, 153, 1343, 11797]
    assert rules.level_from_xp(0) == (1, 0, 60)
    assert rules.level_from_xp(59) == (1, 59, 60)
    assert rules.level_from_xp(60) == (2, 0, 153)
    assert rules.level_from_xp(60 + 153 + 5) == (3, 5, rules.xp_to_next(3))
    level, _, _ = rules.level_from_xp(10_000_000)
    assert level > 100  # 상한 없음


def test_streak_rules() -> None:
    assert rules.next_streak(0, None, "20261128") == 1
    assert rules.next_streak(4, "20261127", "20261128") == 5
    assert rules.next_streak(4, "20261128", "20261128") == 4
    assert rules.next_streak(4, "20261125", "20261128") == 1
    assert rules.next_streak(3, "20261231", "20270101") == 4  # 해 넘김
    assert rules.current_streak(4, "20261127", "20261128") == 4
    assert rules.current_streak(4, "20261126", "20261128") == 0


def test_nickname_validation() -> None:
    assert rules.nickname_error("오픽왕_01") is None
    assert rules.nickname_error("a") is not None
    assert rules.nickname_error("공백 있음") is not None
    assert rules.nickname_error("데일리오픽운영") is not None


def test_profile_nickname_and_activity_flow() -> None:
    with TestClient(app) as client:
        response = client.get("/v1/me/profile", headers=_headers())
        assert response.status_code == 200
        body = response.json()
        assert body["nickname"] is None
        assert body["progress"] == {"level": 1, "xp": 0, "levelXp": 0, "levelNeed": 60}
        assert body["streak"] == 0

        bad = client.put("/v1/me/nickname", json={"nickname": "x"}, headers=_headers())
        assert bad.status_code == 422
        assert bad.json()["detail"]["code"] == "invalid_nickname"
        ok = client.put("/v1/me/nickname", json={"nickname": "오픽왕"}, headers=_headers())
        assert ok.status_code == 200 and ok.json()["nickname"] == "오픽왕"

        # 서버 내부 기록 경로(분석 · 게임 · 모의고사가 부른다)
        from app.api.routes import _date_key, _record_activity

        class _Req:  # _record_activity는 request.app.state만 쓴다
            app = client.app

        first = asyncio.run(_record_activity(_Req(), USER_ID, "step"))
        assert first.gained == 20 and first.streak == 1
        asyncio.run(_record_activity(_Req(), USER_ID, "chest"))
        third = asyncio.run(_record_activity(_Req(), USER_ID, "step"))
        # 세 번째 활동에서 하루 목표(3) 달성 → 목표 XP 10 추가
        assert third.gained == 20 + 10
        assert third.progress.xp == 20 + 15 + 20 + 10
        assert third.leveled_up is True  # 65 XP ≥ 60

        profile = client.get("/v1/me/profile", headers=_headers()).json()
        assert profile["todayCount"] == 3 and profile["todayXp"] == 65 and profile["streak"] == 1
        assert profile["progress"]["level"] == 2

        days = client.get("/v1/me/activity?days=7", headers=_headers()).json()["days"]
        assert len(days) == 1
        assert days[0]["date"] == _date_key()
        assert days[0]["counts"] == {"step": 2, "chest": 1, "goal": 1}
        assert days[0]["total"] == 3


def test_xp_daily_cap_per_kind() -> None:
    with TestClient(app) as client:
        from app.api.routes import _record_activity

        class _Req:
            app = client.app

        gains = [asyncio.run(_record_activity(_Req(), USER_ID, "goal")).gained for _ in range(2)]
        assert gains == [10, 0]  # 목표 XP는 하루 10까지
        mock = [asyncio.run(_record_activity(_Req(), USER_ID, "mock")).gained for _ in range(6)]
        assert sum(mock) == 250  # 모의고사 XP 하루 상한


def test_legacy_import_once_and_capped() -> None:
    with TestClient(app) as client:
        body = {"xp": 999_999, "streak": 400, "bestStreak": 400, "lastDay": "20261120"}
        first = client.post("/v1/me/progress/import", json=body, headers=_headers()).json()
        assert first["progress"]["xp"] == rules.LEGACY_XP_CAP
        assert first["bestStreak"] == rules.LEGACY_STREAK_CAP
        again = client.post("/v1/me/progress/import", json={"xp": 1, "streak": 1}, headers=_headers()).json()
        assert again["progress"]["xp"] == rules.LEGACY_XP_CAP  # 두 번째는 무시


def test_account_deletion_removes_progress() -> None:
    with TestClient(app) as client:
        client.put("/v1/me/nickname", json={"nickname": "지울사람"}, headers=_headers())
        from app.api.routes import _record_activity

        class _Req:
            app = client.app

        asyncio.run(_record_activity(_Req(), USER_ID, "step"))
        store = client.app.state.state_store
        assert asyncio.run(store.delete_user_data(USER_ID)) >= 2
        assert asyncio.run(store.get_progress(USER_ID))["nickname"] is None
        assert client.get("/v1/me/activity", headers=_headers()).json()["days"] == []
