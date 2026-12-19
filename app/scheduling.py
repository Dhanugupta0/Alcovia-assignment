from datetime import datetime, timedelta

from .schemas import ToolError
from .store import Store

# F017 supersedes F002. F016 closes Dec 30 through Jan 3, inclusive in IST.
MIN_NOTICE = timedelta(hours=12)
MONTHLY_LIMIT = 3


def winter_break(instant: datetime) -> bool:
    day = (instant.month, instant.day)
    return day >= (12, 30) or day <= (1, 3)


def check_reschedule(store: Store, session: dict, proposed: datetime) -> str:
    """Validate the entire move before changing state. Return an IST timestamp."""
    sid = session["student_id"]
    if store.students[sid]["status"] != "active":
        raise ToolError("forbidden", "Only active students can reschedule sessions.")

    original = store.parse_time(session["start"])
    if session["status"] != "scheduled" or original <= store.now:
        raise ToolError("invalid_request", "Choose a future scheduled session.")

    try:
        start = proposed.astimezone(store.timezone)
        end = start + timedelta(minutes=session["duration_min"])
    except OverflowError as exc:
        raise ToolError("invalid_request", "Choose a date within the supported range.") from exc

    if start == original:
        raise ToolError("invalid_request", "Choose a different start time.")
    if min(original, start) - store.now < MIN_NOTICE:
        raise ToolError("invalid_request", "Both start times must be at least 12 hours away.")
    if store.monthly_moves[sid] >= MONTHLY_LIMIT:
        raise ToolError("invalid_request", "This student has used all three moves this month.")

    # Session intervals are [start, end), so adjacent bookings are allowed.
    if winter_break(start) or winter_break(end - timedelta(microseconds=1)):
        raise ToolError("invalid_request", "Choose a time outside the Dec 30–Jan 3 break.")

    for other in store.sessions.values():
        if other["session_id"] == session["session_id"] or other["status"] != "scheduled":
            continue
        if other["student_id"] != sid and other["mentor_id"] != session["mentor_id"]:
            continue
        other_start = store.parse_time(other["start"])
        other_end = other_start + timedelta(minutes=other["duration_min"])
        if start < other_end and other_start < end:
            # Never disclose the other booking or whose calendar was busy.
            raise ToolError("invalid_request", "That time is unavailable. Choose another slot.")
    return start.isoformat()
