# hyperbeam, part 'shift': the manager's own shifts (afternoon, night; decision 2026-12-04-manager-shifts): the night list (~/manager/night.md + planbeam tickets labelled
# `night`; mycue's with manager_chat "mycue"), `hyperbeam shift|night start|stop|status`, the systemd user timers, and manager-state.json (read by dashbeam; mycue does not read it). Pastes with listen's code. No imports of its own.
SHIFTS = ("afternoon", "night")
SHIFT_RETRY = 30            # seconds between paste tries while the manager is busy
SHIFT_WAIT = 15 * 60        # how long a start/stop paste waits for an idle manager
SHIFT_USAGE_EVERY = 300     # listen checks five_hour usage this often while a shift runs
NIGHT_LABEL = "night"
SHIFT_PROMPTS = {
    ("afternoon", "start"): "[shift] Afternoon shift started ({w}). Follow the Afternoon shift section of your role: prepare the night list so it needs no decisions "
                            "(proposals, designs, research, questions in Talk). Andy is winding down: don't wait on him.",
    ("afternoon", "stop"): "[shift] Afternoon shift over ({why}): finish the current step, then do the night prep: send the one Talk question \"Tonight's list\" (`dashbeam say --ask`) "
                           "(what you need for each night item, with the default you'll use if he doesn't answer). Then idle.",
    ("night", "start"): "[shift] Night shift started ({w}). Follow the Night shift section of your role. Andy is asleep: never ask, skip what has no answer.",
    ("night", "stop"): "[shift] Night shift over ({why}): finish the current step, start nothing new, send the morning report in Talk. Then idle.",
}


def night_file():
    return Path.home() / "manager" / "night.md"


def parse_night(text):
    """night.md -> (open [str], done [str]): the `- [ ] ` items above `## Done`, and every list item under it (text without the checkbox)."""
    open_, done, in_done = [], [], False
    for l in text.splitlines():
        if l.strip().lower() == "## done":
            in_done = True
        elif in_done and l.startswith("- ["):
            done.append(l[6:].strip() if l[3:6] in ("x] ", " ] ", "X] ") else l[2:].strip())
        elif not in_done and l.startswith("- [ ] "):           # exactly what night_done numbers: a ticked or link line above Done is not an open item
            open_.append(l[6:].strip())
    return open_, done


def night_write(f, lines):
    """Replace the night list in one step (a reader never sees half a file)."""
    tmp = f.with_name(f.name + ".tmp")
    tmp.write_text("\n".join(lines) + "\n")
    os.replace(tmp, f)


