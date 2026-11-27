"""학습 경로(10단계 묶음): 잠금 · 진행 · 무료 하루 1묶음 · 상자."""
from __future__ import annotations

import asyncio
import uuid

import pytest
from fastapi.testclient import TestClient

from app.api import routes
from app.main import app
from app.services.plans import Plan

USER_ID = "66666666-6666-4666-8666-666666666666"
PREFS = {"initialLevel": 3, "background": {"interests": ["news"]}}
TRANSCRIPT = "I usually read the news on my phone in the morning because it is quick and easy."


def _headers(key: str | None = None) -> dict[str, str]:
    headers = {"X-DailyOPIc-User-ID": USER_ID, "X-Firebase-AppCheck": "test-app-check-token"}
    if key:
        headers["Idempotency-Key"] = key
    return headers


def _evaluate(client: TestClient, set_id: str, number: int):
    return client.post(
        "/v2/evaluations/practice",
        headers=_headers(str(uuid.uuid4())),
        data={"setId": set_id, "questionNumber": str(number), "transcript": TRANSCRIPT},
    )


def _use_plan(monkeypatch: pytest.MonkeyPatch, plan: Plan) -> None:
    async def fake_plan(request, uid):  # noqa: ANN001
        return plan

    monkeypatch.setattr(routes, "_current_plan", fake_plan)


def test_path_creates_random_chapter_and_locks_future_steps(monkeypatch: pytest.MonkeyPatch) -> None:
    _use_plan(monkeypatch, Plan.PRO)  # 단계마다 토큰 1개 — 10단계를 다 하려면 유료 한도가 필요
    with TestClient(app) as client:
        first = client.post("/v1/path", json=PREFS, headers=_headers())
        assert first.status_code == 200, first.text
        body = first.json()
        assert body["chapter"] == 1 and body["done"] == 0 and body["steps"] == 10
        assert [q["number"] for q in body["set"]["questions"]] == list(range(1, 11))
        assert body["chestSlots"] == [4, 8, 10]
        set_id = body["set"]["setId"]

        # 다시 불러도 같은 묶음(AI를 다시 부르지 않는다)
        assert client.post("/v1/path", json=PREFS, headers=_headers()).json()["set"]["setId"] == set_id

        locked = _evaluate(client, set_id, 2)
        assert locked.status_code == 409 and locked.json()["detail"]["code"] == "step_locked"

        for number in range(1, 11):
            assert _evaluate(client, set_id, number).status_code == 200
        state = client.post("/v1/path", json=PREFS, headers=_headers()).json()
        assert state["done"] == 10

        # 끝낸 단계를 다시 분석해도 진행도 · XP가 두 번 오르지 않는다
        xp_before = client.get("/v1/me/profile", headers=_headers()).json()["progress"]["xp"]
        assert _evaluate(client, set_id, 3).status_code == 200
        assert client.get("/v1/me/profile", headers=_headers()).json()["progress"]["xp"] == xp_before
        assert xp_before >= 10 * 20  # 단계 XP 20 × 10(+ 목표)

        nxt = client.post("/v1/path/next-chapter", json=PREFS, headers=_headers())
        assert nxt.status_code == 200, nxt.text
        assert nxt.json()["chapter"] == 2 and nxt.json()["done"] == 0
        assert nxt.json()["set"]["setId"] != set_id


def test_free_plan_one_chapter_per_day(monkeypatch: pytest.MonkeyPatch) -> None:
    _use_plan(monkeypatch, Plan.FREE)
    with TestClient(app) as client:
        body = client.post("/v1/path", json=PREFS, headers=_headers()).json()
        assert body["nextLocked"] is True  # 오늘 이미 1묶음
        early = client.post("/v1/path/next-chapter", json=PREFS, headers=_headers())
        assert early.status_code == 409 and early.json()["detail"]["code"] == "chapter_not_finished"

        store = client.app.state.state_store
        path = asyncio.run(store.get_path(USER_ID))
        asyncio.run(store.set_path(USER_ID, {**path, "done": 10}))
        limited = client.post("/v1/path/next-chapter", json=PREFS, headers=_headers())
        assert limited.status_code == 402 and limited.json()["detail"]["code"] == "path_daily_limit"


def test_chests_need_progress_open_once_and_cap_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    _use_plan(monkeypatch, Plan.PRO)
    with TestClient(app) as client:
        client.post("/v1/path", json=PREFS, headers=_headers())
        store = client.app.state.state_store
        locked = client.post("/v1/path/chests/4", headers=_headers())
        assert locked.status_code == 409

        path = asyncio.run(store.get_path(USER_ID))
        asyncio.run(store.set_path(USER_ID, {**path, "done": 10}))
        opened = [client.post(f"/v1/path/chests/{slot}", headers=_headers()).json() for slot in (4, 8, 10)]
        assert all(item["opened"] and item["tokenGranted"] for item in opened)
        assert opened[0]["xp"]["gained"] == 15
        assert client.post("/v1/path/chests/4", headers=_headers()).status_code == 409  # 다시 못 연다
        assert client.post("/v1/path/chests/5", headers=_headers()).status_code == 404

        # 다음 묶음 상자: 오늘 상자 토큰 3개를 다 받았으니 XP만
        client.post("/v1/path/next-chapter", json=PREFS, headers=_headers())
        path = asyncio.run(store.get_path(USER_ID))
        asyncio.run(store.set_path(USER_ID, {**path, "done": 4}))
        fourth = client.post("/v1/path/chests/4", headers=_headers()).json()
        assert fourth["opened"] is True and fourth["tokenGranted"] is False
