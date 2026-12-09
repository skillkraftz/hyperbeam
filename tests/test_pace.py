"""hyperbeam pace: spare 5-hour usage, weekly budget, projection, stale data, one message per window / day. Fake clock, fake files, fake paste and say. Runs in the lab."""
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path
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
        self.run_pace(rl(five=(40, 200), week=(40, 100)))             # projects to 120%
        self.run_pace(rl(five=(55, -5), week=(40, 100)))              # window over
        self.assertEqual(self.pasted, [])

    def test_one_per_window(self):
        _, st = self.run_pace(rl(five=(55, 70), week=(40, 100)))
        self.assertEqual(len(self.pasted), 1)
        self.run_pace(rl(five=(56, 70), week=(40, 100), t=NOW + 15 * 60) | {}, st, now=NOW + 15 * 60)   # same picture 15 min later
        self.assertEqual(self.pasted, [])

    def five_at(self, used, left_min, t):
        return {"at": t - 60, "five_hour": {"used_percentage": used, "resets_at": t + left_min * 60}, "seven_day": {"used_percentage": 40, "resets_at": t + 100 * H}}

    def test_early_spare(self):
        # 3 h left of 5 (2 h in) at 20% -> projected 50%: nudged though far from the reset; names what to pull
        with mock.patch.object(hb, "pace_unaudited", lambda now: ["alpha", "beta"]):
            self.run_pace(self.five_at(20, 180, NOW + 120 * 60), now=NOW + 120 * 60)
        self.assertEqual(len(self.pasted), 1)
        self.assertIn("night.md open items first", self.pasted[0])
        self.assertIn("not audited in 3+ days (alpha, beta)", self.pasted[0])

    def test_early_not_spare_at_60(self):
        t = NOW + 120 * 60                                            # 2 h in, 24% used -> projected exactly 60: not under
        self.run_pace(self.five_at(24, 180, t), now=t)
        self.assertEqual(self.pasted, [])
        self.run_pace(self.five_at(23, 180, t), now=t)
        self.assertEqual(len(self.pasted), 1)

    def test_early_spare_needs_weekly_budget(self):
        t = NOW + 120 * 60
        d = self.five_at(20, 180, t)
        d["seven_day"] = {"used_percentage": 90, "resets_at": t + 100 * H}   # over budget: only the week message
        self.run_pace(d, now=t)
        self.assertEqual(len(self.pasted), 1)
        self.assertIn("[pace] week", self.pasted[0])

    def test_repeat_rule(self):
        t0 = NOW + 60 * 60                                            # 1 h in, 2% used
        _, st = self.run_pace(self.five_at(2, 240, t0), now=t0)
        self.assertEqual(len(self.pasted), 1)
        t = t0 + 15 * 60
        self.run_pace(self.five_at(6, 225, t), st, now=t)            # 15 min later, +4 points: wait
        self.assertEqual(self.pasted, [])
        self.run_pace(self.five_at(13, 225, t), st, now=t)            # +11 points (still projected < 60): picture changed
        self.assertEqual(len(self.pasted), 1)

    def test_repeat_after_45_min(self):
        t0 = NOW + 60 * 60
        _, st = self.run_pace(self.five_at(2, 240, t0), now=t0)
        t = t0 + 44 * 60
        self.run_pace(self.five_at(3, 196, t), st, now=t)
        self.assertEqual(self.pasted, [])
        t = t0 + 45 * 60
        self.run_pace(self.five_at(3, 195, t), st, now=t)
        self.assertEqual(len(self.pasted), 1)

    def test_repeat_when_under_60_min_left(self):
        t0 = NOW + 100 * 60                                           # 200 min left, 5% used
        _, st = self.run_pace(self.five_at(5, 200, t0), now=t0)
        t = NOW + 242 * 60                                            # 58 min left; pretend the last nudge was 10 min ago with 70 min left
        st["spare_info"][0] = t - 10 * 60
        st["spare_info"][2] = 70 * 60
        self.run_pace(self.five_at(30, 58, t), st, now=t)
        self.assertEqual(len(self.pasted), 1)
        self.run_pace(self.five_at(31, 53, t + 5 * 60), st, now=t + 5 * 60)   # already under 60 at the last nudge: wait
        self.assertEqual(self.pasted, [])

    def test_busy_pane_does_not_record(self):
        t0 = NOW + 60 * 60
        _, st = self.run_pace(self.five_at(10, 240, t0), ready=False, now=t0)
        self.assertNotIn("spare_info", st)

    def test_night_window_is_quiet(self):
        n = time.mktime((2026, 12, 8, 3, 30, 0, 0, 0, -1))            # inside shift_night (02:00-06:00)
        d = {"at": n - 60, "five_hour": {"used_percentage": 5, "resets_at": n + 100 * 60}, "seven_day": {"used_percentage": 40, "resets_at": n + 100 * H}}
        r, st = self.run_pace(d, now=n)
        self.assertEqual((r, self.pasted), ([], []))
        self.assertTrue(any("night window" in o for o in self.out))
        n2 = time.mktime((2026, 12, 8, 6, 0, 0, 0, 0, -1))            # window end is exclusive
        d = {"at": n2 - 60, "five_hour": {"used_percentage": 5, "resets_at": n2 + 100 * 60}, "seven_day": {"used_percentage": 40, "resets_at": n2 + 100 * H}}
        self.run_pace(d, st, now=n2)
        self.assertEqual(len(self.pasted), 1)

    def test_unaudited(self):
        with tempfile.TemporaryDirectory() as d:
            rep = Path(d) / "projects" / "alpha-1" / "reports"
            rep.mkdir(parents=True)
            fin = time.strftime("%Y-%m-%d %H:%M", time.localtime(NOW - 2 * 86400))
            (rep / "a.md").write_text(f"# Audit alpha read-only\n\n- project: alpha\n- started: -\n- finished: {fin}\n- branch: -\n- PR: -\n- transcript: -\n")
            with mock.patch.object(hb, "DATA_DIR", Path(d)), mock.patch.object(hb, "load_manifests", lambda: {"alpha": {}, "beta": {}}):
                self.assertEqual(hb.pace_unaudited(NOW), ["beta"])
                self.assertEqual(hb.pace_unaudited(NOW + 2 * 86400), ["alpha", "beta"])

    def test_busy_pane_retries(self):
        _, st = self.run_pace(rl(five=(55, 70), week=(40, 100)), ready=False)
        self.assertNotIn("spare", st)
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
        self.assertIn("OnCalendar=*:00,15,30,45:00", u["hyperbeam-pace.timer"])
        self.assertIn(" pace\n", u["hyperbeam-pace.service"])

    def test_trusts_higher_seen_value(self):
        st = {}
        self.run_pace(rl(five=(64, 49), week=(40, 100)), st=st)
        st.pop("spare_info", None)                                          # not the repeat rule's business here
        r, st = self.run_pace(rl(five=(23, 49), week=(40, 100)), st=st)     # a stale writer's lower value, same window
        self.assertEqual(st["seen"]["five_hour"][1], 64)
        self.assertIn("64% used", r[0][2])                                 # acts on 64, not the stale 23
        r, st = self.run_pace(rl(five=(23, 49 + 300), week=(40, 100)), st=st)   # a new window: the low value stands
        self.assertEqual(st["seen"]["five_hour"][1], 23)


