"""Exercise persisted reminder markers with a synthetic offline SQLite database."""
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from core.database import Database
from core.models import AcademicActivity, ActivityType, Course, SubmissionStatus
from engine.deadline import DeadlineEngine


class NonPositiveSentReminderTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Database(str(Path(directory.name) / "test.db"))
        self.db.upsert_course(Course(course_id="course", name="Example"))
        self.engine = DeadlineEngine(self.db, reminder_hours=[24, 12, 6])
        self.now = datetime(2026, 1, 1, 12)
        clock = patch("core.models.datetime", wraps=datetime)
        self.addCleanup(clock.stop)
        clock.start().now.return_value = self.now

    def store_activity(self, key, sent, remaining, status=SubmissionStatus.NOT_SUBMITTED):
        self.db.upsert_activity(AcademicActivity(
            activity_id=key, course_id="course", course_name="Example",
            activity_type=ActivityType.ASSIGNMENT, title="Synthetic task",
            deadline=self.now + remaining if remaining is not None else None,
            submission_status=status, reminders_sent=sent,
        ))
        self.assertEqual(self.db.get_activity(key).reminders_sent, sent)

    def due(self):
        return {activity.activity_id: threshold
                for activity, threshold in self.engine.evaluate_reminders()}

    def test_zero_and_negative_markers_do_not_suppress_upcoming_reminders(self):
        for key, sent in (("zero", [0]), ("negative", [-2]),
                          ("mixed", [0, -2]), ("empty", [])):
            self.store_activity(key, sent, timedelta(hours=10))
        self.assertEqual(self.due(), {key: 12 for key in ("zero", "negative", "mixed", "empty")})

    def test_sent_positive_smaller_or_equal_threshold_still_suppresses(self):
        self.store_activity("smaller", [0, 6, -2], timedelta(hours=10))
        self.store_activity("equal", [0, 12], timedelta(hours=10))
        self.store_activity("positive-only", [6], timedelta(hours=10))
        self.assertEqual(self.due(), {})

    def test_larger_positive_threshold_does_not_suppress_and_new_send_deduplicates(self):
        self.store_activity("next", [24, 0, -2], timedelta(hours=10))
        self.assertEqual(self.due(), {"next": 12})
        self.db.record_reminder_sent("next", 12)
        self.assertEqual(self.db.get_activity("next").reminders_sent, [24, 0, -2, 12])
        self.assertEqual(self.due(), {})

    def test_exact_threshold_and_one_second_above(self):
        self.store_activity("boundary", [0], timedelta(hours=6))
        self.store_activity("above", [-1], timedelta(hours=6, seconds=1))
        self.store_activity("due-now", [0], timedelta())
        self.assertEqual(self.due(), {"boundary": 6, "above": 12, "due-now": 6})

    def test_overdue_missing_and_completed_activities_remain_excluded(self):
        self.store_activity("overdue", [0], timedelta(seconds=-1))
        self.store_activity("missing", [-1], None)
        for status in (SubmissionStatus.SUBMITTED, SubmissionStatus.LATE_SUBMITTED,
                       SubmissionStatus.GRADED):
            self.store_activity(status.name, [0], timedelta(hours=3), status)
        self.assertEqual(self.due(), {})
