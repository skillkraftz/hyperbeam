"""hyperbeam pace: spare 5-hour usage, weekly budget, projection, stale data, one message per window / day. Fake clock, fake files, fake paste and say. Runs in the lab."""
import time
import unittest
from unittest import mock

from common import hb

NOW = time.mktime((2026, 12, 8, 13, 40, 0, 0, 0, -1))
H = 3600


def rl(five=None, week=None, age=60, t=NOW):
    d = {"at": t - age}
    if five:
        d["five_hour"] = {"used_percentage": five[0], "resets_at": t + five[1] * 60}
    if week:
        d["seven_day"] = {"used_percentage": week[0], "resets_at": t + week[1] * H}   # (used, hours left)
    return d


class Pace(unittest.TestCase):
    def run_pace(self, data, st=None, ready=True, now=NOW):
        self.pasted, self.said, self.out = [], [], []
        st = {} if st is None else st

        def paste(t):
            if ready:
                self.pasted.append(t)
            return ready
        with mock.patch.object(hb, "listen_log", lambda m: self.out.append("LOG " + m)):
            r = hb.pace_run(now=now, rl=data, state=st, paste=paste, say=self.said.append, out=self.out.append)
        return r, st

    def test_spare(self):
        r, st = self.run_pace(rl(five=(55, 70), week=(40, 100)))      # 3.5 days into the week at 40%: on budget
        self.assertEqual(len(self.pasted), 1)
        self.assertIn("[pace] 5-hour window: 55% used, 70 min left, ~28% spare", self.pasted[0])
        self.assertIn("night.md", self.pasted[0])
        self.assertEqual(self.said, [])

    def test_no_spare(self):
        self.run_pace(rl(five=(80, 70), week=(40, 100)))              # projects to 104%
        self.run_pace(rl(five=(10, 200), week=(40, 100)))             # more than 90 min left
        self.run_pace(rl(five=(55, -5), week=(40, 100)))              # window over
        self.assertEqual(self.pasted, [])

    def test_one_per_window(self):
        _, st = self.run_pace(rl(five=(55, 70), week=(40, 100)))
        self.assertEqual(len(self.pasted), 1)
        self.run_pace(rl(five=(56, 40), week=(40, 100), t=NOW + 30 * 60), st, now=NOW + 30 * 60)   # same window, 30 min later (resets_at is NOW + 70 min)
        self.assertEqual(self.pasted, [])

    def test_busy_pane_retries(self):
        _, st = self.run_pace(rl(five=(55, 70), week=(40, 100)), ready=False)
        self.assertEqual(st, {})
        self.run_pace(rl(five=(55, 70), week=(40, 100)), st)
        self.assertEqual(len(self.pasted), 1)

    def test_week_over_budget(self):
        # 3.5 days left of 7 -> budget 60%; 72% used
        _, st = self.run_pace(rl(five=(55, 70), week=(72, 84)))
        self.assertEqual(len(self.pasted), 1)
        self.assertIn("[pace] week: 72% used, resets", self.pasted[0])
        self.assertIn("runs out ~", self.pasted[0])
        self.assertNotIn("5-hour", self.pasted[0])                    # rule 1 is off
        self.assertEqual(len(self.said), 1)
        self.assertTrue(self.said[0].startswith("Usage this week: 72% used"))
        self.assertIn("at this pace", self.said[0])

    def test_week_message_once_per_day(self):
        _, st = self.run_pace(rl(week=(72, 84)))
        self.run_pace(rl(week=(73, 83.5)), st)
        self.assertEqual((self.pasted, self.said), ([], []))
        self.run_pace(rl(week=(80, 60), t=NOW + 24 * H), st, now=NOW + 24 * H)   # next day: again
        self.assertEqual((len(self.pasted), len(self.said)), (1, 1))

    def test_projection_only(self):
        # 5 days left, 2 elapsed: budget ~39%; 33% is under it, but that pace (116% of the week) runs out before the reset
        r, _ = self.run_pace(rl(week=(25, 5 * 24)))
        self.assertEqual(len(r), 0)                                   # 87% of the week at this pace: fine
        r, _ = self.run_pace(rl(week=(33, 5 * 24)))
        self.assertEqual(len(r), 1)
        self.assertIn("runs out ~", r[0][2])

    def test_week_on_budget(self):
        r, _ = self.run_pace(rl(week=(50, 84)))
        self.assertEqual(r, [])

    def test_stale(self):
        st = {}
        r, _ = self.run_pace(rl(five=(55, 70), week=(99, 10), age=3 * H), st)
        self.assertEqual((r, self.pasted, self.said), ([], [], []))
        self.assertEqual(self.run_pace(None)[0], [])

    def test_dry(self):
        with mock.patch.object(hb, "manager_pane", side_effect=AssertionError("no pane in a dry run")):
            r = hb.pace_run(dry=True, now=NOW, rl=rl(five=(55, 70), week=(40, 100)), state={}, say=self.fail, out=lambda s: None)
        self.assertEqual(len(r), 1)

    def test_units(self):
        u = hb.pace_units()
        self.assertIn("OnCalendar=*:00,30:00", u["hyperbeam-pace.timer"])
        self.assertIn(" pace\n", u["hyperbeam-pace.service"])


if __name__ == "__main__":
    unittest.main()
