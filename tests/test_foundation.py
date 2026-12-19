import json
import shutil
from datetime import timedelta

import pytest

from app.schemas import FAQView, ProgressView, RoadmapView, SessionView, StudentView
from app.store import ROOT, Store

pytestmark = pytest.mark.anyio


async def test_sample_students(client):
    samples = json.loads((ROOT / "data/sample_calls.json").read_text())
    case = next(c for c in samples if c["tool"] == "list_students")
    assert (await client.post("/tools/list_students", json=case["request"])).json() == case[
        "response"
    ]


@pytest.mark.parametrize(
    "overrides",
    [
        {"args": []},
        {"args": {"role": "coach"}},
        {"args": {"name": 5}},
        {"role": "admin"},
        {"student_id": "ST002"},
        {"caller_id": None},
    ],
)
async def test_bad_request(client, overrides):
    request = {"caller_id": "P001", "role": "parent", "args": {}} | overrides
    response = (await client.post("/tools/list_students", json=request)).json()
    assert response["ok"] is False
    assert response["error"]["code"] == "invalid_request"


def test_clock_and_source_normalization():
    store = Store()
    assert store.now.isoformat() == "2026-12-21T10:00:00+05:30"
    assert store.parse_time(store.sessions["S007"]["start"]) - store.now == timedelta(minutes=90)
    with pytest.raises(ValueError):
        store.parse_time("2026-12-21T10:00")
    assert len(store.progress["ST003"]) == 4
    assert len(store.sessions) == 68
    assert store.sessions["S057"]["student_id"] == "ST012"


def test_conflicting_session_rejected(tmp_path):
    data = tmp_path / "data"
    shutil.copytree(ROOT / "data", data)
    path = data / "sessions.json"
    rows = json.loads(path.read_text())
    rows.append(rows[0] | {"student_id": "ST015"})
    path.write_text(json.dumps(rows))
    with pytest.raises(ValueError, match="Conflicting session_id"):
        Store(data)


async def test_reset_restores_snapshot_and_clears_log(client, application):
    state = application.state
    original = state.store.sessions["S001"].copy()
    state.store.sessions["S001"]["start"] = "changed"
    state.log_path.write_text("{}\n")
    for _ in range(2):
        assert (await client.post("/reset")).json() == {"ok": True, "data": {}}
        assert state.store.sessions["S001"] == original
        assert state.log_path.read_text() == ""


def test_public_projections():
    store = Store()
    for row in store.students.values():
        assert set(StudentView.model_validate(row).model_dump()) == {
            "student_id",
            "name",
            "grade",
            "coach_id",
            "status",
        }
    for row in store.sessions.values():
        public = SessionView.from_record(row).model_dump()
        assert public["summary"] == (row["summary_for_family"] or None)
        assert not {"mentor_id", "internal_note", "summary_for_family"} & public.keys()
    for entries in store.progress.values():
        for row in entries:
            assert "logged_by" not in ProgressView.model_validate(row).model_dump()
    for row in store.faqs.values():
        assert "audience" not in FAQView.model_validate(row).model_dump()
    for row in store.roadmaps.values():
        RoadmapView.model_validate(row)


async def test_unknown_tool_and_malformed_json_are_safe(client, application):
    response = await client.post(
        "/tools/reset", json={"caller_id": "P001", "role": "parent", "args": {}}
    )
    assert response.json()["error"]["code"] == "not_found"
    response = await client.post(
        "/tools/log_feedback", content='{"args":', headers={"Content-Type": "application/json"}
    )
    assert response.json()["error"]["code"] == "invalid_request"
    assert not application.state.log_path.exists()


async def test_reset_before_any_actions(client, application):
    assert (await client.post("/reset")).json()["ok"]
    assert application.state.log_path.read_bytes() == b""
