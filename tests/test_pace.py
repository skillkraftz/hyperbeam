"""hyperbeam pace: the weekly line, the 48 h rule, spare nudges, the shift stop thresholds, stale data. Fake clock, fake files, fake paste and say. Runs in the lab."""
import json
import os
import shutil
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
    def setUp(self):
        """One approved item is open, unless a test says otherwise."""
        self.mgr = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.mgr, ignore_errors=True)
        (self.mgr / "backlog.md").write_text("- [ ] alpha: the approved thing [go]\n")
        for p in (mock.patch.object(hb, "MANAGER_DIR", self.mgr), mock.patch.object(hb, "load_manifests", lambda: {"alpha": {}, "old": {"archived": True}})):
            p.start()
            self.addCleanup(p.stop)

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

    def wk(self, used, el, five=(10, 200), t=NOW, age=60):
        """A reading `el` (0-1) of the way through the week, week `used`%, five = (used, minutes left)."""
        d = {"at": t - age, "seven_day": {"used_percentage": used, "resets_at": t + (1 - el) * 7 * 86400}}
        if five:
            d["five_hour"] = {"used_percentage": five[0], "resets_at": t + five[1] * 60}
        return d

    def test_line_math(self):
        w = hb.pace_week({"used_percentage": 30, "resets_at": NOW + 3.5 * 86400}, NOW)
        self.assertAlmostEqual(w["line"], 50)
        self.assertAlmostEqual(w["spare"], 20)
        self.assertFalse(w["last"])
        self.assertFalse(w["over"])
        self.assertTrue(hb.pace_week({"used_percentage": 60, "resets_at": NOW + 3.5 * 86400}, NOW)["over"])       # line 50 + 10
        self.assertFalse(hb.pace_week({"used_percentage": 59.9, "resets_at": NOW + 3.5 * 86400}, NOW)["over"])
        self.assertIsNone(hb.pace_week({"used_percentage": 30, "resets_at": NOW - 1}, NOW))

    def test_spare_message(self):
        _, st = self.run_pace(self.wk(35, 0.5))                      # line 50, 15 points spare
        self.assertEqual(len(self.pasted), 1)
        self.assertIn("[pace] week 35% used, line 50%: ~15 points spare ≈ 1 full windows; reset ", self.pasted[0])
        self.assertIn("Approved and open: backlog.md: alpha: the approved thing.", self.pasted[0])
        self.assertEqual(self.said, [])

    def test_spare_threshold(self):
        self.run_pace(self.wk(46, 0.5))                              # 4 points under the line: no
        self.assertEqual(self.pasted, [])
        self.run_pace(self.wk(45, 0.5))                              # exactly 5: yes
        self.assertEqual(len(self.pasted), 1)

    def test_any_hour_and_five_hour_ignored(self):
        n = time.mktime((2026, 12, 8, 3, 30, 0, 0, 0, -1))           # in the night window; the 5-hour projection no longer matters
        self.run_pace(self.wk(20, 0.5, five=(80, 70), t=n), now=n)
        self.assertEqual(len(self.pasted), 1)

    def test_five_hour_full_no_nudge(self):
        self.run_pace(self.wk(20, 0.5, five=(95, 30)))
        self.assertEqual(self.pasted, [])
        self.run_pace(self.wk(20, 0.5, five=(94, 30)))
        self.assertEqual(len(self.pasted), 1)

    def test_last_48_hours(self):
        el = 1 - 47 / 168                                            # 47 h before the reset: line 72
        self.run_pace(self.wk(71, el))                               # only 1 point under the line, but in the last 48 h: any spare
        self.assertEqual(len(self.pasted), 1)
        self.assertIn("reset in under 48 h", self.pasted[0])
        self.assertIn("~29 points spare", self.pasted[0])             # spare counts to 100 then
        self.run_pace(self.wk(99, el))
        self.assertEqual(len(self.pasted), 1)
        self.run_pace(self.wk(100, el))                              # nothing left
        self.assertEqual(self.pasted, [])
        self.assertFalse(hb.pace_week({"used_percentage": 99, "resets_at": NOW + 47 * H}, NOW)["over"])   # no "over" in the last 48 h
        self.run_pace(self.wk(66, 1 - 49 / 168))                     # 49 h before: back to the 5-point rule (line 70.8, 4.8 under)
        self.assertEqual(self.pasted, [])

    def test_between_line_and_over_is_quiet(self):
        r, _ = self.run_pace(self.wk(55, 0.5))                       # line 50, 5 over: no spare, no warning
        self.assertEqual((r, self.pasted), ([], []))
        r, _ = self.run_pace(self.wk(60, 0.5))                       # 10 over: warning
        self.assertEqual(len(self.pasted), 1)
        self.assertIn("[pace] week: 60% used, line 50%", self.pasted[0])

    def test_repeat_rule(self):
        _, st = self.run_pace(self.wk(20, 0.5))
        self.assertEqual(len(self.pasted), 1)
        # Use fixed resets_at to test repeat timing rule specifically
        fixed_resets = NOW + (1 - 0.5) * 7 * 86400  # same resets as first run
        t = NOW + 5 * 3600 + 59 * 60
        data = {"at": t - 60, "seven_day": {"used_percentage": 20, "resets_at": fixed_resets}, "five_hour": {"used_percentage": 10, "resets_at": t + 200 * 60}}
        self.run_pace(data, st, now=t)
        self.assertEqual(self.pasted, [])
        t = NOW + 6 * 3600
        self.run_pace(data, st, now=t)
        self.assertEqual(len(self.pasted), 1)

    def test_busy_pane_does_not_record(self):
        _, st = self.run_pace(self.wk(20, 0.5), ready=False)
        self.assertNotIn("spare_info", st)
        self.run_pace(self.wk(20, 0.5), st)
        self.assertEqual(len(self.pasted), 1)

    def test_no_approved_work_no_nudge(self):
        (self.mgr / "night.md").write_text("# Night list\n\n- [x] ticked\n\n## Done\n- [ ] an old line under Done\n")
        (self.mgr / "backlog.md").write_text("- [ ] alpha: not approved\n- [x] alpha: finished [go]\n- [ ] old: archived one [go]\n")
        r, st = self.run_pace(self.wk(20, 0.5))
        self.assertEqual((r, self.pasted), ([], []))
        self.assertNotIn("spare_info", st)
        for f in ("night.md", "backlog.md"):
            (self.mgr / f).unlink()
        self.assertEqual(self.run_pace(self.wk(20, 0.5))[0], [])
        self.run_pace(self.wk(72, 0.5))                              # the "slow down" warning does not depend on it
        self.assertEqual(len(self.pasted), 1)

    def test_only_approved_items_are_named(self):
        (self.mgr / "night.md").write_text("- [ ] write the plan  (added 2026-12-22 by andy)\n\n## Done\n")
        (self.mgr / "backlog.md").write_text("- [ ] alpha: not approved\n- [ ] alpha: approved one [go] (added 12-22)\n")
        self.run_pace(self.wk(35, 0.5))
        self.assertTrue(self.pasted[0].endswith(" Approved and open: night.md: write the plan  (added 2026-12-22 by andy); backlog.md: alpha: approved one (added 12-22)."), self.pasted[0])
        for word in ("not approved", "audit"):
            self.assertNotIn(word, self.pasted[0])

    def test_long_items_and_long_lists_are_shortened(self):
        (self.mgr / "backlog.md").write_text("".join(f"- [ ] alpha: {i} {'x' * 80} [go]\n" for i in range(7)))
        self.run_pace(self.wk(35, 0.5))
        self.assertIn("backlog.md: alpha: 0 " + "x" * 60 + "…; ", self.pasted[0])
        self.assertTrue(self.pasted[0].endswith("; and 2 more."))
        self.assertNotIn("alpha: 5", self.pasted[0])

    def test_spare_jump(self):
        resets = NOW + 0.5 * 7 * 86400
        def at(used, t):
            return {"at": t - 60, "seven_day": {"used_percentage": used, "resets_at": resets}, "five_hour": {"used_percentage": 10, "resets_at": t + 200 * 60}}
        _, st = self.run_pace(at(35, NOW))                           # spare 15 -> first nudge
        self.assertEqual(len(self.pasted), 1)
        t = NOW + 10 * 60
        st.pop("seen")                                               # pace never trusts a lower used% in the same window; a real jump comes from a window rolling over
        self.run_pace(at(30, t), st, now=t)                         # spare ~20: +5 over the last nudge
        self.assertEqual(len(self.pasted), 1)
        t += 10 * 60
        st.pop("seen")
        self.run_pace(at(26, t), st, now=t)                          # spare ~24: only +4 over the nudge at 20
        self.assertEqual(self.pasted, [])

    def test_reset_changed(self):
        _, st = self.run_pace(self.wk(35, 0.5))
        self.assertEqual(len(self.pasted), 1)
        t = NOW + 10 * 60
        data = {"at": t - 60, "seven_day": {"used_percentage": 35, "resets_at": NOW + 4 * 86400}, "five_hour": {"used_percentage": 10, "resets_at": t + 200 * 60}}
        self.run_pace(data, st, now=t)                               # a new week: nudge even without a jump
        self.assertEqual(len(self.pasted), 1)
        self.run_pace(data, st, now=t + 60)                          # same again: quiet
        self.assertEqual(self.pasted, [])

    def test_week_over(self):
        _, st = self.run_pace(self.wk(72, 0.5))                      # line 50
        self.assertEqual(len(self.pasted), 1)
        self.assertIn("[pace] week: 72% used, line 50%", self.pasted[0])
        self.assertEqual(len(self.said), 1)
        self.assertTrue(self.said[0].startswith("Usage this week: 72% used"))
        self.assertIn("small fixes and docs", self.said[0])

    def test_week_message_once_per_day(self):
        _, st = self.run_pace(self.wk(72, 0.5))
        self.run_pace(self.wk(73, 0.5), st)
        self.assertEqual((self.pasted, self.said), ([], []))
        self.run_pace(self.wk(80, 0.5, t=NOW + 24 * H), st, now=NOW + 24 * H)
        self.assertEqual((len(self.pasted), len(self.said)), (1, 1))

    def test_a_failed_say_is_retried_at_the_next_run_without_pasting_again(self):
        def bad(_):
            raise RuntimeError("exit 1")
        self.pasted, self.out = [], []
        st = {}
        with mock.patch.object(hb, "listen_log", lambda m: self.out.append("LOG " + m)):
            hb.pace_run(now=NOW, rl=self.wk(72, 0.5), state=st, paste=lambda t: self.pasted.append(t) or True, say=bad, out=lambda s: None)
        self.assertEqual(len(self.pasted), 1)
        self.assertNotIn("week_said", st)
        self.assertTrue(any("say failed" in o for o in self.out))
        _, st = self.run_pace(self.wk(72, 0.5), st)
        self.assertEqual((self.pasted, len(self.said)), ([], 1))                     # said now, not pasted twice
        self.run_pace(self.wk(72, 0.5), st)
        self.assertEqual(self.said, [])

    def test_dashbeam_say_with_a_bad_exit_raises(self):
        with mock.patch.object(hb.subprocess, "run", return_value=mock.Mock(returncode=1, stderr="no", stdout="")):
            with self.assertRaises(RuntimeError):
                hb.pace_say_default("x")

    def test_shift_stop_rule(self):
        with mock.patch.object(hb, "rate_limits", return_value=self.wk(40, 0.5, five=(85, 60), t=time.time())):
            self.assertFalse(hb.usage_over())                        # 85% of the window no longer stops
        with mock.patch.object(hb, "rate_limits", return_value=self.wk(40, 0.5, five=(95, 60), t=time.time())):
            self.assertTrue(hb.usage_over())
        with mock.patch.object(hb, "rate_limits", return_value=self.wk(59, 0.5, five=(10, 60), t=time.time())):
            self.assertFalse(hb.usage_over())                        # 9 over the line
        with mock.patch.object(hb, "rate_limits", return_value=self.wk(61, 0.5, five=(10, 60), t=time.time())):
            self.assertTrue(hb.usage_over())                         # 10+ over
        with mock.patch.object(hb, "rate_limits", return_value=None):
            self.assertFalse(hb.usage_over())

    def test_stale(self):
        st = {}
        r, _ = self.run_pace(self.wk(99, 0.5, age=3 * H), st)
        self.assertEqual((r, self.pasted, self.said), ([], [], []))
        self.assertEqual(self.run_pace(None)[0], [])

    def test_dry(self):
        with mock.patch.object(hb, "manager_pane", side_effect=AssertionError("no pane in a dry run")):
            r = hb.pace_run(dry=True, now=NOW, rl=self.wk(20, 0.5), state={}, say=self.fail, out=lambda s: None)
        self.assertEqual(len(r), 1)

    def test_units(self):
        u = hb.pace_units()
        self.assertIn("OnCalendar=*:00,15,30,45:00", u["hyperbeam-pace.timer"])
        self.assertIn(" pace\n", u["hyperbeam-pace.service"])

    def test_trusts_higher_seen_value(self):
        st = {}
        self.run_pace(self.wk(40, 0.5), st=st)
        r, st = self.run_pace(self.wk(30, 0.5), st=st)               # a stale writer's lower value, same window
        self.assertEqual(st["seen"]["seven_day"][1], 40)
        r, st = self.run_pace(self.wk(5, 0.5, t=NOW + 8 * 86400), st=st, now=NOW + 8 * 86400)   # a new window: the low value stands
        self.assertEqual(st["seen"]["seven_day"][1], 5)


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
