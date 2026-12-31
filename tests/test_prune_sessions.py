import unittest
from datetime import date

from scripts.prune_sessions import prune_expired_sessions


class PruneSessionsTest(unittest.TestCase):
    def test_removes_only_sessions_with_all_parts_ended_before_today(self):
        sessions = [
            {"id": "nested", "delar": [{"slutdatum": {"datum": "2026-12-26", "kalla": "tryckt"}}]},
            {"id": "expired", "delar": [{"slutdatum": "2026-12-26"}]},
            {"id": "ends-today", "delar": [{"slutdatum": "2026-12-27"}]},
            {"id": "future-part", "delar": [{"slutdatum": "2026-12-26"},
                                             {"slutdatum": "2026-12-28"}]},
            {"id": "undated-part", "delar": [{"slutdatum": "2026-12-26"},
                                              {"slutdatum": None}]},
            {"id": "invalid-date", "delar": [{"slutdatum": "not-a-date"}]},
        ]

        retained, removed = prune_expired_sessions(sessions, date(2026, 12, 27))

        self.assertEqual(removed, 2)
        self.assertEqual([session["id"] for session in retained],
                         ["ends-today", "future-part", "undated-part", "invalid-date"])

    def test_keeps_sessions_without_parts(self):
        retained, removed = prune_expired_sessions([{"id": "no-dates"}], date(2026, 12, 27))

        self.assertEqual(removed, 0)
        self.assertEqual(retained, [{"id": "no-dates"}])