class RateFile(unittest.TestCase):
    """hooks/rate-limits.sh: the writer of rate-limits.json never goes backwards. Temp files only."""
    SCRIPT = hb.HERE / "hooks" / "rate-limits.sh"

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.f = Path(self.tmp) / "hyperbeam" / "rate-limits.json"

    def write(self, five=None, week=None):
        rl = {}
        if five:
            rl["five_hour"] = {"used_percentage": five[0], "resets_at": five[1]}
        if week:
            rl["seven_day"] = {"used_percentage": week[0], "resets_at": week[1]}
        env = dict(os.environ, XDG_DATA_HOME=self.tmp)
        subprocess.run(["bash", str(self.SCRIPT)], input=json.dumps({"rate_limits": rl}), text=True, env=env, check=True)

    def read(self):
        return json.loads(self.f.read_text())

    def test_lower_value_in_same_window_is_ignored(self):
        self.write(five=(64, 10000), week=(30, 500000))
        self.write(five=(23, 10000), week=(20, 500000))
        d = self.read()
        self.assertEqual((d["five_hour"]["used_percentage"], d["seven_day"]["used_percentage"]), (64, 30))
        self.write(five=(70, 10000))
        self.assertEqual(self.read()["five_hour"]["used_percentage"], 70)
        self.assertEqual(self.read()["seven_day"]["used_percentage"], 30)

    def test_new_window_replaces(self):
        self.write(five=(64, 10000))
        self.write(five=(3, 28000))
        self.assertEqual(self.read()["five_hour"], {"used_percentage": 3, "resets_at": 28000})

    def test_older_window_ignored(self):
        self.write(five=(3, 28000))
        self.write(five=(90, 10000))
        self.assertEqual(self.read()["five_hour"], {"used_percentage": 3, "resets_at": 28000})

    def test_concurrent_writers(self):
        self.write(five=(1, 10000))
        env = dict(os.environ, XDG_DATA_HOME=self.tmp)
        procs = []
        for i in range(40):
            p = subprocess.Popen(["bash", str(self.SCRIPT)], stdin=subprocess.PIPE, text=True, env=env)
            p.stdin.write(json.dumps({"rate_limits": {"five_hour": {"used_percentage": (i * 7) % 41, "resets_at": 10000}}}))
            p.stdin.close()
            procs.append(p)
        for p in procs:
            p.wait()
        self.assertEqual(self.read()["five_hour"]["used_percentage"], 40)   # the max of (i*7)%41 over i<40, file valid JSON

    def test_statusline_snippet_upgrade(self):
        script = Path(self.tmp) / "sl.sh"
        script.write_text("#!/bin/bash\ninput=$(cat)\necho hi\n" + hb.STATUSLINE_MARK + " (old)\n{ old line; } 2>/dev/null\necho tail\n")
        settings = Path(self.tmp) / "settings.json"
        settings.write_text(json.dumps({"statusLine": {"type": "command", "command": f"bash {script}"}}))
        self.assertIn("updated", hb.install_statusline(settings))
        text = script.read_text()
        self.assertIn("rate-limits.sh", text)
        self.assertNotIn("old line", text)
        self.assertIn("echo tail", text)
        self.assertEqual(hb.install_statusline(settings), "")


if __name__ == "__main__":
    unittest.main()
