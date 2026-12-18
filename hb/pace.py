# hyperbeam, part 'pace': `hyperbeam pace [--dry|--install]`, run by a user timer every 15 min. Reads rate-limits.json (the status line's rate_limits): tells the manager pane when the
# week is 5+ points under its line (elapsed share of the week since the reset; pull work forward), and warns (manager pane + one dashbeam message a day) when it is 10+ over. No imports of its own.
PACE_UNIT = "hyperbeam-pace"
PACE_STALE = 2 * 3600          # rate-limits.json older than this: do nothing
PACE_REPEAT = 6 * 3600         # no second spare nudge sooner than this
PACE_SPARE_JUMP = 5            # a nudge again once the week is 5 points further under its line
PACE_SPARE_MIN = 5             # points under the weekly line that make a spare nudge
PACE_LAST_HOURS = 48           # in the last 48 h before the weekly reset any spare is "use it"
PACE_FIVE_FULL = 95            # a 5-hour window this full is about to block: no nudge
PACE_WINDOW_WEEK = 12.5        # a full 5-hour window is about 12-13% of the week (measured 12-09)
PACE_AUDIT_DAYS = 3
PACE_WEEK_OVER = 10            # used >= line + 10 is over: slow down (not in the last 48 h: any spare is "use it"); used <= line + 3 counts as under budget (the manager's rule) (the shift stops too)


# ---------- usage history: usage-log.jsonl, `hyperbeam usage --week`, the measured points per window, the weekly note ----------
def usage_log_file():
    return DATA_DIR / "usage-log.jsonl"


def usage_log_row(rl, now, workers=0, shift=None):
    f, w = (rl or {}).get("five_hour") or {}, (rl or {}).get("seven_day") or {}
    return {"t": int(now), "five": f.get("used_percentage"), "five_resets": f.get("resets_at"), "week": w.get("used_percentage"), "week_resets": w.get("resets_at"),
            "workers": workers, "shift": shift}