def night_locked(f, fn):
    """fn() with an exclusive lock on the list's folder: `night add` (the user) and `night done` (the manager) may run together."""
    f.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(f.parent, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        return fn()
    finally:
        os.close(fd)


def night_add(text, by="andy", today=None, f=None):
    """Append `- [ ] text  (added DATE by BY)` after the last open item (before `## Done`). -> the line."""
    f = Path(f or night_file())
    return night_locked(f, lambda: _night_add(f, text, by, today))


def _night_add(f, text, by, today):
    line = f"- [ ] {' '.join(text.split())}  (added {today or time.strftime('%F')} by {by})"
    lines = f.read_text().splitlines() if f.exists() else ["# Night list", "", "## Done"]
    if not any(l.strip().lower() == "## done" for l in lines):
        lines += ["", "## Done"]
    d = next(i for i, l in enumerate(lines) if l.strip().lower() == "## done")
    last = max([i for i, l in enumerate(lines[:d]) if l.startswith("- [")], default=None)
    at = last + 1 if last is not None else d
    lines[at:at] = [line] if last is not None else [line, ""]
    night_write(f, lines)
    return line


def night_done(n, result, today=None, f=None):
    """Move open item number n (1-based) to `## Done` as `- [x] text — done DATE: result`. -> the new line, or None if there is no such item."""
    f = Path(f or night_file())
    return night_locked(f, lambda: _night_done(f, n, result, today))


def _night_done(f, n, result, today):
    try:
        lines = f.read_text().splitlines()
    except OSError:                                         # no list yet: no such item
        return None
    d = next((i for i, l in enumerate(lines) if l.strip().lower() == "## done"), len(lines))
    items = [i for i, l in enumerate(lines[:d]) if l.startswith("- [ ] ")]
    if not 1 <= n <= len(items):
        return None
    i = items[n - 1]
    new = f"- [x] {lines[i][6:].strip()} — done {today or time.strftime('%F')}: {' '.join(result.split())}"
    del lines[i]
    if d == len(lines) + 1:
        lines += ["", "## Done"]
    d = next(i for i, l in enumerate(lines) if l.strip().lower() == "## done")
    lines.insert(d + 1, new)
    night_write(f, lines)
    return new


def vikunja_send(cfg, method, path, body):
    req = urllib.request.Request(cfg["url"].rstrip("/") + "/api/v1" + path, data=json.dumps(body).encode(), method=method,
                                 headers={"Authorization": "Bearer " + cfg["token"], "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.loads(r.read())


def night_tickets(get=vikunja_get, send=vikunja_send):
    """Open planbeam tasks labelled `night` in the listen_projects (Life, Plans) -> [{id, title, project}]. Creates the label if it is missing.
    With manager_chat "mycue": the same from mycue's GET /api/tasks?label=night (open tickets only)."""
    if listen_chat() == "mycue":
        wanted = [str(x).lower() for x in cfg_get("listen_projects")]
        return [{"id": t["id"], "title": t.get("title", ""), "project": t.get("project") or ""}
                for t in mycue_api("/api/tasks?label=" + NIGHT_LABEL) if str(t.get("project", "")).lower() in wanted and NIGHT_LABEL in t.get("labels", [])
                and t.get("bucket") != "Done"]
    cfg = tomllib.loads(Path(os.environ.get("PLANBEAM_CONFIG") or Path.home() / ".config/planbeam/config.toml").read_text())
    if not any(str(l.get("title", "")).lower() == NIGHT_LABEL for l in get(cfg, "/labels", {"per_page": 200}) or []):
        send(cfg, "PUT", "/labels", {"title": NIGHT_LABEL, "description": "for the manager's night shift"})
    wanted = [str(x).lower() for x in cfg_get("listen_projects")]
    out = []
    for pr in get(cfg, "/projects", {"per_page": 100}):
        if pr["title"].lower() in wanted or str(pr["id"]) in wanted:
            for t in get(cfg, f"/projects/{pr['id']}/tasks", {"per_page": 200}) or []:
                if not t.get("done") and any(str(l.get("title", "")).lower() == NIGHT_LABEL for l in t.get("labels") or []):
                    out.append({"id": t["id"], "title": t.get("title", ""), "project": pr["title"]})
    return out


def shift_window(name):
    """(start "HH:MM", end "HH:MM") from config `shift_afternoon` / `shift_night` ("12:30-17:30")."""
    v = cfg_get(f"shift_{name}")
    if not re.fullmatch(r"\s*\d\d:\d\d\s*-\s*\d\d:\d\d\s*", v):
        v = DEFAULTS[f"shift_{name}"]
    s, _, e = v.partition("-")
    return s.strip(), e.strip()


def hm(s):
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def in_window(name, t):
    """Is the time t (struct_time or "HH:MM") inside the shift's window (start inclusive, end exclusive; a window may wrap midnight)?"""
    s, e = map(hm, shift_window(name))
    x = hm(t) if isinstance(t, str) else t.tm_hour * 60 + t.tm_min
    return s <= x < e if s <= e else x >= s or x < e


def shift_dir():
    return DATA_DIR / "night"


def shift_records(days=2, now=None):
    """[(file, record)] of the last `days` days' shift files (oldest first). A record: {shift, started, until, why, stopped, stop_why, pasted}."""
    now = now or time.time()
    out = []
    for k in range(days - 1, -1, -1):
        f = shift_dir() / (time.strftime("%F", time.localtime(now - k * 86400)) + ".json")
        try:
            out += [(f, r) for r in json.loads(f.read_text())]
        except (OSError, ValueError):
            pass
    return out


def shift_end_time(rec):
    """The timestamp of the first `until` (HH:MM) after the record's start, plus an hour of slack (the stop timer and the usage stop come at `until`)."""
    try:
        h, m = (int(x) for x in rec["until"].split(":"))
        t = time.localtime(rec["started"])
        end = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, h, m, 0, 0, 0, -1))
        if end <= rec["started"]:
            end += 86400
        return end + 3600
    except (KeyError, ValueError, AttributeError):
        return rec.get("started", 0) + 86400


def shift_running(now=None):
    """The record of the shift that is running (started, not stopped, its end time not long past), or None. A stop timer that never fired (laptop asleep) must not block the next start."""
    now = now or time.time()
    run_ = [r for _, r in shift_records(now=now) if not r.get("stopped") and now < shift_end_time(r)]
    return run_[-1] if run_ else None


def shift_record_save(rec):
    """Write rec into the file of its start date (matched by `started`)."""
    shift_dir().mkdir(parents=True, exist_ok=True)
    f = shift_dir() / (time.strftime("%F", time.localtime(rec["started"])) + ".json")
    try:
        rows = json.loads(f.read_text())
    except (OSError, ValueError):
        rows = []
    rows = [r for r in rows if r.get("started") != rec["started"]] + [rec]
    tmp = f.with_suffix(".new")
    tmp.write_text(json.dumps(rows, indent=1))
    tmp.replace(f)


def shift_message(name, kind, why=""):
    s, e = shift_window(name)
    msg = SHIFT_PROMPTS[(name, kind)].format(w=f"until {e}", why=why or e)
    if listen_chat() == "mycue":
        msg = msg.replace("`dashbeam say", "`mycue say")
    if kind == "start":
        try:
            items, _ = parse_night(night_file().read_text())
        except OSError:
            items = []
        try:
            tickets = night_tickets()
        except Exception as ex:
            tickets, msg = [], msg + f"\n({'mycue' if listen_chat() == 'mycue' else 'planbeam'} not read: {ex})"
        msg += f"\nNight list: {len(items)} open in ~/manager/night.md" + "".join(f"\n  {i + 1}. {t}" for i, t in enumerate(items))
        where = (lambda t: f"{t['project']}, `mycue task show {t['id']}`") if listen_chat() == "mycue" else (lambda t: f"{t['project']}, {LISTEN_WEB}/tasks/{t['id']}")
        msg += f"\nTickets labelled night: {len(tickets)}" + "".join(f"\n  #{t['id']} {t['title']} ({where(t)})" for t in tickets)
        msg += "\nMark night.md items done with `hyperbeam night done N RESULT`."
    full = tmp_warning()
    if full:
        msg += "\n" + full
    return msg


def manager_busy(pane=None):
    """The main manager pane's Claude is working ('esc to interrupt' on screen): the check listen uses."""
    pane = pane or manager_pane()
    if not pane or not claude_in_pane(pane):
        return False
    return status_line_working(tmux("capture-pane", "-p", "-e", "-t", pane, check=False).stdout)


def shift_paste(msg, wait=SHIFT_WAIT, say=print):
    """Paste into the main manager pane when it is idle with an empty box, retrying every 30 s up to `wait` seconds. -> the pane, or None."""
    end = time.time() + wait
    while True:
        pane = manager_pane()
        if pane and pane_ready(pane):
            paste_to(pane, msg)
            return pane
        if time.time() >= end:
            return None
        say(f"shift: the manager is {'busy or typing' if pane else 'not running'}; retrying in {SHIFT_RETRY} s")
        time.sleep(SHIFT_RETRY)


def shift_start(name, now_=False, why="", dry_run=False, say=print, wait=SHIFT_WAIT, t=None):
    t = t or time.time()
    if not now_ and not in_window(name, time.localtime(t)):
        s, e = shift_window(name)
        say(f"shift: the {name} shift runs {s}-{e}; not now (use --now to start it anyway)")
        if not dry_run:
            return 1
    run_ = shift_running(t)
    if run_ and not dry_run:
        say(f"shift: the {run_['shift']} shift is already running (since {time.strftime('%H:%M', time.localtime(run_['started']))})")
        return 1
    msg = shift_message(name, "start")
    if dry_run:
        say(msg)
        return 0
    rec = {"shift": name, "started": t, "until": shift_window(name)[1], "why": why or ("--now" if now_ else "timer"), "stopped": None, "stop_why": None, "pasted": None}
    shift_record_save(rec)
    manager_state_write()
    pane = shift_paste(msg, wait, say)
    rec["pasted"] = time.time() if pane else None
    if not pane:
        rec.update(stopped=time.time(), stop_why="the manager never became idle")
    shift_record_save(rec)
    manager_state_write()
    say(f"shift: {name} shift started, pasted into {pane}" if pane else f"shift: {name} shift not started: the manager was busy or missing for {wait // 60} min")
    return 0 if pane else 1


def shift_stop(name=None, why="", dry_run=False, say=print, wait=SHIFT_WAIT):
    rec = shift_running()
    name = name or (rec or {}).get("shift") or "night"
    msg = shift_message(name, "stop", why)
    if dry_run:
        say(msg)
        return 0
    if not rec or rec["shift"] != name:
        say(f"shift: no {name} shift running")
        return 0
    rec.update(stopped=time.time(), stop_why=why or "asked", stop_pasted=None)
    shift_record_save(rec)
    manager_state_write()
    pane = shift_paste(msg, wait, say)
    if pane:
        rec["stop_pasted"] = time.time()
        shift_record_save(rec)
    line = f"shift: {name} shift stopped ({rec['stop_why']})" + (f", pasted into {pane}" if pane else ", but the stop message was not pasted (manager busy); listen retries it")
    say(line)
    listen_log(line)
    return 0


def shift_stop_retry(say=lambda *_: None):
    """Called by listen: a stopped shift whose stop message never landed (stop_pasted is null, and the stop command's own waiting is over) gets one more paste try (no waiting). -> True if one was pasted."""
    for _, rec in shift_records():
        if rec.get("stopped") and "stop_pasted" in rec and not rec["stop_pasted"] and time.time() - rec["stopped"] > SHIFT_WAIT:
            pane = shift_paste(shift_message(rec["shift"], "stop", rec.get("stop_why") or ""), 0, say)
            if pane:
                rec["stop_pasted"] = time.time()
                shift_record_save(rec)
                listen_log(f"shift: the {rec['shift']} stop message pasted on retry into {pane}")
                return True
    return False


def usage_over(limit=None):
    """The 5-hour window is at `limit` (shift_stop_usage, 95: about to block) or the week is over its line by 10+ points."""
    rl = rate_limits()
    p = ((rl or {}).get("five_hour") or {}).get("used_percentage")
    return (p is not None and p >= (limit if limit is not None else cfg_get("shift_stop_usage"))) or pace_week_over(rl)


def shift_usage_check(spawn=None):
    """Called by listen every SHIFT_USAGE_EVERY seconds: a running shift at five_hour >= shift_stop_usage (95) or with the week 10+ points over its line is stopped by a detached `hyperbeam shift stop`
    (it waits for an idle pane; listen goes on polling). -> True if a stop was started."""
    rec = shift_running()
    if not rec or not usage_over():
        return False
    (spawn or (lambda argv: subprocess.Popen(argv, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)))(
        [str(HERE / "hyperbeam"), "shift", "stop", rec["shift"], "--why", "usage"])
    return True


def next_shift(t=None, skip=None):
    """{"name", "start": "HH:MM"} of the next shift to start after t (the running one left out)."""
    lt = time.localtime(t or time.time())
    x = lt.tm_hour * 60 + lt.tm_min
    best = None
    for n in SHIFTS:
        if n == skip:
            continue
        s = shift_window(n)[0]
        d = (hm(s) - x) % 1440 or 1440
        if best is None or d < best[0]:
            best = (d, {"name": n, "start": s})
    return best[1] if best else None


def manager_state_dict(busy=None, t=None):
    """The dict of manager-state.json (see shift part header and decision 2026-12-04-manager-shifts)."""
    t = t or time.time()
    rec = shift_running(t)
    try:
        busy = manager_busy() if busy is None else busy
    except Exception:
        busy = False
    delivered = listen_load().get("delivered_at") or 0
    source = None
    if busy:
        source = "shift" if rec and (rec.get("pasted") or rec["started"]) >= delivered else "andy"
    return {"at": t, "shift": rec["shift"] if rec else None, "shift_until": rec["until"] if rec else None, "busy": bool(busy), "source": source,
            "next_shift": next_shift(t, rec["shift"] if rec else None),
            "compactions_today": (lambda d: d["n"] if d.get("date") == time.strftime("%F", time.localtime(t)) else 0)(listen_load().get("compact_day") or {})}


def manager_state_write(**kw):
    try:
        d = manager_state_dict(**kw)
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        f = DATA_DIR / "manager-state.json"
        tmp = f.with_name("manager-state.json.new")
        tmp.write_text(json.dumps(d))
        tmp.replace(f)
        return d
    except Exception as e:
        listen_log(f"manager-state: {e}")
        return None


def shift_status(say=print):
    rec = shift_running()
    if rec:
        say(f"{rec['shift']} shift running since {time.strftime('%H:%M', time.localtime(rec['started']))} (until {rec['until']}, {rec['why']})")
    else:
        last = [r for _, r in shift_records()]
        say("no shift running" + (f"; last: {last[-1]['shift']} {time.strftime('%a %H:%M', time.localtime(last[-1]['started']))}-"
                                  f"{time.strftime('%H:%M', time.localtime(last[-1]['stopped']))} ({last[-1]['stop_why']})" if last and last[-1].get("stopped") else ""))
    nx = next_shift(skip=rec["shift"] if rec else None)
    say(f"next: {nx['name']} at {nx['start']}")
    try:
        items, done = parse_night(night_file().read_text())
    except OSError:
        items, done = [], []
    since = time.strftime("%F", time.localtime((rec or {}).get("started") or time.time()))
    tonight = [d for d in done if (m := re.search(r"done (\d{4}-\d\d-\d\d)", d)) and m.group(1) >= since]
    say(f"night list: {len(items)} open, {len(tonight)} done since {since}")
    for i, x in enumerate(items, 1):
        say(f"  {i}. {x}")
    try:
        tk = night_tickets()
        say(f"tickets labelled night: {len(tk)}" + "".join(f"\n  #{x['id']} {x['title']} ({x['project']})" for x in tk))
    except Exception as e:
        say(f"tickets labelled night: not read ({e})")
    return 0


def shift_units():
    """{unit file name: text}: a oneshot service + timer per shift start and stop (Persistent=false: a missed shift is skipped)."""
    out = {}
    for n in SHIFTS:
        for kind, at in zip(("start", "stop"), shift_window(n)):
            u = f"hyperbeam-{n}-{kind}"
            out[u + ".service"] = (f"[Unit]\nDescription=hyperbeam: {kind} the manager's {n} shift\n\n[Service]\nType=oneshot\nTimeoutStartSec=20min\n"
                                   f"ExecStart={HERE / 'hyperbeam'} shift {kind} {n} --why {'timer' if kind == 'start' else at}\n")
            out[u + ".timer"] = f"[Unit]\nDescription=hyperbeam: {kind} the {n} shift at {at}\n\n[Timer]\nOnCalendar=*-*-* {at}:00\nPersistent=false\n\n[Install]\nWantedBy=timers.target\n"
    return out


def shift_install(enable=True, say=print):
    """Write the units (rewritten when the times change), daemon-reload, enable --now the four timers."""
    d = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd" / "user"
    d.mkdir(parents=True, exist_ok=True)
    for f, text in shift_units().items():
        if not (d / f).exists() or (d / f).read_text() != text:
            (d / f).write_text(text)
    timers = [f for f in shift_units() if f.endswith(".timer")]
    if os.environ.get("HB_TMUX_SOCKET") or not shutil.which("systemctl"):
        say("shift: units written to " + str(d))
        return 0
    subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True)
    if enable:
        r = subprocess.run(["systemctl", "--user", "enable", "--now", *timers], capture_output=True, text=True)
        say("shift: timers " + ("enabled: " + ", ".join(timers) if r.returncode == 0 else f"not enabled ({r.stderr.strip()})"))
    return 0


