import json
import os
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]


class Store:
    """A fresh instance restores the original records without editing the fixtures."""

    def __init__(self, data_dir: Path = ROOT / "data"):
        def read(name):
            return json.loads((data_dir / f"{name}.json").read_text(encoding="utf-8"))

        def index(name, key):
            records = {}
            for row in read(name):
                identifier = row[key]
                if identifier in records and records[identifier] != row:
                    raise ValueError(f"Conflicting {key} in {name}")
                records[identifier] = row
            return records

        meta = read("meta")
        self.timezone = ZoneInfo(meta["timezone"])
        self.now = self.parse_time(meta["now"])
        self.students = index("students", "student_id")
        self.parents = index("parents", "parent_id")
        self.coaches = index("coaches", "coach_id")
        self.roadmaps = index("roadmaps", "student_id")
        self.sessions = index("sessions", "session_id")
        self.faqs = index("faqs", "faq_id")
        self.progress = defaultdict(list)
        for entry in read("progress_logs"):
            # One source entry uses st003. Never normalize caller credentials.
            student_id = entry["student_id"].strip().upper()
            if student_id not in self.students:
                raise ValueError("Unknown student in progress logs")
            entry["student_id"] = student_id
            if "/" in entry["date"]:
                entry["date"] = datetime.strptime(entry["date"], "%d/%m/%Y").date().isoformat()
            self.progress[student_id].append(entry)
        for entries in self.progress.values():
            entries.sort(key=lambda row: row["date"])

        self.monthly_moves = Counter()
        self.task_count = 0
        self.feedback_count = 0

    def parse_time(self, value: str) -> datetime:
        instant = datetime.fromisoformat(value)
        if instant.tzinfo is None:
            raise ValueError("An explicit timezone is required")
        return instant.astimezone(self.timezone)

    def replay(self, path: Path):
        if not path.exists():
            return
        with path.open(encoding="utf-8") as log:
            for number, line in enumerate(log, 1):
                try:
                    if not line.endswith("\n"):
                        raise ValueError("Incomplete event")
                    event = json.loads(line)
                    if event["action"] == "reschedule_session":
                        session = self.sessions[event["session_id"]]
                        if (
                            session["student_id"] != event["student_id"]
                            or session["start"] != event["old_start"]
                        ):
                            raise ValueError("Session history does not match the dataset")
                        self.parse_time(event["new_start"])
                    self._apply(event)
                except (KeyError, ValueError, TypeError, OverflowError) as exc:
                    raise ValueError(f"Invalid action log at line {number}") from exc

    def commit(self, path: Path, event: dict):
        """Persist one validated action before making its effects visible."""
        payload = (json.dumps(event) + "\n").encode("utf-8")
        if not path.exists():
            path.touch(mode=0o600)
        with path.open("ab", buffering=0) as log:
            offset = log.tell()
            try:
                if log.write(payload) != len(payload):
                    raise OSError("Incomplete action log write")
                os.fsync(log.fileno())
            except OSError:
                log.truncate(offset)
                raise
        self._apply(event)

    def _apply(self, event: dict):
        # Tasks and feedback live in the log. Only session times and counters
        # are needed by subsequent calls, both live and after a restart.
        action = event["action"]
        when = self.parse_time(event["timestamp"])
        if action == "reschedule_session":
            self.sessions[event["session_id"]]["start"] = event["new_start"]
            if (when.year, when.month) == (self.now.year, self.now.month):
                self.monthly_moves[event["student_id"]] += 1
        elif action == "escalate_to_coach":
            self.task_count += 1
        elif action == "log_feedback":
            self.feedback_count += 1
        else:
            raise ValueError("Unknown action")
