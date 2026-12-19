from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Role = Literal["teen", "parent", "coach"]
ErrorCode = Literal["forbidden", "not_found", "invalid_request", "needs_clarification"]


class ToolError(Exception):
    def __init__(self, code: ErrorCode, message: str):
        super().__init__(message)
        self.code = code


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ToolCall(StrictInput):
    caller_id: str = Field(min_length=1)
    role: Role
    args: dict


class StudentArgs(StrictInput):
    student_id: str = Field(pattern=r"^\S+$", description="ID returned by list_students")


class ListStudentsArgs(StrictInput):
    name: str | None = Field(default=None, description="Partial or full student name")


# Explicit projections keep new source fields private by default.
class StudentView(BaseModel):
    student_id: str
    name: str
    grade: int
    coach_id: str
    status: str


class SessionView(BaseModel):
    session_id: str
    student_id: str
    type: str
    mentor_name: str
    start: str
    duration_min: int
    status: str
    summary: str | None

    @classmethod
    def from_record(cls, record: dict):
        return cls.model_validate({**record, "summary": record["summary_for_family"] or None})


class ProgressView(BaseModel):
    log_id: str
    student_id: str
    date: str
    text: str


class FAQView(BaseModel):
    faq_id: str
    question: str
    answer: str
    updated_at: str


class MilestoneView(BaseModel):
    milestone_id: str
    title: str
    status: str
    due_date: str | None


class GoalView(BaseModel):
    goal_id: str
    title: str
    milestones: list[MilestoneView]


class RoadmapView(BaseModel):
    student_id: str
    updated_at: str
    goals: list[GoalView]
