from typing import Annotated

from pydantic import AwareDatetime, Field, StringConstraints, field_validator

from .authorization import Access
from .scheduling import check_reschedule
from .schemas import SessionView, StrictInput, StudentArgs, ToolError

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, pattern=r"\S")]


class RescheduleArgs(StrictInput):
    session_id: str = Field(pattern=r"^\S+$", description="ID from list_sessions")
    new_datetime: AwareDatetime = Field(
        strict=False, description="ISO 8601 start time with an explicit offset or Z"
    )

    @field_validator("new_datetime", mode="before")
    @classmethod
    def require_datetime_string(cls, value):
        # Pydantic also accepts epoch numbers, which are ambiguous for a tool caller.
        if not isinstance(value, str) or "T" not in value.upper():
            raise ValueError("Use an ISO 8601 datetime with a timezone offset")
        return value


class EscalationArgs(StudentArgs):
    reason: NonBlank = Field(description="Short reason for follow-up, such as mentor_change")
    summary: NonBlank = Field(description="What happened and what the user wants the coach to do")


class FeedbackArgs(StudentArgs):
    text: NonBlank = Field(description="Feedback or complaint in the caller’s own words")


# Handlers prepare public output and private log fields without mutating the store.
def reschedule_session(access: Access, args: RescheduleArgs):
    session = access.session(args.session_id)
    start = check_reschedule(access.store, session, args.new_datetime)
    view = SessionView.from_record(session | {"start": start})
    return {"session": view}, {
        "student_id": session["student_id"],
        "session_id": session["session_id"],
        "old_start": session["start"],
        "new_start": start,
    }


def escalate_to_coach(access: Access, args: EscalationArgs):
    student = access.student(args.student_id)
    coach = access.store.coaches.get(student["coach_id"])
    if not coach or args.student_id not in coach["student_ids"]:
        raise ToolError("not_found", "No verified coach assignment for this student.")
    task = {
        "task_id": f"T-{access.store.task_count + 1:04d}",
        "student_id": args.student_id,
        "coach_id": coach["coach_id"],
        "reason": args.reason,
    }
    return {"task": task}, task | {"summary": args.summary}


def log_feedback(access: Access, args: FeedbackArgs):
    access.student(args.student_id)
    feedback = {
        "feedback_id": f"FB-{access.store.feedback_count + 1:04d}",
        "student_id": args.student_id,
    }
    return {"feedback": feedback}, feedback | {"text": args.text}