def cmd_shift(a):
    """hyperbeam shift start|stop|status|install [afternoon|night] [--now] [--why TEXT] [--dry-run]."""
    if a.action == "install":
        return shift_install()
    if a.action == "status":
        return shift_status()
    if not a.name:
        if a.action == "stop":
            return shift_stop(why=a.why, dry_run=a.dry_run)
        print("shift: which shift? afternoon or night")
        return 2
    if a.action == "start":
        return shift_start(a.name, a.now, a.why, a.dry_run)
    return shift_stop(a.name, a.why, a.dry_run)


def cmd_night(a):
    """hyperbeam night add TEXT [--by andy|manager] | done N RESULT | list | start [--now] | stop | status."""
    if a.action == "add":
        if not a.text:
            print("night add: what? (hyperbeam night add buy a new filter)")
            return 2
        print(night_add(" ".join(a.text), a.by))
        return 0
    if a.action == "done":
        if len(a.text) < 2 or not (a.text[0].isascii() and a.text[0].isdigit()):
            print("night done: N RESULT (N from `hyperbeam night list`)")
            return 2
        r = night_done(int(a.text[0]), " ".join(a.text[1:]))
        print(r or f"night done: no open item {a.text[0]}")
        return 0 if r else 1
    if a.action == "list":
        try:
            items, _ = parse_night(night_file().read_text())
        except OSError:
            items = []
        for i, x in enumerate(items, 1):
            print(f"{i}. {x}")
        return 0
    if a.action == "start":
        return shift_start("night", a.now, a.why, a.dry_run)
    if a.action == "stop":
        return shift_stop("night", a.why, a.dry_run)
    return shift_status()
