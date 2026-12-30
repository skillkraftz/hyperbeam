"""The manager's shifts: the night list (parse, add, done), the shift windows and --now, the stop on usage >= 85, manager-state.json, the timer units, the role sections.
Pastes are mocked (listen's tests cover the paste itself). Runs in the lab: `hyperbeam hyperbeam test`."""
import io
import json
import types
from contextlib import redirect_stdout
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from common import hb, HERE

NIGHT = """# Night list

- [ ] Screenshot crawler for web projects.  (added 2026-12-04 by andy)

## Done
"""


def lt(hhmm):
    """A local time today at HH:MM, as epoch."""
    h, m = map(int, hhmm.split(":"))
    t = time.localtime()
    return time.mktime((t.tm_year, t.tm_mon, t.tm_mday, h, m, 0, 0, 0, -1))


class Shift(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        (self.d / "manager").mkdir()
        self.night = self.d / "manager" / "night.md"
        self.night.write_text(NIGHT)
        self.env = mock.patch.dict(os.environ, {"HOME": str(self.d), "XDG_CONFIG_HOME": str(self.d / "cfg"), "HB_TMUX_SOCKET": "hbshift-none"})
        self.env.start()
        self.patches = [mock.patch.object(hb, "DATA_DIR", self.d / "data"), mock.patch.object(hb, "night_tickets", return_value=[{"id": 40, "title": "Re-audit dashbeam", "project": "Life"}]),
                        mock.patch.object(hb, "load_cfg", return_value={}), mock.patch.object(hb, "manager_busy", return_value=False)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.env.stop()

    def test_night_list(self):
        hb.night_add("re-run   the inventory", "manager", today="2026-12-05")
        hb.night_add("second", today="2026-12-05")
        text = self.night.read_text()
        self.assertIn("- [ ] re-run the inventory  (added 2026-12-05 by manager)\n- [ ] second  (added 2026-12-05 by andy)\n\n## Done", text)
        items, done = hb.parse_night(text)
        self.assertEqual(len(items), 3)
        self.assertEqual(done, [])
        self.assertTrue(items[0].startswith("Screenshot crawler"))
        line = hb.night_done(2, "inventory updated, 3 items low", today="2026-12-06")
        self.assertEqual(line, "- [x] re-run the inventory  (added 2026-12-05 by manager) — done 2026-12-06: inventory updated, 3 items low")
        items, done = hb.parse_night(self.night.read_text())
        self.assertEqual([i[:6] for i in items], ["Screen", "second"])
        self.assertEqual(len(done), 1)
        self.assertIsNone(hb.night_done(9, "x"))
        # a missing file is created with a Done section
        self.night.unlink()
        hb.night_add("first", today="2026-12-05")
        self.assertEqual(hb.parse_night(self.night.read_text()), (["first  (added 2026-12-05 by andy)"], []))

    def test_night_numbers_match_and_odd_files(self):
        # `list` and `done N` count the same lines: a ticked or link line above Done is not an open item
        self.night.write_text("# Night\n\n- [x] old tick\n- [a link](http://x) about things\n- [ ] one\n- [ ] two\n\n## Done\n- [x] earlier\n")
        items, done = hb.parse_night(self.night.read_text())
        self.assertEqual(items, ["one", "two"])
        self.assertEqual(done, ["earlier"])
        self.assertIn("- [x] two — done", hb.night_done(2, "ok", today="2026-12-06"))
        self.assertEqual(hb.parse_night(self.night.read_text())[0], ["one"])
        self.assertFalse(self.night.with_name("night.md.tmp").exists())
        self.night.unlink()
        self.assertIsNone(hb.night_done(1, "x"))             # no list at all: no crash
        self.assertFalse(self.night.exists())
        a = types.SimpleNamespace(action="done", text=["\u00b2", "x"])
        with redirect_stdout(io.StringIO()):
            self.assertEqual(hb.cmd_night(a), 2)             # a digit int() cannot read

    def test_windows(self):
        self.assertTrue(hb.in_window("night", "02:00"))
        self.assertTrue(hb.in_window("night", "05:59"))
        self.assertFalse(hb.in_window("night", "06:00"))
        self.assertFalse(hb.in_window("night", "23:00"))
        self.assertFalse(hb.in_window("night", "01:59"))
        self.assertTrue(hb.in_window("afternoon", "12:30"))
        self.assertFalse(hb.in_window("afternoon", "17:30"))
        with mock.patch.object(hb, "load_cfg", return_value={"shift_night": "23:00-03:00"}):
            self.assertTrue(hb.in_window("night", "00:30"))      # a window over midnight
            self.assertFalse(hb.in_window("night", "03:00"))
        with mock.patch.object(hb, "load_cfg", return_value={"shift_night": "bogus"}):
            self.assertEqual(hb.shift_window("night"), ("02:00", "06:00"))

    def test_start_refuses_outside_unless_now(self):
        out, pasted = [], []
        with mock.patch.object(hb, "shift_paste", side_effect=lambda m, w, s: pasted.append(m) or "%1"):
            self.assertEqual(hb.shift_start("night", t=lt("23:00"), say=out.append), 1)
            self.assertIn("not now (use --now", out[-1])
            self.assertEqual(pasted, [])
            self.assertEqual(hb.shift_start("night", now_=True, t=lt("23:00"), say=out.append), 0)
        self.assertTrue(pasted[0].startswith("[shift] Night shift started (until 06:00). Follow the Night shift section"))
        self.assertIn("1. Screenshot crawler", pasted[0])
        self.assertIn("#40 Re-audit dashbeam", pasted[0])
        rec = hb.shift_running()
        self.assertEqual((rec["shift"], rec["why"], rec["until"]), ("night", "--now", "06:00"))
        f = self.d / "data" / "night" / (time.strftime("%F", time.localtime(lt("23:00"))) + ".json")
        self.assertTrue(f.exists())
        st = json.loads((self.d / "data" / "manager-state.json").read_text())
        self.assertEqual((st["shift"], st["shift_until"], st["busy"], st["source"]), ("night", "06:00", False, None))
        self.assertEqual(st["next_shift"]["name"], "afternoon")
        # a second start while one runs is refused
        with mock.patch.object(hb, "shift_paste", return_value="%1"):
            self.assertEqual(hb.shift_start("night", now_=True, say=out.append), 1)
            hb.shift_stop("night", why="06:00", say=out.append)
        self.assertIsNone(hb.shift_running())
        self.assertEqual(json.loads(f.read_text())[-1]["stop_why"], "06:00")

    def test_a_shift_whose_end_has_long_passed_is_not_running(self):
        t0 = lt("02:00")
        hb.shift_record_save({"shift": "night", "started": t0, "until": "06:00", "why": "timer", "stopped": None, "stop_why": None, "pasted": t0})
        self.assertEqual(hb.shift_running(now=lt("05:00"))["shift"], "night")
        self.assertEqual(hb.shift_running(now=lt("06:30"))["shift"], "night")      # the stop timer is a little late: still running
        self.assertIsNone(hb.shift_running(now=lt("08:00")))                      # the timer never fired: the next start is not blocked

    def test_busy_manager_gives_up(self):
        out = []
        with mock.patch.object(hb, "manager_pane", return_value="%1"), mock.patch.object(hb, "pane_ready", return_value=False), mock.patch.object(hb.time, "sleep"):
            self.assertEqual(hb.shift_start("afternoon", now_=True, say=out.append, wait=0), 1)
        self.assertIsNone(hb.shift_running())
        self.assertIn("not started", out[-1])

    def test_stop_that_did_not_land_is_recorded_and_retried(self):
        with mock.patch.object(hb, "shift_paste", return_value="%1"):
            hb.shift_start("night", now_=True, say=lambda *_: None)
        with mock.patch.object(hb, "shift_paste", return_value=None):
            hb.shift_stop("night", why="usage 85%", say=lambda *_: None)
        rec = hb.shift_records()[-1][1]
        self.assertIn("stop_pasted", rec)
        self.assertIsNone(rec["stop_pasted"])
        self.assertIn("not pasted", (self.d / "data" / "listen.log").read_text())
        with mock.patch.object(hb, "shift_paste", return_value=None) as p:
            self.assertFalse(hb.shift_stop_retry())            # the stop command may still be waiting itself
            self.assertEqual(p.call_count, 0)
        rec["stopped"] -= hb.SHIFT_WAIT + 5
        hb.shift_record_save(rec)
        with mock.patch.object(hb, "shift_paste", return_value=None):
            self.assertFalse(hb.shift_stop_retry())
        with mock.patch.object(hb, "shift_paste", return_value="%1") as p:
            self.assertTrue(hb.shift_stop_retry())
            self.assertIn("night shift over", p.call_args[0][0].lower())
        self.assertTrue(hb.shift_records()[-1][1]["stop_pasted"])
        with mock.patch.object(hb, "shift_paste", return_value="%1") as p:
            self.assertFalse(hb.shift_stop_retry())            # landed: done
            self.assertEqual(p.call_count, 0)

    def test_usage_stop(self):
        spawned = []
        with mock.patch.object(hb, "shift_paste", return_value="%1"):
            hb.shift_start("night", now_=True, say=lambda *_: None)
        with mock.patch.object(hb, "rate_limits", return_value={"five_hour": {"used_percentage": 70}}):
            self.assertFalse(hb.shift_usage_check(spawned.append))
        with mock.patch.object(hb, "rate_limits", return_value={"five_hour": {"used_percentage": 85}}):
            self.assertFalse(hb.shift_usage_check(spawned.append))     # 85% of the window no longer stops
        with mock.patch.object(hb, "rate_limits", return_value={"five_hour": {"used_percentage": 95}}):
            self.assertTrue(hb.shift_usage_check(spawned.append))
        self.assertEqual(spawned[0][1:], ["shift", "stop", "night", "--why", "usage"])
        with mock.patch.object(hb, "shift_paste", return_value="%1"):
            hb.shift_stop("night", "usage", say=lambda *_: None)
        with mock.patch.object(hb, "rate_limits", return_value={"five_hour": {"used_percentage": 99}}):
            self.assertFalse(hb.shift_usage_check(spawned.append))     # nothing running

    def test_state_source(self):
        with mock.patch.object(hb, "shift_paste", return_value="%1"):
            hb.shift_start("afternoon", now_=True, say=lambda *_: None)
        self.assertEqual(hb.manager_state_dict(busy=True)["source"], "shift")
        st = hb.listen_load()
        st["delivered_at"] = time.time() + 1          # the listener pasted Andy's memo after the shift's prompt
        hb.listen_save(st)
        d = hb.manager_state_dict(busy=True)
        self.assertEqual((d["shift"], d["source"]), ("afternoon", "andy"))
        self.assertEqual(d["next_shift"], {"name": "night", "start": "02:00"})

    def test_dry_run_samples(self):
        out = []
        hb.shift_start("night", dry_run=True, t=lt("23:00"), say=out.append)
        hb.shift_stop("night", "06:00", dry_run=True, say=out.append)
        hb.shift_start("afternoon", now_=True, dry_run=True, say=out.append)
        hb.shift_stop("afternoon", "17:30", dry_run=True, say=out.append)
        print("\n" + "\n----\n".join(out))
        self.assertIsNone(hb.shift_running())                 # a dry run records nothing
        self.assertEqual(out[2], "[shift] Night shift over (06:00): finish the current step, start nothing new, send the morning report in Talk. Then idle.")
        self.assertIn("Tonight's list", out[-1])

    def test_units(self):
        u = hb.shift_units()
        self.assertEqual(sorted(u), sorted(f"hyperbeam-{n}-{k}.{x}" for n in ("afternoon", "night") for k in ("start", "stop") for x in ("service", "timer")))
        self.assertIn("OnCalendar=*-*-* 02:00:00\nPersistent=false", u["hyperbeam-night-start.timer"])
        self.assertIn("OnCalendar=*-*-* 17:30:00", u["hyperbeam-afternoon-stop.timer"])
        self.assertIn(f"ExecStart={hb.HERE / 'hyperbeam'} shift stop night --why 06:00", u["hyperbeam-night-stop.service"])
        hb.shift_install(say=lambda *_: None)
        self.assertTrue((self.d / "cfg" / "systemd" / "user" / "hyperbeam-night-start.timer").exists())

    def test_night_tickets_label(self):
        (self.d / "pb.toml").write_text('url = "http://x"\ntoken = "t"\n')
        sent = []

        def get(cfg, path, params=None):
            return {"/labels": [], "/projects": [{"id": 3, "title": "Life"}, {"id": 5, "title": "Other"}],
                    "/projects/3/tasks": [{"id": 1, "title": "a", "labels": [{"title": "night"}]}, {"id": 2, "title": "b", "labels": None},
                                          {"id": 4, "title": "c", "done": True, "labels": [{"title": "Night"}]}]}[path]
        self.patches[1].stop()
        try:
            with mock.patch.dict(os.environ, {"PLANBEAM_CONFIG": str(self.d / "pb.toml")}):
                self.assertEqual(hb.night_tickets(get, lambda c, m, p, b: sent.append((m, p, b["title"]))), [{"id": 1, "title": "a", "project": "Life"}])
        finally:
            self.patches[1].start()
        self.assertEqual(sent, [("PUT", "/labels", "night")])

    def test_night_tickets_mycue(self):
        import http.server, threading, json as _j
        seen = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.path)
                body = _j.dumps([{"id": 7, "title": "a", "project": "Life", "labels": ["night"], "bucket": "Inbox"},
                                 {"id": 8, "title": "b", "project": "Other", "labels": ["night"], "bucket": "Inbox"},
                                 {"id": 9, "title": "c", "project": "Plans", "labels": ["night"], "bucket": "Done"}]).encode()
                self.send_response(200); self.end_headers(); self.wfile.write(body)

            def log_message(self, *a):
                pass
        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.patches[1].stop()
        try:
            with mock.patch.dict(os.environ, {"HB_MYCUE_URL": f"http://127.0.0.1:{srv.server_port}", "PLANBEAM_CONFIG": "/nonexistent"}), \
                    mock.patch.object(hb, "listen_chat", return_value="mycue"):
                self.assertEqual(hb.night_tickets(), [{"id": 7, "title": "a", "project": "Life"}])
                self.assertEqual(seen, ["/api/tasks?label=night"])
                with mock.patch.object(hb, "night_file", return_value=Path("/nonexistent")):
                    msg = hb.shift_message("night", "start")
                self.assertIn("Tickets labelled night: 1", msg)
                self.assertIn("mycue task show 7", msg)
                self.assertNotIn("planbeam", msg)
        finally:
            srv.shutdown()
            self.patches[1].start()

    def test_night_tickets_dashbeam_untouched(self):
        (self.d / "pb.toml").write_text('url = "http://x"\ntoken = "t"\n')
        calls = []
        self.patches[1].stop()
        try:
            with mock.patch.dict(os.environ, {"PLANBEAM_CONFIG": str(self.d / "pb.toml"), "HB_MYCUE_URL": "http://127.0.0.1:1"}), \
                    mock.patch.object(hb, "listen_chat", return_value="dashbeam"), mock.patch.object(hb, "mycue_api", side_effect=AssertionError("mycue")):
                get = lambda cfg, path, params=None: calls.append(path) or {"/labels": [{"title": "night"}], "/projects": []}[path]
                self.assertEqual(hb.night_tickets(get, None), [])
        finally:
            self.patches[1].start()
        self.assertEqual(calls, ["/labels", "/projects"])

    def test_role_sections(self):
        role = (HERE / "manager" / "CLAUDE.md").read_text()
        for s in ("## Afternoon shift", "## Night shift", "## The night list", "Tonight's list", "Never at night"):
            self.assertIn(s, role)


if __name__ == "__main__":
    unittest.main()
