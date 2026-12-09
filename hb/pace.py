# hyperbeam, part 'pace': `hyperbeam pace [--dry|--install]`, run by a user timer every 15 min. Reads rate-limits.json (the status line's rate_limits): tells the manager pane when the
# 5-hour window will end with spare usage (pull work forward), and warns (manager pane + one dashbeam message a day) when the week is over budget. No imports of its own.
PACE_UNIT = "hyperbeam-pace"
PACE_STALE = 2 * 3600          # rate-limits.json older than this: do nothing
PACE_SPARE_BELOW = 60          # projected use at the reset below this = spare, at any time in the window
PACE_SPARE_LATE_WITHIN = 90 * 60   # ... and in the last 90 min, below PACE_SPARE_LATE_BELOW
PACE_SPARE_LATE_BELOW = 85
PACE_REPEAT = 45 * 60          # no second spare nudge sooner than this ...
PACE_REPEAT_RISE = 10          # ... unless usage rose by this many points since the last one
PACE_REPEAT_LEFT = 60 * 60     # ... or the window went under this many seconds left since the last one
PACE_AUDIT_DAYS = 3
PACE_WEEK_MARGIN = 10          # points over the straight-line weekly budget that still count as on budget


def pace_state_file():
    return DATA_DIR / "pace.json"


