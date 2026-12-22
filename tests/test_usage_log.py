"""hyperbeam usage history: the log (dedupe, lock), the week report, the measured points per window, pace using it, the weekly note. Fake clock, fake files. Runs in the lab."""
import json
import tempfile
import time
from pathlib import Path
from unittest import mock
import unittest

from common import hb

H = 3600
RESET = time.mktime((2026, 12, 10, 4, 0, 0, 0, 0, -1))     # the week's reset
START = RESET - 7 * 86400


def make_rows():
    """Two 5-hour windows on Wed 12-09 (the first full: 100%, 13 week points; the second half: 50%, 6 points), a shift row, workers."""
    rows = []
    t0 = START + 5 * 86400                  # Tue 12-08 04:00
    wk = 40.0
    for i in range(21):                     # window 1: 5 h, a reading every 15 min
        five = i * 5
        wk = 40 + 13 * i / 20
        rows.append({"t": int(t0 + i * 900), "five": five, "five_resets": int(t0 + 5 * H), "week": round(wk, 2), "week_resets": int(RESET), "workers": 2, "shift": None})
    t1 = t0 + 5 * H
    for i in range(1, 11):                  # window 2: 2.5 h to 50%, on a night shift
        rows.append({"t": int(t1 + i * 900), "five": i * 5, "five_resets": int(t1 + 5 * H), "week": round(53 + 6 * i / 10, 2), "week_resets": int(RESET), "workers": 0, "shift": "night"})
    return rows


class UsageLog(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.log = self.tmp / "usage-log.jsonl"

    def test_append_skips_duplicates(self):
        row = hb.usage_log_row({"five_hour": {"used_percentage": 10, "resets_at": 5000}, "seven_day": {"used_percentage": 20, "resets_at": 9000}}, 1000, 1, None)
        self.assertTrue(hb.usage_log_append(row, self.log))
        self.assertFalse(hb.usage_log_append(dict(row, t=1900), self.log))          # only the time differs
        self.assertTrue(hb.usage_log_append(dict(row, t=2800, week=21), self.log))
        self.assertTrue(hb.usage_log_append(dict(row, t=3700, workers=2), self.log))
        rows = [json.loads(l) for l in self.log.read_text().splitlines()]
        self.assertEqual([r["t"] for r in rows], [1000, 2800, 3700])
        self.assertEqual(rows[0]["workers"], 1)

    def test_pace_run_logs_a_fresh_reading(self):
        now = START + 3 * 86400
        rl = {"at": now - 30, "five_hour": {"used_percentage": 10, "resets_at": now + 3 * H}, "seven_day": {"used_percentage": 30, "resets_at": RESET}}
        hb.pace_run(now=now, rl=rl, state={}, paste=lambda t: True, say=lambda t: None, out=lambda s: None, log=self.log)
        hb.pace_run(now=now + 900, rl=dict(rl, at=now + 800), state={}, paste=lambda t: True, say=lambda t: None, out=lambda s: None, log=self.log)
        self.assertEqual(len(self.log.read_text().splitlines()), 1)         # the second was a duplicate
        hb.pace_run(dry=True, now=now, rl=rl, state={}, out=lambda s: None, log=self.tmp / "dry.jsonl")
        self.assertFalse((self.tmp / "dry.jsonl").exists())

    def test_week_stats(self):
        rows = make_rows()
        now = RESET + 60
        st = hb.usage_week_stats(rows, RESET, now)
        self.assertTrue(st["done"])
        self.assertAlmostEqual(st["used"], 59)
        self.assertAlmostEqual(st["unused"], 41)
        self.assertAlmostEqual(st["ppw"], (13 + 5.4) / 1.5, places=1)           # 18.4 points over 1.5 full windows
        self.assertEqual(st["windows"], 2)
        day = st["days"][0]
        self.assertEqual(day[0], time.strftime("%Y-%m-%d", time.localtime(rows[-1]["t"])))
        self.assertAlmostEqual(day[1], 19, places=0)
        self.assertGreater(day[3], 0)                                           # shift points
        self.assertIsNotNone(st["ppwh"])

    def test_measured_ppw_needs_a_finished_week(self):
        rows = make_rows()
        v, measured = hb.usage_measured_ppw(rows, now=START + 6 * 86400)      # the week is still running
        self.assertEqual((v, measured), (hb.PACE_WINDOW_WEEK, False))
        v, measured = hb.usage_measured_ppw(rows, now=RESET + 60)
        self.assertTrue(measured)
        self.assertAlmostEqual(v, 18.4 / 1.5, places=1)
        self.assertEqual(hb.usage_measured_ppw([], now=RESET), (hb.PACE_WINDOW_WEEK, False))

    def test_report(self):
        out = "\n".join(hb.usage_week_report(last=True, now=RESET + 60, rows=make_rows()))
        self.assertIn("finished", out)
        self.assertIn("41 points unused", out)
        self.assertIn("points per full 5h window: 12.3", out)
        self.assertIn("line vs actual", out)
        self.assertIn("no running week", "\n".join(hb.usage_week_report(rows=make_rows(), now=RESET + 60)))
        self.assertIn("running", "\n".join(hb.usage_week_report(rows=make_rows(), now=RESET - 3600)))

    @mock.patch.object(hb, "pace_approved", lambda: [("night.md", "x")])
    def test_pace_nudge_says_the_measured_number(self):
        now = START + 3.5 * 86400
        rl = {"at": now - 30, "five_hour": {"used_percentage": 10, "resets_at": now + 3 * H}, "seven_day": {"used_percentage": 20, "resets_at": RESET}}
        out = []
        pasted = []
        hb.pace_run(now=now, rl=rl, state={}, paste=lambda t: pasted.append(t) or True, say=lambda t: None, out=out.append, ppw_rows=[])
        self.assertNotIn("measured", pasted[0])
        pasted.clear()
        hb.pace_run(now=now + 10, rl=dict(rl, at=now), state={}, paste=lambda t: pasted.append(t) or True, say=lambda t: None, out=out.append, ppw_rows=[
            dict(r, t=r["t"] - 7 * 86400, week_resets=r["week_resets"] - 7 * 86400, five_resets=r["five_resets"] - 7 * 86400) for r in make_rows()])
        self.assertIn("(measured 12.3 points per window)", pasted[0])

    def test_weekly_note(self):
        mgr, said, st = self.tmp / "manager", [], {}
        path = hb.usage_week_note(RESET + 120, st, said.append, rows=make_rows(), mgr=mgr)
        self.assertEqual(path, mgr / "usage" / "2026-12-10.md")
        text = path.read_text()
        self.assertEqual(len(text.splitlines()), 5)
        self.assertIn("Used 59%", text)
        self.assertIn("41 points unused", " ".join(said) + text)
        self.assertEqual(len(said), 1)
        self.assertIn("12.3 points per 5-hour window", said[0])
        self.assertIsNone(hb.usage_week_note(RESET + 900, st, said.append, rows=make_rows(), mgr=mgr))     # once
        self.assertIsNone(hb.usage_week_note(RESET - 5, {}, said.append, rows=make_rows(), mgr=mgr))        # not finished


if __name__ == "__main__":
    unittest.main()