def usage_log_append(row, path=None):
    """Append one JSON line under a lock; skip it when it equals the last line apart from the time. -> True when written."""
    path = path or usage_log_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(str(path) + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            last = json.loads(path.read_text().rstrip("\n").rsplit("\n", 1)[-1])
        except (OSError, ValueError, IndexError):
            last = None
        if last and {k: v for k, v in last.items() if k != "t"} == {k: v for k, v in row.items() if k != "t"}:
            return False
        with open(path, "a") as fh:
            fh.write(json.dumps(row) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
    return True


def usage_log_rows(path=None):
    rows = []
    try:
        for line in (path or usage_log_file()).read_text().splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict) and r.get("t") and r.get("week") is not None and r.get("week_resets"):
                rows.append(r)
    except OSError:
        pass
    return sorted(rows, key=lambda r: r["t"])


def usage_log_now_row(rl, now):
    """The row for this moment: workers = tmux sessions claude-*, shift = the running shift's name or None."""
    try:
        workers = sum(1 for n in tmux("list-sessions", "-F", "#{session_name}", check=False).stdout.split() if n.startswith("claude-"))
    except OSError:
        workers = 0
    try:
        sh = shift_running(now)
    except Exception:
        sh = None
    return usage_log_row(rl, now, workers, (sh.get("name") or "on") if sh else None)


def usage_weeks(rows):
    """{week resets_at (rounded to 5 min): [rows]}, oldest first."""
    out = {}
    for r in rows:
        out.setdefault(round(r["week_resets"] / 300) * 300, []).append(r)
    return dict(sorted(out.items()))


def usage_week_stats(rows, resets, now):
    """What the log says about one week (rows of that week). Keys: resets, done, used, unused, days [(date, points, day pts, shift pts, line)], ppw (points per full 5h window or None), windows,
    ppwh (points per worker-hour or None), whours."""
    week = 7 * 86400
    done = resets <= now
    used = max(r["week"] for r in rows)
    days, wins, whours, wpts = {}, {}, 0.0, 0.0
    for a, b in zip(rows, rows[1:]):
        d = max(0.0, b["week"] - a["week"])
        day = time.strftime("%Y-%m-%d", time.localtime(b["t"]))
        e = days.setdefault(day, [0.0, 0.0, 0.0, 0.0])
        e[0] += d
        e[2 if (a.get("shift") or b.get("shift")) else 1] += d
        e[3] = min(100.0, (b["t"] - (resets - week)) / week * 100)
        if a.get("workers") and b["t"] - a["t"] <= 1800:
            whours += a["workers"] * (b["t"] - a["t"]) / 3600
            wpts += d
    for r in rows:
        if r.get("five_resets") is not None and r.get("five") is not None:
            wins.setdefault(round(r["five_resets"] / 300), []).append(r)
    pts = fives = 0.0
    n = 0
    for k, rs in wins.items():
        top = max(r["five"] for r in rs)
        if top >= 20 and len(rs) >= 2:
            pts += max(0.0, rs[-1]["week"] - rs[0]["week"])
            fives += top / 100
            n += 1
    return {"resets": resets, "done": done, "used": used, "unused": max(0.0, 100 - used) if done else None,
            "days": [(d, v[0], v[1], v[2], v[3]) for d, v in sorted(days.items())],
            "ppw": pts / fives if n and fives and pts > 0 else None, "windows": n,
            "ppwh": wpts / whours if whours >= 1 else None, "whours": whours}


def usage_measured_ppw(rows=None, now=None):
    """Points of the week per full 5-hour window, measured in the latest finished week of the log that has a number; PACE_WINDOW_WEEK without history. -> (value, measured?)"""
    now = now or time.time()
    weeks = usage_weeks(usage_log_rows() if rows is None else rows)
    for resets in sorted(weeks, reverse=True):
        if resets <= now:
            v = usage_week_stats(weeks[resets], resets, now)["ppw"]
            if v:
                return v, True
    return PACE_WINDOW_WEEK, False


def usage_week_text(st):
    day = lambda t: time.strftime("%a %Y-%m-%d %H:%M", time.localtime(t))
    L = [f"week resets {day(st['resets'])} ({'finished' if st['done'] else 'running'}): {st['used']:.0f}% used" + (f", {st['unused']:.0f} points unused at reset" if st["done"] else "")]
    L += ["used per day (points; day / shift): " + (", ".join(f"{d[5:]} {u:.0f} ({a:.0f}/{s:.0f})" for d, u, a, s, _ in st["days"]) or "no changes logged")]
    L += [f"line vs actual by day (end of day): " + ", ".join(f"{d[5:]} line {ln:.0f}" for d, _, _, _, ln in st["days"])]
    L += ["points per full 5h window: " + (f"{st['ppw']:.1f} (from {st['windows']} windows)" if st["ppw"] else "not enough windows yet")]
    L += ["points per worker-hour: " + (f"{st['ppwh']:.2f} (over {st['whours']:.0f} worker-hours)" if st["ppwh"] else "not enough worker time yet")]
    return L


def usage_week_report(last=False, now=None, rows=None):
    """`hyperbeam usage --week [--last]`: the current week (or the last finished one) from usage-log.jsonl."""
    now = now or time.time()
    weeks = usage_weeks(usage_log_rows() if rows is None else rows)
    keys = [k for k in weeks if (k <= now if last else k > now)]
    if not keys:
        return ["usage log: no " + ("finished week" if last else "running week") + " yet (pace logs a reading every 15 min to " + home_rel(usage_log_file()) + ")"]
    k = keys[-1]
    return usage_week_text(usage_week_stats(weeks[k], k, now))


def usage_week_note(now, st, say, rows=None, mgr=None):
    """At a week's reset: write ~/manager/usage/YYYY-MM-DD.md (5 lines) and say one line. Once per week (st["note_week"]). -> the note's path or None."""
    weeks = usage_weeks(usage_log_rows() if rows is None else rows)
    done = [k for k in weeks if k <= now]
    if not done or st.get("note_week") == done[-1]:
        return None
    k = done[-1]
    s = usage_week_stats(weeks[k], k, now)
    ppw = s["ppw"] or PACE_WINDOW_WEEK
    if s["unused"] >= 10:
        change = f"{s['unused']:.0f} points went unused: pull more work forward earlier in the week"
    elif s["used"] >= 99:
        change = "the week was used up: keep the line, slow down earlier"
    else:
        change = "on pace: no change"
    path = (mgr or MANAGER_DIR) / "usage" / (time.strftime("%Y-%m-%d", time.localtime(k)) + ".md")
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"# Week reset {time.strftime('%a %Y-%m-%d %H:%M', time.localtime(k))}",
             f"Used {s['used']:.0f}%, unused {s['unused']:.0f} points at reset.",
             f"Points per full 5h window: {ppw:.1f}" + ("" if s["ppw"] else " (default, not measured)") + ".",
             "Per day: " + (", ".join(f"{d[5:]} {u:.0f}" for d, u, *_ in s["days"]) or "n/a") + ".",
             f"Change: {change}."]
    path.write_text("\n".join(lines) + "\n")
    try:
        say(f"Last week: {s['used']:.0f}% used, {s['unused']:.0f} points unused, {ppw:.1f} points per 5-hour window. {change[0].upper() + change[1:]}.")
        st["note_week"] = k
    except Exception as e:
        listen_log(f"pace: weekly note say failed (retried next run): {e}")
    return path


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


