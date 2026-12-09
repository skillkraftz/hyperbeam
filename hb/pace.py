# hyperbeam, part 'pace': `hyperbeam pace [--dry|--install]`, run by a user timer every 15 min. Reads rate-limits.json (the status line's rate_limits): tells the manager pane when the
# week is 5+ points under its line (elapsed share of the week since the reset; pull work forward), and warns (manager pane + one dashbeam message a day) when it is 10+ over. No imports of its own.
PACE_UNIT = "hyperbeam-pace"
PACE_STALE = 2 * 3600          # rate-limits.json older than this: do nothing
PACE_REPEAT = 45 * 60          # no second spare nudge sooner than this
PACE_SPARE_MIN = 5             # points under the weekly line that make a spare nudge
PACE_LAST_HOURS = 48           # in the last 48 h before the weekly reset any spare is "use it"
PACE_FIVE_FULL = 95            # a 5-hour window this full is about to block: no nudge
PACE_WINDOW_WEEK = 12.5        # a full 5-hour window is about 12-13% of the week (measured 12-09)
PACE_AUDIT_DAYS = 3
PACE_WEEK_OVER = 10            # used >= line + 10 is over: slow down (not in the last 48 h: any spare is "use it"); used <= line + 3 counts as under budget (the manager's rule) (the shift stops too)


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
    """The weekly line: {used, line (elapsed share of the week x 100), spare (points), resets, last (in the last 48 h), over (used >= line + 10)} or None without a live week window."""
    if not sd or not sd.get("resets_at") or sd["resets_at"] <= now:
        return None
    week = 7 * 86400
    used, resets = float(sd.get("used_percentage") or 0), sd["resets_at"]
    line = min(1.0, max(0.0, (now - (resets - week)) / week)) * 100
    last = resets - now <= PACE_LAST_HOURS * 3600
    spare = max(0.0, (100 if last else line) - used)
    return {"used": used, "line": line, "spare": spare, "resets": resets, "last": last, "over": not last and used >= line + PACE_WEEK_OVER}


def pace_week_over(rl, now=None):
    """Is the week over the line by 10+ points (used by the shift's usage stop)? False without data."""
    w = pace_week((rl or {}).get("seven_day"), now or time.time())
    return bool(w and w["over"])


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
        key = time.strftime("%F", time.localtime(now))
        msgs.append(("week", key, f"[pace] week: {round(week['used'])}% used, line {round(week['line'])}%, resets {pace_when(week['resets'])}, over the line by {round(week['used'] - week['line'])} points. "
                     "Slow down: only small fixes and docs, no spare pulls."))
    elif pace_spare_wanted(five, week, st, now):
        un = pace_unaudited(now)
        aud = f"read-only audits of projects not audited in {PACE_AUDIT_DAYS}+ days ({', '.join(un)})" if un else f"nothing is overdue for an audit ({PACE_AUDIT_DAYS}+ days)"
        msgs.append(("spare", str(now),
                     f"[pace] week {round(week['used'])}% used, line {round(week['line'])}%: ~{round(week['spare'])} points spare ≈ {week['spare'] / PACE_WINDOW_WEEK:.0f} full windows"
                     f"{' (reset in under 48 h)' if week['last'] else ''}; reset {pace_when(week['resets'])}. Pull: ~/manager/night.md open items first, then {aud}."))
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


def pace_spare_wanted(five, week, st, now):
    """Is a spare nudge due: the week 5+ points under its line (or spare in the last 48 h), the 5-hour window not nearly full, and 45 min since the last nudge?"""
    if not week or week["over"] or not (week["spare"] >= PACE_SPARE_MIN or (week["last"] and week["spare"] > 0)):
        return False
    if five and five["used"] >= PACE_FIVE_FULL:
        return False
    last = st.get("spare_info")
    return not last or now - last[0] >= PACE_REPEAT


def pace_say_default(text):
    r = subprocess.run(["dashbeam", "say", text], capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise RuntimeError(f"exit {r.returncode}: {(r.stderr or r.stdout).strip()[:200]}")


def pace_say_week(text, key, st, say):
    """Tell Andy the week message; `week_said` = the day's key once it worked, so a failed `say` is tried again at the next run."""
    try:
        say(pace_plain(text))
        st["week_said"] = key
    except Exception as e:
        listen_log(f"pace: dashbeam say failed (retried next run): {e}")


def pace_plain(msg):
    """The week message in plain words for Andy."""
    return "Usage this week: " + msg.split("week: ", 1)[1].replace(" Slow down: only small fixes and docs, no spare pulls.", " I will slow down: only small fixes and docs.")


def pace_run(dry=False, now=None, rl=None, state=None, paste=None, say=pace_say_default, out=print):
    """One check. `paste(text) -> bool` (default: the main manager pane, only when idle), `say(text)` posts to Andy. -> the messages decided."""
    now = now or time.time()
    rl = rl if rl is not None else rate_limits()
    st = pace_state() if state is None else state
    rl = pace_trust_higher(rl, st)
    if state is None and not dry and rl:
        pace_save(st)
    stale, five, week, msgs = pace_decide(rl, now, st)
    if stale:
        out("pace: no fresh usage data (rate-limits.json missing or older than 2 h): nothing to do")
        if not dry and rl and st.get("stale") != rl.get("at"):
            st["stale"] = rl.get("at")
            listen_log("pace: stale rate-limits.json, doing nothing")
            if state is None:
                pace_save(st)
        return []
    if five:
        out(f"pace: 5h {five['used']:.0f}% used, {five['left'] / 60:.0f} min left")
    if week:
        out(f"pace: week {week['used']:.0f}% used, line {week['line']:.0f}%, resets {pace_when(week['resets'])}" + (" -> OVER" if week["over"] else f" -> {week['spare']:.0f} points spare"))
    if not msgs:
        out("pace: nothing to send")
    for kind, key, text in msgs:
        sent = st.get(kind) == key
        out(f"pace: {kind}: " + ("already sent for this day" if sent else text))
        if kind == "week" and sent and not dry and st.get("week_said") != key:
            pace_say_week(text, key, st, say)             # the paste landed earlier, the message to Andy did not: try again
            if state is None:
                pace_save(st)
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
            pace_say_week(text, key, st, say)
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
