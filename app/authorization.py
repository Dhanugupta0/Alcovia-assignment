from .schemas import ToolCall, ToolError
from .store import Store


class Access:
    """Resolve permissions from the app-supplied identity, never from tool args."""

    def __init__(self, store: Store, call: ToolCall):
        self.store = store
        self.role = call.role
        caller = call.caller_id
        directory = {"teen": store.students, "parent": store.parents, "coach": store.coaches}
        identity = directory[self.role].get(caller)
        if identity is None:
            raise ToolError("forbidden", "Caller identity and role could not be verified.")

        if self.role == "teen":
            self.student_ids = {caller}
        else:
            # Fail closed if the two directions of a relationship disagree.
            self.student_ids = set()
            for sid in identity["student_ids"]:
                student = store.students.get(sid)
                if not student:
                    continue
                if self.role == "parent" and caller in student["parent_ids"]:
                    self.student_ids.add(sid)
                if self.role == "coach" and caller == student["coach_id"]:
                    self.student_ids.add(sid)

    def student(self, student_id: str) -> dict:
        if student_id not in self.student_ids:
            raise ToolError("forbidden", "Student is outside your access scope.")
        return self.store.students[student_id]

    def session(self, session_id: str) -> dict:
        record = self.store.sessions.get(session_id)
        if not record or record["student_id"] not in self.student_ids:
            raise ToolError("forbidden", "No accessible session with that ID.")
        return record

    def visible_faqs(self):
        for faq in self.store.faqs.values():
            if faq["audience"] == "all" or (faq["audience"] == "internal" and self.role == "coach"):
                yield faq