def pace_decide(rl, now, st, ppw=None, measured=False):
    """-> (stale, five, week, msgs) where msgs = [(kind, key, text)]: what to send now, given the state `st` (what was already sent). Nothing is changed."""
    if not rl or now - (rl.get("at") or 0) > PACE_STALE:
        return True, None, None, []
    five, week = pace_five(rl.get("five_hour"), now), pace_week(rl.get("seven_day"), now)
    ppw = ppw or PACE_WINDOW_WEEK
    msgs = []
    if week and week["over"]:
        key = time.strftime("%F", time.localtime(now))
        msgs.append(("week", key, f"[pace] week: {round(week['used'])}% used, line {round(week['line'])}%, resets {pace_when(week['resets'])}, over the line by {round(week['used'] - week['line'])} points. "
                     "Slow down: only small fixes and docs, no spare pulls."))
    elif pace_spare_wanted(five, week, st, now):
        un = pace_unaudited(now)
        bl = pace_backlog()
        bl = [s if len(s) <= 70 else s[:69] + "…" for s in bl]
        night = pace_night_open()
        head = (f"[pace] week {round(week['used'])}% used, line {round(week['line'])}%: ~{round(week['spare'])} points spare ≈ {week['spare'] / ppw:.0f} full windows{f' (measured {ppw:.1f} points per window)' if measured else ''}"
                f"{' (reset in under 48 h)' if week['last'] else ''}; reset {pace_when(week['resets'])}.")
        if not (night or bl or un):
            pull = " Backlog empty: add to ~/manager/backlog.md."
        else:
            parts = ["~/manager/night.md open items first"]
            if bl:
                parts.append("then the next backlog items (~/manager/backlog.md): " + "; ".join(bl))
            parts.append(f"then read-only audits of projects not audited in {PACE_AUDIT_DAYS}+ days ({', '.join(un)})" if un else f"nothing is overdue for an audit ({PACE_AUDIT_DAYS}+ days)")
            pull = " Pull: " + ", ".join(parts) + "."
        msgs.append(("spare", str(now), head + pull))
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
    return [n for n, m in load_manifests().items() if sanitize(n) not in recent and not m.get("archived") and not m.get("ask_first")]


def pace_night_open():
    """Open items (`- [ ]` lines) of ~/manager/night.md."""
    try:
        return [l for l in (MANAGER_DIR / "night.md").read_text().splitlines() if re.match(r"\s*- \[ \]", l)]
    except OSError:
        return []


def pace_backlog(n=3):
    """The next `n` open items of ~/manager/backlog.md (`- [ ] project: task (added date)`, top = next), skipping archived projects."""
    try:
        lines = (MANAGER_DIR / "backlog.md").read_text().splitlines()
    except OSError:
        return []
    mans = load_manifests()
    out = []
    for l in lines:
        m = re.match(r"\s*- \[ \]\s*(.+)", l)
        if not m:
            continue
        proj = m.group(1).split(":", 1)[0].strip()
        if (mans.get(proj) or {}).get("archived"):
            continue
        out.append(m.group(1).strip())
        if len(out) == n:
            break
    return out


def pace_spare_wanted(five, week, st, now):
    """Is a spare nudge due: the week 5+ points under its line (or spare in the last 48 h), the 5-hour window not nearly full, and the repeat/jump rule?"""
    if not week or week["over"] or not (week["spare"] >= PACE_SPARE_MIN or (week["last"] and week["spare"] > 0)):
        return False
    if five and five["used"] >= PACE_FIVE_FULL:
        return False
    last = st.get("spare_info")
    if not last:
        return True
    if now - last[0] >= PACE_REPEAT:
        return True
    if len(last) >= 6:
        diff = week["spare"] - last[4]
        resets_changed = week["resets"] != last[5]
        return diff >= PACE_SPARE_JUMP or resets_changed
    return False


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


def pace_run(dry=False, now=None, rl=None, state=None, paste=None, say=pace_say_default, out=print, ppw_rows=None, log=None):
    """One check. `paste(text) -> bool` (default: the main manager pane, only when idle), `say(text)` posts to Andy. -> the messages decided."""
    now = now or time.time()
    rl = rl if rl is not None else rate_limits()
    st = pace_state() if state is None else state
    rl = pace_trust_higher(rl, st)
    if not dry and rl and (log or state is None) and rl.get("at") and now - rl["at"] <= PACE_STALE:
        usage_log_append(usage_log_now_row(rl, now), log)
    if not dry and state is None:
        usage_week_note(now, st, say)
    if state is None and not dry and rl:
        pace_save(st)
    ppw, measured = usage_measured_ppw(now=now) if state is None else (usage_measured_ppw(rows=[], now=now) if ppw_rows is None else usage_measured_ppw(ppw_rows, now))
    stale, five, week, msgs = pace_decide(rl, now, st, ppw, measured)
    full = tmp_warning()                                   # a full /tmp stops every command: said once a day, also when the usage data is stale
    if full:
        msgs = msgs + [("tmp", time.strftime("%F", time.localtime(now)), "[pace] " + full)]
    if stale and not full:
        out("pace: no fresh usage data (rate-limits.json missing or older than 2 h): nothing to do")
        if not dry and rl and st.get("stale") != rl.get("at"):
            st["stale"] = rl.get("at")
            listen_log("pace: stale rate-limits.json, doing nothing")
            if state is None:
                pace_save(st)
        return []
    if stale:
        out("pace: no fresh usage data (rate-limits.json missing or older than 2 h)")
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
            st["spare_info"] = [now, five["used"], five["left"], five["resets"], week["spare"], week["resets"]]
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
    if not a.dry:
        idle_tick()
    pace_run(dry=a.dry)
    return 0
