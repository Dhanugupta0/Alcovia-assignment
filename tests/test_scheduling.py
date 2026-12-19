import asyncio
from datetime import timedelta

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import create_app

pytestmark = pytest.mark.anyio
AVAILABLE = "2026-12-28T17:30:00+05:30"


async def move(client, session="S005", start=AVAILABLE, caller="ST014", role="teen"):
    response = await client.post(
        "/tools/reschedule_session",
        json={
            "caller_id": caller,
            "role": role,
            "args": {"session_id": session, "new_datetime": start},
        },
    )
    return response.json()


@pytest.mark.parametrize(
    "session,student",
    [
        ("S006", "ST002"),  # old but still marked scheduled
        ("S007", "ST007"),  # starts in 90 minutes, recorded in UTC
        ("S009", "ST004"),  # cancelled
        ("S057", "ST012"),  # completed
    ],
)
async def test_ineligible_sessions(client, application, session, student):
    result = await move(client, session, caller=student)
    assert result["error"]["code"] == "invalid_request"
    assert not application.state.log_path.exists()


async def test_paused_student_cannot_move_a_booking(client, application):
    application.state.store.students["ST014"]["status"] = "paused"
    assert (await move(client))["error"]["code"] == "forbidden"


@pytest.mark.parametrize(
    "time",
    [
        "2026-12-20T10:00:00+05:30",  # past
        "2026-12-21T21:59:59+05:30",  # one second short of notice
        "2026-12-29T11:00:00Z",  # same instant as original
        "2026-12-29T23:16:00+05:30",  # extends one minute into break
        "2026-12-30T00:00:00+05:30",
        "2027-01-03T18:29:00Z",  # still Jan 3 in IST
        "2026-12-26T17:16:00+05:30",  # overlaps S067 by one minute, same student
        "2026-12-29T18:44:00+05:30",  # overlaps S040 by one minute, same mentor
    ],
)
async def test_rejected_time_never_changes_session(client, application, time):
    store = application.state.store
    before = store.sessions["S005"].copy()
    result = await move(client, start=time)
    assert result["error"]["code"] == "invalid_request"
    assert "ST007" not in str(result) and "S040" not in str(result)
    assert store.sessions["S005"] == before
    assert not store.monthly_moves
    assert not application.state.log_path.exists()


@pytest.mark.parametrize(
    "time",
    [
        "2026-12-21T22:00:00+05:30",  # exactly 12 hours
        "2026-12-29T23:15:00+05:30",  # ends precisely at break start
        "2027-01-04T00:00:00+05:30",  # immediately after break
        "2026-12-26T17:15:00+05:30",  # ends when S067 starts
        "2026-12-29T18:45:00+05:30",  # starts when S040 ends
        "2026-12-23T18:00:00+05:30",  # S009 with same mentor is cancelled
    ],
)
async def test_allowed_boundaries(client, time):
    assert (await move(client, start=time))["data"]["session"]["start"] == time


async def test_original_session_notice_boundary(client, application):
    store = application.state.store
    session = store.sessions["S005"]
    session["start"] = (store.now + timedelta(hours=12, seconds=-1)).isoformat()
    assert not (await move(client))["ok"]
    session["start"] = (store.now + timedelta(hours=12)).isoformat()
    assert (await move(client))["ok"]


async def test_reschedule_out_of_break_and_convert_utc(client):
    result = await move(client, "S068", "2027-01-03T18:30:00Z", "ST015")
    assert result["data"]["session"]["start"] == "2027-01-04T00:00:00+05:30"


async def test_monthly_quota_shared_across_sessions_roles_and_restart(client, application):
    assert (await move(client))["ok"]
    assert (await move(client, "S067", "2026-12-24T12:00Z", "P014", "parent"))["ok"]
    assert (await move(client, "S005", "2027-01-06T12:00Z", "C02", "coach"))["ok"]
    log = application.state.log_path
    before = log.read_bytes()
    restarted = create_app(log_path=log)
    async with AsyncClient(transport=ASGITransport(app=restarted), base_url="http://test") as http:
        assert (await move(http))["error"]["code"] == "invalid_request"
        assert log.read_bytes() == before
        assert (await move(http, "S001", caller="ST001"))["ok"]
        await http.post("/reset")
        assert (await move(http))["ok"]


async def test_concurrent_same_mentor_bookings_allow_only_one(client, application):
    results = await asyncio.gather(move(client), move(client, "S040", caller="ST007"))
    assert sum(r["ok"] for r in results) == 1
    assert len(application.state.log_path.read_text().splitlines()) == 1