def pace_state():
    try:
        d = json.loads(pace_state_file().read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def pace_save(st):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    pace_state_file().write_text(json.dumps(st))


def pace_when(t):
    return time.strftime("%a %H:%M", time.localtime(t))


def pace_week(sd, now):
    """The week's numbers: {used, budget, resets, runs_out (time or None), over} or None when there is no live week window."""
    if not sd or not sd.get("resets_at") or sd["resets_at"] <= now:
        return None
    week = 7 * 86400
    used, resets = float(sd.get("used_percentage") or 0), sd["resets_at"]
    el = min(1.0, max(0.0, (now - (resets - week)) / week))
    budget = el * 100 + PACE_WEEK_MARGIN
    runs_out = None
    if used >= 100:
        runs_out = now
    elif el >= 0.05 and used > 0:      # earlier than ~8 h into the week a straight line says nothing
        t = now + (100 - used) / (used / (el * week))
        runs_out = t if t < resets else None
    return {"used": used, "budget": budget, "resets": resets, "runs_out": runs_out, "over": used > budget or runs_out is not None}


def pace_five(fh, now):
    """{used, left (s), projected, spare} for the 5-hour window, or None when there is none live."""
    if not fh or not fh.get("resets_at") or fh["resets_at"] <= now:
        return None
    left, win = fh["resets_at"] - now, 5 * 3600
    used = float(fh.get("used_percentage") or 0)
    el = max(win - left, 60)
    proj = used * win / el
    return {"used": used, "left": left, "projected": proj, "resets": fh["resets_at"], "spare": max(0, 100 - proj)}


def pace_trust_higher(rl, st):
    """Never act on a value lower than the one already seen for the same window (a stale writer): raise it to the highest seen. Remembers in st["seen"]. -> rl."""
    if not rl:
        return rl
    seen = st.setdefault("seen", {})
    rl = dict(rl)
    for k in ("five_hour", "seven_day"):
        w = rl.get(k)
        if not w or not w.get("resets_at"):
            continue
        w = dict(w)
        old = seen.get(k)
        if old and abs(old[0] - w["resets_at"]) < 60:
            w["used_percentage"] = max(w.get("used_percentage") or 0, old[1])
        seen[k] = [w["resets_at"], w.get("used_percentage") or 0]
        rl[k] = w
    return rl


def pace_decide(rl, now, st):
    """-> (stale, five, week, msgs) where msgs = [(kind, key, text)]: what to send now, given the state `st` (what was already sent). Nothing is changed."""
    if not rl or now - (rl.get("at") or 0) > PACE_STALE:
        return True, None, None, []
    five, week = pace_five(rl.get("five_hour"), now), pace_week(rl.get("seven_day"), now)
    msgs = []
    if week and week["over"]:
        run = f"at this rate it runs out ~{pace_when(week['runs_out'])}" if week["runs_out"] else f"above this week's budget of {round(week['budget'])}%"
        key = time.strftime("%F", time.localtime(now))
        msgs.append(("week", key, f"[pace] week: {round(week['used'])}% used, resets {pace_when(week['resets'])}, {run}. Slow down: no spare pulls; night shift only the top items."))
    elif pace_spare_wanted(five, st, now):
        un = pace_unaudited(now)
        aud = f"read-only audits of projects not audited in {PACE_AUDIT_DAYS}+ days ({', '.join(un)})" if un else f"nothing is overdue for an audit ({PACE_AUDIT_DAYS}+ days)"
        msgs.append(("spare", str(now),
                     f"[pace] 5-hour window: {round(five['used'])}% used, {round(five['left'] / 60)} min left, ~{round(five['spare'])}% spare (projected {round(five['projected'])}% at the reset). "
                     f"Pull: ~/manager/night.md open items first, then {aud}."))
    return False, five, week, msgs


def pace_unaudited(now, days=PACE_AUDIT_DAYS):
    """Names of the projects (manifests) with no worker report whose task mentions an audit in the last `days` days."""
    recent = set()
    for f in (DATA_DIR / "projects").glob("*/reports/*.md"):
        try:
            r = parse_report(f)
        except OSError:
            continue
        if r and re.search(r"audit", r["task"], re.I) and now - report_time(r) < days * 86400:
            recent.add(sanitize(r["project"]))
    return [n for n in load_manifests() if sanitize(n) not in recent]


def pace_spare_wanted(five, st, now):
    """Is a spare nudge due: spare enough, and not a repeat of the last one (45 min) unless the picture changed (usage +10 points, or under 60 min left now and not then)?"""
    if not five or not (five["projected"] < PACE_SPARE_BELOW or (five["left"] <= PACE_SPARE_LATE_WITHIN and five["projected"] < PACE_SPARE_LATE_BELOW)):
        return False
    last = st.get("spare_info")
    if not last:
        return True
    t, used, left, resets = last
    if abs(resets - five["resets"]) >= 60:      # another window
        return now - t >= PACE_REPEAT
    return now - t >= PACE_REPEAT or five["used"] >= used + PACE_REPEAT_RISE or (five["left"] < PACE_REPEAT_LEFT <= left)


def pace_say_default(text):
    subprocess.run(["dashbeam", "say", text], capture_output=True, text=True, timeout=60)


def pace_plain(msg):
    """The week message in plain words for Andy."""
    return "Usage this week: " + msg.split("week: ", 1)[1].replace("at this rate", "at this pace").replace(" Slow down: no spare pulls; night shift only the top items.", " I will slow down: no spare work, night shift only the top items.")


def pace_run(dry=False, now=None, rl=None, state=None, paste=None, say=pace_say_default, out=print):
    """One check. `paste(text) -> bool` (default: the main manager pane, only when idle), `say(text)` posts to Andy. -> the messages decided."""
    now = now or time.time()
    rl = rl if rl is not None else rate_limits()
    st = pace_state() if state is None else state
    rl = pace_trust_higher(rl, st)
    if state is None and not dry and rl:
        pace_save(st)
    stale, five, week, msgs = pace_decide(rl, now, st)
    if msgs and in_window("night", time.localtime(now)):      # the config's night window (shift_night): no nudges
        out("pace: night window, not nudging")
        msgs = []
    if stale:
        out("pace: no fresh usage data (rate-limits.json missing or older than 2 h): nothing to do")
        if not dry and rl and st.get("stale") != rl.get("at"):
            st["stale"] = rl.get("at")
            listen_log("pace: stale rate-limits.json, doing nothing")
            if state is None:
                pace_save(st)
        return []
    if five:
        out(f"pace: 5h {five['used']:.0f}% used, {five['left'] / 60:.0f} min left, projected {five['projected']:.0f}% at the reset")
    if week:
        out(f"pace: week {week['used']:.0f}% used, budget {week['budget']:.0f}%, " + (f"runs out ~{pace_when(week['runs_out'])}" if week["runs_out"] else "does not run out") + f", resets {pace_when(week['resets'])}"
            + (" -> OVER" if week["over"] else " -> on budget"))
    if not msgs:
        out("pace: nothing to send")
    for kind, key, text in msgs:
        sent = st.get(kind) == key
        out(f"pace: {kind}: " + ("already sent for this day" if sent else text))
        if dry or sent:
            continue
        if paste is None:
            pane = manager_pane()
            ok = bool(pane and pane_ready(pane))
            if ok:
                paste_to(pane, text)
        else:
            ok = paste(text)
        if not ok:
            out("pace: the manager is busy or not running; next run")
            continue
        st[kind] = key
        if kind == "spare":
            st["spare_info"] = [now, five["used"], five["left"], five["resets"]]
        if kind == "week":
            try:
                say(pace_plain(text))
            except Exception as e:
                listen_log(f"pace: dashbeam say failed: {e}")
        listen_log(f"pace: sent {kind}")
        if state is None:
            pace_save(st)
    return msgs


def pace_units():
    exe = HERE / "hyperbeam"
    return {PACE_UNIT + ".service": f"[Unit]\nDescription=hyperbeam: usage pacing check\n\n[Service]\nType=oneshot\nExecStart={exe} pace\n",
            PACE_UNIT + ".timer": "[Unit]\nDescription=hyperbeam: usage pacing check every 15 min\n\n[Timer]\nOnCalendar=*:00,15,30,45:00\nPersistent=false\n\n[Install]\nWantedBy=timers.target\n"}


def pace_install(say=print):
    """Write the service + timer (like the shift timers), daemon-reload, enable --now. Skipped under the tests / without systemd."""
    if os.environ.get("HB_TMUX_SOCKET") or not shutil.which("systemctl"):
        return 0
    d = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd" / "user"
    d.mkdir(parents=True, exist_ok=True)
    for f, text in pace_units().items():
        if not (d / f).exists() or (d / f).read_text() != text:
            (d / f).write_text(text)
    subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True)
    r = subprocess.run(["systemctl", "--user", "enable", "--now", PACE_UNIT + ".timer"], capture_output=True, text=True)
    say("pace: timer " + ("enabled" if r.returncode == 0 else f"not enabled ({r.stderr.strip()})"))
    return 0


def cmd_pace(a):
    """hyperbeam pace [--dry] [--install]: the usage pacing check (the timer runs it every 15 min)."""
    if a.install:
        return pace_install()
    pace_run(dry=a.dry)
    return 0
