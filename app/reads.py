from datetime import date
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator

from .authorization import Access
from .schemas import (
    ListStudentsArgs,
    ProgressView,
    RoadmapView,
    SessionView,
    StrictInput,
    StudentArgs,
    StudentView,
    ToolError,
)


class SessionArgs(StudentArgs):
    status: Literal["upcoming", "past"] | None = Field(
        default=None, description="Filter by time. Omit to include cancelled sessions."
    )


ISODate = Annotated[
    str, Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$", json_schema_extra={"format": "date"})
]


class ProgressArgs(StudentArgs):
    start: ISODate | None = Field(
        default=None, alias="from", description="First day, inclusive (YYYY-MM-DD)"
    )
    to: ISODate | None = Field(default=None, description="Last day, inclusive (YYYY-MM-DD)")

    @field_validator("start", "to")
    @classmethod
    def check_date(cls, value):
        if value is not None:
            date.fromisoformat(value)  # Reject impossible calendar dates after checking the shape.
        return value

    @model_validator(mode="after")
    def check_range(self):
        if self.start and self.to and self.start > self.to:
            raise ValueError("from must be on or before to")
        return self


class FAQArgs(StrictInput):
    query: str = Field(pattern=r"\S", description="Programme policy question or keywords")


def normalize(name: str) -> str:
    return " ".join(name.casefold().split())


def list_students(access: Access, args: ListStudentsArgs):
    query = normalize(args.name or "")
    students = []
    for sid in sorted(access.student_ids):
        student = access.student(sid)
        if query in normalize(student["name"]):
            students.append(StudentView.model_validate(student))
    return {"students": students}


def get_roadmap(access: Access, args: StudentArgs):
    access.student(args.student_id)
    roadmap = access.store.roadmaps.get(args.student_id)
    if roadmap is None:
        raise ToolError("not_found", "No roadmap is recorded for this student.")
    return RoadmapView.model_validate(roadmap)


def list_sessions(access: Access, args: SessionArgs):
    access.student(args.student_id)
    store = access.store
    matches = []
    for session in store.sessions.values():
        if session["student_id"] != args.student_id:
            continue
        start = store.parse_time(session["start"])
        if args.status == "upcoming" and (session["status"] != "scheduled" or start <= store.now):
            continue
        if args.status == "past" and start >= store.now:
            continue
        matches.append((start, SessionView.from_record(session)))
    matches.sort(key=lambda pair: pair[0])
    return {"sessions": [view for _, view in matches]}


def get_progress(access: Access, args: ProgressArgs):
    access.student(args.student_id)
    return {
        "entries": [
            ProgressView.model_validate(entry)
            for entry in access.store.progress.get(args.student_id, [])
            if (not args.start or entry["date"] >= args.start)
            and (not args.to or entry["date"] <= args.to)
        ]
    }
