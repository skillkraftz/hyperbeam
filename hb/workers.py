# hyperbeam, part 'workers': workers: work / wait / close / status. Runs in the namespace of the `hyperbeam` script (see its loader): no imports of its own.
# ---------- workers: Claude sessions the manager starts for a project (`hyperbeam work|wait|close`) ----------
def split_slot(spec):
    """'NAME' -> (NAME, ''), 'NAME:LABEL' -> (NAME, LABEL): a worker is NAME (the default slot) or NAME:LABEL (a further worker of the same project)."""
    name, _, label = str(spec).partition(":")
    return name, label


def check_label(label):
    """A slot label is lowercase letters, digits and dashes (it ends up in a session, a folder, a branch and a file name). Exits with a message otherwise."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,30}", label or ""):
        sys.exit(f"hyperbeam: slot label {label!r}: use lowercase letters, digits and dashes (e.g. NAME:docs)")
    return label


def worker_sess(spec):
    """The tmux session of a worker: claude-NAME, or claude-NAME-LABEL for a slot. Not a project, never listed as one."""
    name, label = split_slot(spec)
    return f"claude-{sanitize(name)}" + (f"-{label}" if label else "")


def worker_state_dir(spec):
    """<project data>/worker, or worker-LABEL for a slot (not created)."""
    name, label = split_slot(spec)
    return project_dir(name) / ("worker" + (f"-{label}" if label else ""))


def worker_dir(spec):
    """The worker's own state folder (the hooks' `claude` state file, started.json): apart from the project's, so a worker never changes the user's dot."""
    d = worker_state_dir(spec)
    d.mkdir(parents=True, exist_ok=True)
    return d


def reports_dir(spec):
    return project_dir(split_slot(spec)[0]) / "reports"


def slot_worktree(spec):
    """Where a slot's git worktree goes: ~/.cache/hyperbeam-work/NAME-LABEL."""
    name, label = split_slot(spec)
    return WORK_ROOT / f"{sanitize(name)}-{label}"


def running_slots(name):
    """The labels of the project's slot workers whose tmux session runs (the default worker is not a slot)."""
    try:
        labels = [d.name[len("worker-"):] for d in project_dir(name).glob("worker-*") if d.is_dir()]
    except OSError:
        return []
    return sorted(l for l in labels if l and session_exists(worker_sess(f"{name}:{l}")))


def has_worker(name, run_set):
    """True when the project's default worker or any slot worker runs (run_set: the running tmux sessions)."""
    w = worker_sess(name)
    return w in run_set or (any(s.startswith(w + "-") for s in run_set) and bool(running_slots(name)))


def running_workers(name):
    """Specs of the project's running workers: NAME when its default worker runs, then NAME:LABEL for each slot."""
    return ([name] if session_exists(worker_sess(name)) else []) + [f"{name}:{l}" for l in running_slots(name)]


SHARED_LINE = "You share the project with other workers in other worktrees; stay inside the files your task names, rebase on origin/main before the PR."


def worker_prompt_text(prompt_file, findings, extra=""):
    """What the worker's Claude starts from: the start-check problems (if any), WORKER.md, `extra` (the slot lines), then the manager's prompt."""
    top = ("The start check found problems in this project. Look at them first, and say in your final message what you did about them:\n"
           + "\n".join(f"- {f}" for f in findings) + "\n\n---\n\n") if findings else ""
    return top + (HERE / "WORKER.md").read_text().rstrip() + "\n\n---\n\n" + (extra.rstrip() + "\n\n---\n\n" if extra else "") + Path(prompt_file).read_text()


WAIT_POLL = 2             # seconds between looks at the workers' state files
BLOCKED_GRACE = 180       # a worker "needing input" this long is blocked: Claude Code blocks an unanswered prompt by itself after ~2 minutes and carries on


SHELLS = ("bash", "zsh", "fish", "sh", "dash")
CLAUDE_FIND_WAIT = 30     # seconds `work` waits for the claude binary to exist (npm relinks it while Claude Code updates itself)
LAUNCH_WAIT = 20          # seconds after typing the command until the pane must run something other than the shell


def claude_found():
    return bool(shutil.which("claude", path=session_path()))


def wait_for_claude(seconds):
    end = time.time() + seconds
    while not claude_found():
        if time.time() >= end:
            return False
        time.sleep(1)
    return True


def pane_dead(wsess):
    """True when the worker's pane is back at a shell prompt: Claude never started (`claude: command not found`) or has exited."""
    return pane_command(f"={wsess}:") in SHELLS


def launch_claude(pane, line):
    """Type the claude command and check, for up to LAUNCH_WAIT seconds, that the pane runs something other than the shell. Once more if it fell back. True when it runs."""
    for _ in range(2):
        send_line(pane, line)
        end = time.time() + LAUNCH_WAIT
        while time.time() < end:
            if pane_command(pane) not in SHELLS:
                return True
            time.sleep(0.5)
    return False


# Claude Code's footer (the last line of the pane) lists what runs in the background, captured from real panes: "⏵⏵ bypass permissions on · 1 shell · ↓ to manage",
# "auto mode on · 3 shells · esc to interrupt · ↓ to manage"; it is gone when they end. The "· 1 shell still running" of the "done" line stays in the scrollback
# afterwards, and "Ran 5 shell commands" / "Running 1 shell command…" are tool summaries: neither counts.
BACKGROUND_RE = re.compile(r"· \d+ (?:shells?|monitors?|background (?:commands?|tasks?|shells?))\b(?! commands?)(?:,[^·]*)?\s*(?:·|$)", re.I)


INTERRUPT_HINT = "esc to interrupt"


def status_line_working(screen):
    """True when Claude Code's live status shows the interrupt hint: its footer under the input box, or its spinner line ("* Thundering… (2s · ↓ 119 tokens)",
    a glyph, not a message bullet) just above the box's top rule. Message text that quotes the hint (a final message, an audit) is not looked at. With no input box on
    screen (a menu), only the last three lines count."""
    lines = [re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", l).strip() for l in screen.split("\n")]
    rule = lambda l: l.startswith("\u2500")
    idx = [i for i, l in enumerate(lines) if l.startswith(("\u276f", ">"))]
    if not idx or not any(rule(l) for l in lines[:idx[-1]]):
        return any(INTERRUPT_HINT in l for l in [l for l in lines if l][-3:])
    i = idx[-1]
    top = max(j for j in range(i) if rule(lines[j]))
    below = next((j for j in range(i + 1, len(lines)) if rule(lines[j])), len(lines) - 1)
    if any(INTERRUPT_HINT in l for l in lines[below + 1:below + 4]):
        return True
    return any(INTERRUPT_HINT in l and "\u2026" in l and not l.startswith(("\u25cf", "\u23bf")) for l in lines[max(0, top - 3):top])


def pane_working(wsess):
    """True when the worker's status line shows the interrupt hint: Claude is mid-turn although the Stop hook said finished."""
    return status_line_working(tmux("capture-pane", "-p", "-t", f"={wsess}:", check=False).stdout)


STUCK_AFTER = 60                                         # seconds a Claude Code question must stand on the worker's screen before the worker counts as blocked
PROMPT_WAIT = 90                                         # seconds after the start by which Claude must have taken its first prompt
QUESTION_RE = re.compile(r"enter to (?:confirm|select|continue)|esc to (?:cancel|exit)|do you want to |do you trust ", re.I)
OPTION_RE = re.compile(r"[\u276f>]?\s*\d+[.)]\s+\S")


def pane_question(screen):
    """The text of the Claude Code question or menu on the screen (captured with -e), '' when there is none: a hint such as "Enter to confirm" or "Do you want to ...", or a
    \u276f in a list of numbered choices, while no empty input box is there and Claude is not mid-turn ("esc to interrupt")."""
    if status_line_working(screen) or parse_input_box(screen) == "":
        return ""
    lines = [re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", l).strip(" \t\xa0\u2502|") for l in screen.splitlines()]
    lines = [l for l in lines if l][-30:]
    opts = [i for i, l in enumerate(lines) if OPTION_RE.match(l)]
    hints = [i for i, l in enumerate(lines) if QUESTION_RE.search(l)]
    if not hints and not (len(opts) > 1 and any(lines[i][0] in "\u276f>" for i in opts)):
        return ""
    end = next((i for i in range(len(lines) - 1, -1, -1) if lines[i].startswith("\u276f")), hints[-1] + 1 if hints else opts[0])      # the question stands above its choices
    while end > 0 and end - 1 in opts:                       # the cursor is on a later choice
        end -= 1
    above = [l for l in lines[:end] if re.search(r"\w", l)]
    return next((l for l in reversed(above) if l.endswith("?")), above[-1] if above else lines[hints[0]] if hints else lines[opts[0]])


def pane_quiet(wsess):
    """Seconds since the worker's pane last printed anything (tmux's window_activity), 0 when unknown."""
    t = tmux("display-message", "-p", "-t", f"={wsess}:", "#{window_activity}", check=False).stdout.strip()
    return max(0.0, time.time() - int(t)) if t.isdigit() else 0.0


def worker_question(name):
    """(the question on the worker's screen or '', seconds it has stood there). Its age is the longer of the pane's silence and our own clock (stuck.json in the
    worker's folder: worker_state is polled by separate processes, and a screen that redraws is never silent)."""
    wsess, f = worker_sess(name), worker_state_dir(name) / "stuck.json"
    q = pane_question(tmux("capture-pane", "-p", "-e", "-t", f"={wsess}:", check=False).stdout)
    if not q:
        f.unlink(missing_ok=True)
        return "", 0
    try:
        d = json.loads(f.read_text())
    except (OSError, ValueError):
        d = {}
    now = time.time()
    if d.get("q") != q or now - d.get("seen", 0) > 2 * STUCK_AFTER:      # not looked at for a while: it may be a new question with the same words
        d = {"q": q, "since": now}
    write_json_atomic(f, {**d, "seen": now})
    return q, max(time.time() - d["since"], pane_quiet(wsess))


def background_count(name):
    """How many background shells/monitors the footer of the worker's pane lists (0 when none). They do not keep a worker "working": its turn has ended."""
    m = BACKGROUND_RE.search(pane_tail(f"={worker_sess(name)}:", 1))
    return sum(int(n) for n in re.findall(r"(\d+) (?:shells?|monitors?|background)", m.group(0), re.I)) if m else 0


BG_IDLE = 180                                            # seconds without CPU (or a changing pane, for the extra signal) before background shells stop counting as work
BG_PANE_BUSY = 60                                        # a pane that changed within this many seconds is still "working" (an extra signal, never the only one)

BG_DONE_AFTER = 600                                      # a worker whose turn ended and whose pane has not changed for this long is done, even if a background process still uses CPU


def bg_procs(name):
    """[(pid, starttime, cpu ticks, is_listener)] for the worker's background-shell processes: everything below its pane roots except the roots and Claude itself
    (the roots' direct children). Ticks are utime+stime+cutime+cstime from /proc, so a parent whose children come and go still shows CPU."""
    roots = {int(x) for x in tmux("list-panes", "-s", "-t", f"={worker_sess(name)}", "-F", "#{pane_pid}", check=False).stdout.split()}
    table = proc_table()
    claude = {p for p, v in table.items() if v[0] in roots}
    cands = descendants(roots, table) - roots - claude
    lis, out = listener_ports(cands), []
    for p in sorted(cands):
        try:
            f = Path(f"/proc/{p}/stat").read_text().rsplit(")", 1)[1].split()
            out.append((p, table[p][3], sum(int(x) for x in f[11:15]), p in lis))
        except (OSError, IndexError, ValueError, KeyError):
            pass
    return out


def background_idle(name):
    """True when the worker's background shells need no more waiting for. A worker often ends its turn to wait for its own background test run (Claude Code wakes it when
    that ends), and such a run writes to a file, not the pane: so work is judged by the processes. Working: a pane that changed within BG_PANE_BUSY seconds, or any
    non-listening process whose CPU ticks grew within BG_IDLE seconds. Done: none left, or only listeners and processes without CPU for BG_IDLE seconds.
    After BG_DONE_AFTER seconds of an unchanged pane it is done even when a process still uses CPU (a demo server, a polling tool): then the answer is "cpu".
    The clock is in worker/bgstate.json (worker_state is polled by separate processes)."""
    f = worker_state_dir(name) / "bgstate.json"
    now = time.time()
    try:
        d = json.loads(f.read_text())
    except (OSError, ValueError):
        d = {}
    sig = hashlib.md5(pane_tail(f"={worker_sess(name)}:", 50).encode()).hexdigest()
    pane = d.get("pane") or {}
    if pane.get("sig") != sig:
        pane = {"sig": sig, "since": now}
    old, procs, busy = d.get("procs") or {}, {}, False
    for pid, start, ticks, listener in bg_procs(name):
        o = old.get(str(pid))
        active = o["active"] if o and o["start"] == start and o["ticks"] == ticks else now
        procs[str(pid)] = {"start": start, "ticks": ticks, "active": active}
        if not listener and now - active < BG_IDLE:
            busy = True
    write_json_atomic(f, {"pane": pane, "procs": procs})
    if busy and now - pane["since"] >= BG_DONE_AFTER:
        return "cpu"
    return not busy and now - pane["since"] >= BG_PANE_BUSY


def worker_state(name):
    """('working'|'finished'|'blocked'|'ended'|'dead'|'none', detail, started.json) from the worker's hook state file, its session and its screen (no hook fires for
    Claude Code's own start-up questions: the state file then says "working" for hours). Nothing here ever answers a question."""
    try:
        rec = read_json_retry(worker_state_dir(name) / "started.json")
    except (OSError, ValueError):
        return "none", "", {}
    try:
        txt = (worker_state_dir(name) / "claude").read_text().strip()
    except OSError:
        txt = ""
    if txt.startswith("waiting finished responding"):
        # The report is newer than the last send and prompt: this Stop is the answer, whatever a lost `prompted` update says (the hooks and `send` share started.json).
        answered = rec.get("report") and rec.get("reported", 0) > max(rec.get("sent", 0), rec.get("prompted", 0))
        if rec.get("sent") and rec.get("prompted", 0) < rec["sent"] and not answered:
            return "working", "sent feedback not yet taken by Claude (an older Stop is not its answer)", rec
        if pane_working(worker_sess(name)):
            return "working", "Claude is still working (esc to interrupt on screen)", rec
        n = background_count(name)
        if not n:
            (worker_state_dir(name) / "bgstate.json").unlink(missing_ok=True)
            return "finished", "", rec
        idle = background_idle(name)
        if idle == "cpu":                                 # the pane has been silent for BG_DONE_AFTER: the turn is over, look at what still runs
            return "finished", f"done ({n} background shell(s) still running, still using CPU)", rec
        if idle:                                          # a server left running: the turn ended and nothing happens any more
            return "finished", f"done ({n} background shell(s) still running)", rec
        return "working", f"waiting on {n} background shell(s) (a process is using CPU, or the pane just changed; Claude is woken when they end)", rec
    if txt.startswith("waiting"):
        screen = tmux("capture-pane", "-p", "-e", "-t", f"={worker_sess(name)}:", check=False).stdout
        q = pane_question(screen)
        if status_line_working(screen) or not q:        # the Notification state stays until PostToolUse: a long command after a permission prompt is work, not a stuck Claude
            return "working", "a permission prompt was answered; Claude is running a command" if not q else "Claude is running (esc to interrupt on screen)", rec
        return "blocked", txt[len("waiting"):].strip() + (f": {q}" if q else ""), rec
    if not session_exists(worker_sess(name)):
        return "ended", "its session is gone", rec
    if pane_dead(worker_sess(name)):
        return "dead", "its pane is back at the shell: Claude is not running", rec
    q, age = worker_question(name)
    if q and age >= STUCK_AFTER:
        return "blocked", f"Claude Code asks: {q}", rec
    if not rec.get("prompted") and not (worker_state_dir(name) / "session_id").exists() and time.time() - rec.get("time", 0) >= PROMPT_WAIT and not pane_working(worker_sess(name)):
        return "blocked", f"Claude has not taken its prompt {fmt_age(time.time() - rec.get('time', 0))} after the start" + (f"; it asks: {q}" if q else ""), rec
    return "working", "", rec


def report_slot(f):
    """The slot label in a report's file name (`<time>-<slug>@LABEL.md`), '' for the default worker's."""
    stem = Path(f).stem
    return stem.partition("@")[2]


def newest_report(spec, since=0):
    """The newest report of this worker (a slot's carry @LABEL in their name; the default worker's do not) written at or after `since`."""
    label = split_slot(spec)[1]
    try:
        fs = [f for f in reports_dir(spec).glob("*.md") if f.stat().st_mtime >= since and report_slot(f) == label]
        return max(fs, key=lambda f: f.stat().st_mtime, default=None)
    except OSError:
        return None


def add_slot_worktree(path, spec):
    """git fetch, then a new worktree of the project at ~/.cache/hyperbeam-work/NAME-LABEL on a new branch NAME-LABEL (-2, -3... when that name is taken) from origin/main.
    -> (dir, branch). Exits when the folder exists or git fails."""
    wt = slot_worktree(spec)
    if wt.exists():
        sys.exit(f"hyperbeam work: {wt} exists already (a worktree of an earlier {spec} worker?). `git worktree list` in the project shows it; remove it with `git worktree remove {wt}` once it is committed and pushed.")
    _g(path, "fetch", "-q", "origin")
    base = f"{sanitize(split_slot(spec)[0])}-{split_slot(spec)[1]}"
    branch, n = base, 1
    while _g(path, "rev-parse", "--verify", "-q", f"refs/heads/{branch}")[0] == 0 or _g(path, "rev-parse", "--verify", "-q", f"refs/remotes/origin/{branch}")[0] == 0:
        n += 1
        branch = f"{base}-{n}"
    start = "origin/HEAD" if _g(path, "rev-parse", "--verify", "-q", "origin/main")[0] != 0 else "origin/main"
    wt.parent.mkdir(parents=True, exist_ok=True)
    r = _g(path, "worktree", "add", str(wt), "-b", branch, start)
    if r[0] != 0:
        sys.exit(f"hyperbeam work: git worktree add failed: {r[2] or r[1]}")
    return wt, branch


def cmd_work(a):
    """hyperbeam work NAME[:LABEL] PROMPT_FILE [--slot LABEL] [--model M]: make sure the user's session NAME runs, then start the worker `claude-NAME` (with a slot: `claude-NAME-LABEL`):
    a fresh Claude (no plan mode) with WORKER.md and the prompt, in the project's folder, or for a slot in its own git worktree (new branch from origin/main under
    ~/.cache/hyperbeam-work/NAME-LABEL) so two workers never edit one checkout. Asks nothing: start-check problems go to the top of the worker's prompt.
    One worker per slot."""
    name, label = split_slot(a.name)
    if getattr(a, "slot", None):
        if label and label != a.slot:
            sys.exit(f"hyperbeam work: {a.name} and --slot {a.slot} disagree")
        label = a.slot
    if label:
        check_label(label)
    spec = f"{name}:{label}" if label else name
    if not project_exists(name) or sanitize(name) == MENU:
        sys.exit(f"hyperbeam work: no project called {name} (try `hyperbeam scan`)")
    pf = Path(a.prompt_file).expanduser()
    if not pf.is_file():
        sys.exit(f"hyperbeam work: {pf} is not a file")
    sess, wsess = sanitize(name), worker_sess(spec)
    if session_exists(wsess):
        sys.exit(f"hyperbeam work: {spec} already has a worker ({wsess}): one worker per slot" + ("" if label else "; start a further one with --slot LABEL, which works in its own worktree") + ". "
                 f"`hyperbeam wait {spec}` waits for it, `hyperbeam close {spec}` ends it.")
    man = load_manifests().get(name)
    path = known_path(name)
    if not path.is_dir():
        sys.exit(f"hyperbeam work: {path} does not exist")
    if label and not (Path(path) / ".git").exists():
        sys.exit(f"hyperbeam work: {name} is not a git repository: a slot needs its own worktree")
    findings, notes = start_check(name, path)
    trust_folder(path)
    before = work_worktrees(path) if (Path(path) / ".git").exists() else []
    wt, branch, cwd, extra = None, None, path, ""
    if label:
        wt, branch = add_slot_worktree(path, spec)
        cwd = wt
        trust_folder(wt)
        extra = (f"You are the worker `{spec}`: your worktree {wt} is already made, on the new branch {branch} (from origin/main). Work and commit there, do not make another worktree; "
                 f"open the PR from {branch}. Background commands: `hyperbeam bg {spec} -- COMMAND...`.\n{SHARED_LINE}")
    elif running_slots(name):
        extra = SHARED_LINE
    if not session_exists(sess):
        os.environ["HB_STARTED_BY"] = "worker"             # the services this starts are the worker's: `close` stops them
        start_session(name, man, print, path=path, restore=load_layout(name), findings=findings, notes=notes)
        touch_opened(name)
    if not wait_for_claude(CLAUDE_FIND_WAIT):
        sys.exit("hyperbeam work: the `claude` command is not found on PATH (Claude Code may be updating itself); the worker was not started. Try again in a minute.")
    wd = worker_dir(spec)
    for f in ("session_id", "stuck.json", "bgstate.json"):
        (wd / f).unlink(missing_ok=True)
    (wd / "claude").write_text("working\n")             # a stale state of an earlier worker must not look like "finished"
    task = next((l.lstrip("# ").strip() for l in pf.read_text().splitlines() if l.strip()), "worker task")
    write_json_atomic(wd / "started.json", {"time": time.time(), "worktrees": before, "head": git_out(path, "rev-parse", "HEAD"), "refs": git_refs(path), "task": task, "prompt": str(pf),
                                                 "path": str(cwd), "slot": label, "worktree": str(wt) if wt else "", "branch": branch or ""})
    prompt = write_prompt(sess + (f"-{label}" if label else ""), worker_prompt_text(pf, findings, extra), plan=False)
    env = {"HB_WORKER": "1", "HB_STATE": str(wd), "HB_REPORTS": str(reports_dir(spec))}
    if label:
        env["HB_SLOT"] = label
    envargs = project_envargs(name, man, path, env)
    pane = new_pane(["new-session", "-d", "-s", wsess, "-n", "claude", "-x", "200", "-y", "50", "-c", str(cwd), *envargs])
    tmux("set-option", "-t", f"={wsess}", "detach-on-destroy", "off", check=False)
    if not launch_claude(pane, f'{claude_base(model=getattr(a, "model", None))}{worker_flags()} "$(cat {shlex.quote(str(prompt))})"'):
        tail = pane_tail(pane)
        tmux("kill-session", "-t", f"={wsess}", check=False)
        shutil.rmtree(wd, ignore_errors=True)               # not started: nothing may say "working"
        if wt:
            _g(path, "worktree", "remove", str(wt))         # the empty worktree made for it (no --force: nothing is in it)
        sys.exit(f"hyperbeam work: Claude did not start in {wsess} (the pane fell back to the shell, twice); the worker was not started. Last lines of the pane:\n{tail}")
    print(f"{spec}: worker started in the tmux session {wsess} ({len(findings)} start-check problems added to its prompt)"
          + (f"; worktree {wt}, branch {branch}" if wt else "") + f". `hyperbeam wait {spec}` waits for it; the report goes to {reports_dir(spec)}/")
    return 0


REPORT_GRACE = 90                                           # seconds `wait` gives the Stop hook to write the report after the state says finished


def cmd_wait(a):
    """hyperbeam wait NAME [NAME...] [--timeout S]: block until each worker's Claude has finished (the Stop hook's state), then print each report's path.
    Exit 0 all finished, 1 timeout, 2 a worker is blocked (a question, or a prompt unanswered for BLOCKED_GRACE seconds), its session ended, it died (pane back at the shell)
    or it finished but no report appeared (then the pane's last lines and the transcript path are printed)."""
    deadline = time.time() + a.timeout if a.timeout else None
    pending, code, seen, asking, screens = list(dict.fromkeys(a.names)), 0, {}, {}, {}
    for n in pending:
        if worker_state(n)[0] == "none":
            sys.exit(f"hyperbeam wait: {n} has no worker")
    while pending:
        for n in list(pending):
            st, detail, rec = worker_state(n)
            sig = pane_tail(f"={worker_sess(n)}:", 50)
            if n not in screens:
                screens[n] = (sig, time.time() - pane_quiet(worker_sess(n)))
            elif screens[n][0] != sig:
                screens[n] = (sig, time.time())
            if st == "blocked" and detail.startswith("needs your input"):
                if time.time() - asking.setdefault(n, time.time()) < BLOCKED_GRACE:
                    continue                                # a prompt Claude Code may block by itself and move on from: keep waiting
            else:
                asking.pop(n, None)
            rep = newest_report(n, rec.get("sent", rec.get("time", 0))) if st in ("finished", "ended", "blocked", "dead") else None
            if st == "working" or (st == "finished" and not rep and time.time() - seen.setdefault(n, time.time()) < REPORT_GRACE):
                continue                                    # the report is written just after the state: give it a moment
            pending.remove(n)
            if st in ("blocked", "ended", "dead"):
                code = max(code, 2)
            if st == "dead":
                print(f"{n}: the worker died: Claude is not running in {worker_sess(n)} (its pane is at the shell). Last lines of the pane:\n{pane_tail(f'={worker_sess(n)}:', 15)}", flush=True)
            if st == "blocked":
                print(f"{n}: the worker is stuck: {detail}. Nothing was answered for it. Last lines of the pane:\n{pane_tail(f'={worker_sess(n)}:', 15)}", flush=True)
            if st == "finished" and not rep:
                code = max(code, 2)                         # the report write failed, or never ran: the manager must look
                try:
                    tp = (worker_state_dir(n) / "transcript").read_text().strip()
                except OSError:
                    tp = ""
                print(f"{n}: no report appeared {REPORT_GRACE:.0f} s after the worker finished. Last lines of the pane:\n{pane_tail(f'={worker_sess(n)}:', 15)}\ntranscript: {tp or '(unknown)'}", flush=True)
                continue
            print(f"{n}: {rep or '(no report: worker ' + st + (': ' + detail if detail else '') + ')'}" + (f" ({detail})" if rep and st == "finished" and detail else ""), flush=True)
        if pending:
            if deadline and time.time() > deadline:
                print("hyperbeam wait: timeout; still working: " + ", ".join(f"{n} (pane last changed {fmt_age(time.time() - screens[n][1])} ago)" for n in pending), file=sys.stderr)
                return 1
            time.sleep(WAIT_POLL)
    return code


def cmd_send(a):
    """hyperbeam send NAME FILE|-: paste the text (a file, or stdin for -) into the worker's Claude as one bracketed paste and Enter: the manager's review feedback.
    Only while that Claude waits (state finished); never while it works or sits at a prompt, where the paste would answer it. `wait` works after it as usual."""
    wsess = worker_sess(a.name)
    st, detail, rec = worker_state(a.name)
    if st == "none" or not session_exists(wsess):
        sys.exit(f"hyperbeam send: {a.name} has no worker")
    if st != "finished":
        sys.exit(f"hyperbeam send: the worker of {a.name} is not waiting ({st}{': ' + detail if detail else ''}); `hyperbeam wait {a.name}` first")
    text = sys.stdin.read() if a.file == "-" else Path(a.file).expanduser().read_text()
    if not text.strip():
        sys.exit("hyperbeam send: nothing to send")
    pane = f"={wsess}:"
    sf = worker_dir(a.name) / "started.json"
    try:
        rec = read_json_retry(sf)                           # read again just before the write: the hooks write this file too (reported, prompted)
    except (OSError, ValueError):
        pass
    rec["sent"] = time.time()                               # `wait` takes only reports written after this one, and a finished state only after Claude took the prompt (rec["prompted"])
    write_json_atomic(sf, rec)
    for f in ("stuck.json", "bgstate.json"):                # the clocks of the last round: a new round starts them again
        (worker_dir(a.name) / f).unlink(missing_ok=True)
    (worker_dir(a.name) / "claude").write_text("working\n")  # until its hook says so, it is not finished
    tmux("set-buffer", "-b", "hb-send", "--", text.strip())
    tmux("paste-buffer", "-p", "-d", "-b", "hb-send", "-t", pane)
    time.sleep(0.5)                                         # let Claude's input take the paste before Enter
    tmux("send-keys", "-t", pane, "Enter")                  # last: a fast Claude's Stop hook must not be overwritten by this "working"
    print(f"{a.name}: sent {len(text.strip())} characters; `hyperbeam wait {a.name}` waits for the answer")
    return 0


def proc_table():
    """{pid: (ppid, pgrp, state, starttime)} of every process, from /proc."""
    out = {}
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        try:
            f = (d / "stat").read_text().rsplit(")", 1)[1].split()
            out[int(d.name)] = (int(f[1]), int(f[2]), f[0], f[19])
        except (OSError, IndexError, ValueError):
            pass
    return out


def descendants(roots, table):
    """The pids under `roots` (themselves included) in the process table."""
    kids = {}
    for pid, (pp, *_r) in table.items():
        kids.setdefault(pp, []).append(pid)
    seen, todo = set(), [r for r in roots if r in table]
    while todo:
        p = todo.pop()
        if p not in seen:
            seen.add(p)
            todo += kids.get(p, [])
    return seen


def stop_pids(table_pids, groups=False, wait=3.0, check=None):
    """SIGTERM, then SIGKILL after `wait` seconds, for {pid: starttime} (a pid whose start time changed is a reused pid and is left alone). With groups=True each
    pid is a process-group leader and the whole group goes. -> how many were stopped."""
    def live():
        t = proc_table()
        if groups:
            return {p for p, st in table_pids.items() if any(g == p and s != "Z" for _, g, s, _x in t.values()) and (p not in t or t[p][3] == st)}
        return {p for p, st in table_pids.items() if p in t and t[p][3] == st and t[p][2] != "Z"}
    todo = live()
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for p in todo:
            if check and not check(p):
                continue
            try:
                (os.killpg if groups else os.kill)(p, sig)
            except OSError:
                pass
        end = time.time() + (wait if sig == signal.SIGTERM else 1)
        while time.time() < end and live():
            time.sleep(0.1)
        todo = live()
        if not todo:
            break
    return len(table_pids) - len(todo)


def cmd_bg(a):
    """hyperbeam bg NAME -- COMMAND...: the workers' way to start a server or any background command. It runs detached in a process group of its own (output in the
    worker's folder, bg-N.log) and is recorded, so `hyperbeam close NAME` stops it. Prints its pid and log."""
    cmd = [c for i, c in enumerate(a.cmd) if not (i == 0 and c == "--")]
    if not cmd:
        sys.exit("usage: hyperbeam bg NAME -- COMMAND...   (e.g. hyperbeam bg jambeam -- uv run jambeam --port 3951)")
    if not project_exists(split_slot(a.name)[0]):
        sys.exit(f"hyperbeam bg: no project called {a.name} (try `hyperbeam scan`)")
    wd = worker_dir(a.name)
    f = wd / "bg.json"
    try:
        recs = json.loads(f.read_text())
    except (OSError, ValueError):
        recs = []
    log = wd / f"bg-{len(recs) + 1}.log"
    with log.open("ab") as lf:
        try:
            p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=lf, stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as e:
            sys.exit(f"hyperbeam bg: cannot start {cmd[0]}: {e}")
    time.sleep(0.2)
    recs.append({"pid": p.pid, "start": proc_table().get(p.pid, (0, 0, "", ""))[3], "cmd": shlex.join(cmd), "log": str(log), "time": time.time()})
    f.write_text(json.dumps(recs))
    print(f"{a.name}: started pid {p.pid} (process group {p.pid}); log {log}; `hyperbeam close {a.name}` stops it")
    return 0


def pid_uid(pid):
    """The real uid of a process, from /proc/PID/status (None when it is gone or unreadable)."""
    try:
        for l in Path(f"/proc/{pid}/status").read_text().splitlines():
            if l.startswith("Uid:"):
                return int(l.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return None


def pid_comm(pid):
    try:
        return Path(f"/proc/{pid}/comm").read_text().strip()
    except OSError:
        return "?"


def listener_ports(pids):
    """{pid: [ports]} for the `pids` that hold a TCP socket in LISTEN state, from /proc/net/tcp{,6} and each /proc/PID/fd (no `ss`, no text output to parse)."""
    ports = {}
    for f in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            for l in Path(f).read_text().splitlines()[1:]:
                c = l.split()
                if c[3] == "0A":
                    ports[c[9]] = int(c[1].rsplit(":", 1)[1], 16)
        except (OSError, IndexError, ValueError):
            pass
    out = {}
    for p in pids:
        try:
            for fd in Path(f"/proc/{p}/fd").iterdir():
                t = os.readlink(fd)
                if t.startswith("socket:[") and t[8:-1] in ports:
                    out.setdefault(p, []).append(ports[t[8:-1]])
        except OSError:
            pass
    return {p: sorted(set(v)) for p, v in out.items()}


def protected_pid(pid, table, me):
    """Why a process must never be stopped by `close` (a string), or None: low pids (init, kernel threads), someone else's, hyperbeam itself and its ancestors, the
    services dashbeam/daybeam/hyperbeam-*, the manager's session."""
    if pid < 300:
        return "pid < 300"
    if pid in me:
        return "hyperbeam itself"
    if pid_uid(pid) != os.getuid():
        return "not the user's"
    try:
        cg = Path(f"/proc/{pid}/cgroup").read_text()
        if re.search(r"/(dashbeam|daybeam|hyperbeam)[^/]*\.service", cg):
            return "a hyperbeam/dashbeam/daybeam service"
        args = [a for a in Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace").split("\0")[:3] if a]
    except OSError:
        return "unreadable"
    if any(os.path.basename(a).startswith("hyperbeam") for a in args):
        return "a hyperbeam process"
    return None


def stop_worker_processes(name, pane_pids, say=lambda m: None, dry_run=False):
    """`close`: stop what the worker started: the `hyperbeam bg` commands (process group kill), then every process that is a descendant of
    the worker's session panes (`pane_pids`, taken before the session was killed) or carries the worker's HB_STATE in its environment (reparented to init).
    Every pid is checked first and again right before its signal: the user's own, >= 300, not hyperbeam/the manager/dashbeam/daybeam, and still tied to the worker
    (below a pane root or the HB_STATE tag in /proc/PID/environ). dry_run: say what would be stopped, signal nothing. -> how many."""
    wd = worker_dir(name)
    try:
        recs = json.loads((wd / "bg.json").read_text())
    except (OSError, ValueError):
        recs = []
    recs = [r for r in recs if isinstance(r.get("pid"), int) and r["pid"] >= 300 and pid_uid(r["pid"]) in (None, os.getuid())]
    if dry_run:
        for r in recs:
            say(f"would stop background command: {r['cmd']}")
        n = len(recs)
    else:
        n = stop_pids({r["pid"]: r["start"] for r in recs}, groups=True)
        for r in recs:
            say(f"stopped background command: {r['cmd']}")
    me = {os.getpid(), os.getppid(), 1}
    try:                                                    # the manager's session and the caller's ancestors are never the worker's
        t0 = proc_table()
        up = os.getpid()
        while up in t0 and up > 1:
            me.add(up)
            up = t0[up][0]
        mgr = {int(x) for x in tmux("list-panes", "-s", "-t", "=manager", "-F", "#{pane_pid}", check=False).stdout.split()}
        me |= descendants(mgr, t0)
    except Exception:
        pass
    tag = f"HB_STATE={wd}".encode()
    roots = {p for p in pane_pids if p >= 300}

    def tied(pid, table):
        """Re-read now: below a pane root in the current process table, or the HB_STATE tag in /proc/PID/environ."""
        if pid in descendants(roots, table):
            return True
        try:
            return tag in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
        except OSError:
            return False

    def ok(pid):
        table = proc_table()
        return pid in table and protected_pid(pid, table, me) is None and tied(pid, table)

    table = proc_table()
    mine = {p for p in table if tied(p, table)}
    srv = {p: v for p, v in listener_ports(mine).items() if protected_pid(p, table, me) is None}
    def depth(p):
        d = 0
        while p in table and d < 100:
            p, d = table[p][0], d + 1
        return d

    # servers and quiet background shells alike; not the panes' own roots (the session kill did that), children before parents (a parent's death would untie them)
    victims = {p: table[p][3] for p in sorted((mine | descendants(srv, table)) - roots, key=depth, reverse=True) if protected_pid(p, table, me) is None and ok(p)}
    for p in sorted(victims):
        port = f" (port {', '.join(map(str, srv[p]))})" if p in srv else ""
        say(f"{'would stop' if dry_run else 'stopped'} {p} {pid_comm(p)}{port}")
    if victims and not dry_run:
        stop_pids(victims, check=ok)
    return n + len(victims)


def lab_runs_of(runs, name, only=None):
    """The lab runs that belong to project NAME: its copy (`NAME`) and its worktrees' copies (`NAME--folder`). only: just that lab project (a slot's worktree copy)."""
    if only:
        return [r for r in runs if r.get("project") == only]
    return [r for r in runs if r.get("project") == name or str(r.get("project", "")).startswith(name + "--")]


def lab_project_of(worktree):
    """The lab copy's name of a slot's worktree (`NAME--FOLDER`, see lab.py), or '' without one."""
    return lab_copy_name(Path(worktree)) if worktree else ""


def stop_worker_lab_runs(name, say, dry_run=False, only=None):
    """Stop the project's active lab runs (what they started too), say which. Nothing when the lab is not usable (inside it, not set up). -> how many."""
    if lab_ready():
        return 0
    mine = lab_runs_of(lab_runs(), name, only=only)
    for r in mine:
        say(f"lab run {r['id']} ({r['project']}, {fmt_age(time.time() - r.get('start', time.time()))}): {r.get('why') or 'no why'}" + (" (would be stopped)" if dry_run else ""))
    if mine and not dry_run:
        res = lab_py("stopids", *[r["id"] for r in mine]) or {}
        say(f"stopped {len(res.get('stopped', []))} lab run(s) ({res.get('killed', 0)} processes)")
        return len(res.get("stopped", []))
    return len(mine)


def cmd_close(a):
    """hyperbeam close NAME: end the worker session claude-NAME. Never the user's session NAME. The worktrees the worker added under ~/.cache/hyperbeam-work are removed
    (with --force: screenshots, .venv) when nothing is uncommitted and no commit exists only there; the others are listed."""
    left = []
    base, label = split_slot(a.name)
    wsess = worker_sess(a.name)
    if not session_exists(wsess):
        sys.exit(f"hyperbeam close: {a.name} has no worker")
    if tmux("show-environment", "-t", f"={wsess}", "HB_WORKER", check=False).stdout.strip() != "HB_WORKER=1":
        sys.exit(f"hyperbeam close: the session {wsess} is not a worker (no HB_WORKER); not touching it")
    st, _, rec = worker_state(a.name)
    dry = getattr(a, "dry_run", False)
    if st == "finished" and not newest_report(a.name, rec.get("sent", rec.get("time", 0))) and not dry and not getattr(a, "force", False):
        for _ in range(10):                                 # the Stop hook may be writing it right now: look again for a few seconds before refusing
            time.sleep(1)
            st, _, rec = worker_state(a.name)
            if st != "finished" or newest_report(a.name, rec.get("sent", rec.get("time", 0))):
                break
    if not dry and not getattr(a, "force", False) and (st == "working" or (st == "finished" and not newest_report(a.name, rec.get("sent", rec.get("time", 0))))):
        sys.exit(f"hyperbeam close: the worker of {a.name} is {'still working' if st == 'working' else 'finished but has no report yet'}; `hyperbeam wait {a.name}` first, or close --force")
    try:
        pane_pids = {int(x) for x in tmux("list-panes", "-s", "-t", f"={wsess}", "-F", "#{pane_pid}", check=False).stdout.split()}
    except Exception:
        pane_pids = set()
    if dry:                                                 # nothing is touched: the processes `close` would stop, with their ports
        n = stop_worker_processes(a.name, pane_pids, lambda m: print(f"  {m}"), dry_run=True)
        stop_worker_lab_runs(base, lambda m: print(f"  {m}"), dry_run=True, only=lab_project_of(rec.get("worktree")) if label else None)
        print(f"{a.name}: dry run, {n} process(es) would be stopped; the session {wsess}, services and worktrees were not touched")
        return 0
    tmux("kill-session", "-t", f"={wsess}", check=False)
    try:                                                    # lab runs of this project (and its worktree copies): demo servers left behind fill the machine
        stop_worker_lab_runs(base, lambda m: print(f"  {m}"), only=lab_project_of(rec.get("worktree")) if label else None)
    except Exception:
        pass
    try:                                                    # what the worker started with `hyperbeam bg`, and servers it left listening
        stop_worker_processes(a.name, pane_pids, lambda m: print(f"  {m}"))
    except Exception:
        pass
    try:                                                    # services the worker's `work` started go down; the user's stay
        if not label:
            stop_worker_services(a.name, load_manifests().get(a.name) or {}, lambda m: print(f"  {m}"))
    except Exception:
        pass
    rec = worker_state(a.name)[2]                           # read before the worker's folder goes: its refs at the start say which branches are the worker's
    shutil.rmtree(worker_state_dir(a.name), ignore_errors=True)
    try:                                                    # the worktrees the worker added go with it; quietly, never a reason to fail
        path = known_path(base)
        if (Path(path) / ".git").exists() and rec.get("worktrees") is not None:
            left = clean_worker_worktrees(path, set(rec["worktrees"]), keep=live_slot_worktrees(base), only={rec["worktree"]} if label and rec.get("worktree") else None)
    except Exception:
        left = []
    print(f"{a.name}: worker closed (reports stay in {reports_dir(a.name)}/)")
    for what, why in left:                                  # unmerged or with unpushed commits: not touched, the manager decides
        print(f"  left in place: {what} ({why})")
    return 0


def work_worktrees(path):
    """Directories (str) of the repo's worktrees under ~/.cache/hyperbeam-work, as `git worktree list` has them now (the main checkout is never in it)."""
    return [str(d) for d, _ in work_worktree_info(path)]


def work_worktree_info(path):
    """[(dir, branch or None)] of the linked worktrees under WORK_ROOT."""
    root, out, block = WORK_ROOT.resolve(), [], None
    for line in _g(path, "worktree", "list", "--porcelain")[1].splitlines() + [""]:
        if line.startswith("worktree "):
            block = {"dir": Path(line[9:])}
        elif line.startswith("branch ") and block:
            block["branch"] = line[7:].removeprefix("refs/heads/")
        elif line == "" and block:
            d = block["dir"]
            if root in d.resolve().parents:
                out.append((d, block.get("branch")))
            block = None
    return out


def other_worktrees(path):
    """Linked worktrees of the repo outside WORK_ROOT (the main checkout excluded)."""
    root, out, first = WORK_ROOT.resolve(), [], True
    for line in _g(path, "worktree", "list", "--porcelain")[1].splitlines():
        if line.startswith("worktree "):
            d = Path(line[9:])
            if not first and root not in d.resolve().parents:
                out.append(d)
            first = False
    return out


def live_slot_worktrees(name):
    """Worktree folders (str) of the project's running slot workers: no other worker's close or `status` may touch them."""
    out = set()
    for l in running_slots(name):
        try:
            w = json.loads((worker_state_dir(f"{name}:{l}") / "started.json").read_text()).get("worktree")
        except (OSError, ValueError):
            w = None
        if w:
            out.add(w)
    return out


def clean_worker_worktrees(path, before, keep=(), only=None):
    """Remove the worktrees under WORK_ROOT that are not in `before` (the list at `work` time) when it is safe: nothing uncommitted (untracked files count; ignored ones
    such as .venv do not) and no commit reachable only from it. `git worktree remove --force`, because of those ignored files. Worktrees outside WORK_ROOT (not in
    `before`) are never touched, only listed. Returns [(dir, why kept)]."""
    _g(path, "fetch", "-q", "--prune", "origin")
    left = [(str(d), "outside ~/.cache/hyperbeam-work") for d in other_worktrees(path) if str(d) not in before] if not only else []
    for d, b in work_worktree_info(path):
        if str(d) in before or str(d) in keep or (only and str(d) not in only):
            continue
        if _g(d, "status", "--porcelain")[1]:
            left.append((str(d), "has uncommitted changes"))
        elif _g(d, "rev-list", "--count", "HEAD", "--not", "--remotes")[1] != "0":
            left.append((str(d), "has commits that are on no remote branch"))
        else:
            r = _g(path, "worktree", "remove", "--force", str(d))
            if r[0] != 0:
                left.append((str(d), r[2]))
                continue
            p = d.parent
            while p != WORK_ROOT.resolve() and WORK_ROOT.resolve() in p.parents and p.is_dir() and not any(p.iterdir()):
                p.rmdir()
                p = p.parent
    _g(path, "worktree", "prune")
    return left


def worker_word(st, detail):
    """How `status` names a worker's state: a blocked one is "stuck", with what it waits on."""
    return f"stuck ({detail})" if st == "blocked" else st


def stuck_workers(name):
    """[{worker, why}] of the project's workers that are blocked (`status --json`)."""
    states = [(spec, *worker_state(spec)[:2]) for spec in running_workers(name)]
    return [{"worker": spec, "why": detail} for spec, st, detail in states if st == "blocked"]


def human_size(n):
    for u in ("B", "KB", "MB", "GB"):
        if n < 1000 or u == "GB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1000


def dir_size(d):
    """Bytes on disk under d (`du`, the worktree's .venv and node_modules included); 0 when it cannot be read."""
    r = subprocess.run(["du", "-sB1", "--", str(d)], capture_output=True, text=True)
    try:
        return int(r.stdout.split()[0])
    except (IndexError, ValueError):
        return 0


def worktree_state(d, b):
    """(why it is still there, removable): one `git status` per worktree. Dirty beats unpushed beats unmerged; removable = clean and nothing only local
    (a branch that is not merged is removable when it is pushed: the PR has it)."""
    rc, st, _ = _g(d, "status", "--porcelain")
    if st:
        return f"dirty: {len(st.splitlines())} files", False
    n = _g(d, "rev-list", "--count", "HEAD", "--not", "--remotes")[1]
    if n not in ("0", ""):
        return f"not pushed: {n} commits on no remote branch", False
    if not b:
        return "no branch (detached HEAD)", True
    main = _g(d, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")[1] or "origin/main"
    if _g(d, "merge-base", "--is-ancestor", "HEAD", main)[0] != 0:
        return f"branch {b} not merged", True
    return f"branch {b} merged, clean", True


def clean_orphan_worker_dirs(names, run_set):
    """The `worker-LABEL` state folders of slot workers whose tmux session is gone: removed when the slot's report exists (`reports/*@LABEL.md`), listed
    when it does not. -> ([removed dirs], [kept dirs])."""
    gone, kept = [], []
    for n in names:
        try:
            dirs = sorted(d for d in project_dir(n).glob("worker-*") if d.is_dir())
        except OSError:
            continue
        for d in dirs:
            label = d.name[len("worker-"):]
            if not label or worker_sess(f"{n}:{label}") in run_set:
                continue
            if any(reports_dir(n).glob(f"*@{label}.md")):
                shutil.rmtree(d, ignore_errors=True)
                gone.append(d)
            else:
                kept.append(d)
    return gone, kept


def cmd_status(a):
    """hyperbeam status: which project sessions run, and each worker's state. --json: one object per project (dashbeam's Projects tab)."""
    if getattr(a, "json", False):
        print(json.dumps(status_json(), indent=1))
        return 0
    run_set = running_sessions()
    for r in scan():
        n = r["name"]
        w = worker_word(*worker_state(n)[:2]) if worker_sess(n) in run_set else ""
        slots = [l for l in running_slots(n) if worker_sess(f"{n}:{l}") in run_set]
        if sanitize(n) in run_set or w or slots:
            print(f"{n}: session running" + (f"; worker {w}" if w else "") if sanitize(n) in run_set or w else f"{n}: no session; slot worker(s) only")
            for l in slots:
                st, detail, rec = worker_state(f"{n}:{l}")
                print(f"  slot {l} ({worker_sess(f'{n}:{l}')}): worker {worker_word(st, detail)}" + (f", {rec['branch']}" if rec.get("branch") else "") + (f", {rec['worktree']}" if rec.get("worktree") else ""))
            man, now = load_manifests().get(n) or {}, time.time()
            for sv in man.get("service", []):
                rec, port = svc_records(n).get(sv["name"]), svc_port(man, sv)
                if rec and port and port_open(port):
                    print(f"  {sv['name']}: started by {rec.get('by')}, idle {fmt_age(now - rec.get('seen', now))}" + (", kept running" if man.get("keep_running") else ""))
    rows = scan()
    gone, kept = clean_orphan_worker_dirs([r["name"] for r in rows], run_set)
    for d in gone:
        print(f"removed worker state {d} (its session is gone, its report exists)")
    for d in kept:
        print(f"orphan worker state {d}: its session is gone and it has no report; look: ls {d}")
    stale = []                                              # worktrees under ~/.cache/hyperbeam-work of a project with no worker running
    for r in rows:
        if r.get("git") and (Path(r["path"]) / ".git").exists():
            live = live_slot_worktrees(r["name"]) if worker_sess(r["name"]) in run_set or running_slots(r["name"]) else set()
            for d, b in work_worktree_info(r["path"]):
                if worker_sess(r["name"]) in run_set or str(d) in live:
                    continue
                stale.append((r["name"], d, b))
    with cf.ThreadPoolExecutor(8) as ex:                    # one git status and one du per worktree, side by side
        facts = list(ex.map(lambda x: (worktree_state(x[1], x[2])[0], dir_size(x[1])), stale))
    for (name, d, b), (why, size) in zip(stale, facts):
        print(f"stale worktree: {d} ({name}, {b or 'detached'}; no worker running; {why}; {human_size(size)})")
    for r in rows:
        if r.get("git") and (Path(r["path"]) / ".git").exists():
            for d in ([] if worker_sess(r["name"]) in run_set else other_worktrees(r["path"])):
                print(f"left in place: {d} ({r['name']}; outside ~/.cache/hyperbeam-work)")
    return 0


def git_refs(path):
    """{ref: sha} of every local branch and remote-tracking branch: taken when a worker starts, so its report lists only what it changed."""
    out = git_out(path, "for-each-ref", "--format=%(objectname) %(refname)", "refs/heads", "refs/remotes")
    return {l.split(" ", 1)[1]: l.split(" ", 1)[0] for l in out.splitlines() if " " in l}


def worker_commits(path, rec):
    """Commits on the branches the worker created or moved since it started (refs at the start against now), not what others merged meanwhile."""
    old = rec.get("refs")
    if old is None:                                         # started before refs were recorded
        return git_out(path, "log", "--oneline", "-n", "30", f"{rec['head']}..HEAD") if rec.get("head") else ""
    now = git_refs(path)
    lines = []
    for ref, sha in now.items():
        if ref.startswith("refs/heads/") and old.get(ref) != sha:
            lines += git_out(path, "log", sha, "-n", "30", "--format=%h %s [" + ref[len("refs/heads/"):] + "]", "--not", *old.values()).splitlines()
    return "\n".join(lines[:30])


def section(text, title):
    """The body of the `## title` section of a report, or ''."""
    m = re.search(r"^## " + re.escape(title) + r"\n\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    return m.group(1).strip() if m else ""


def worker_is_session(hook):
    """False only when the hook's session_id is known and differs from the one the worker's first prompt recorded ($HB_STATE/session_id)."""
    sid = hook.get("session_id")
    try:
        mine = (Path(os.environ.get("HB_STATE", "")) / "session_id").read_text().strip()
    except OSError:
        return True
    return not (sid and mine and sid != mine)


def cmd_worker_prompt(_):
    """The UserPromptSubmit hook of a worker: the first prompt records the Claude's session_id; later ones (also from a nested claude) change nothing."""
    try:
        sid = json.loads(sys.stdin.read() or "{}").get("session_id")
    except ValueError:
        sid = None
    f = Path(os.environ.get("HB_STATE", "")) / "session_id"
    if sid and not f.exists() and f.parent.is_dir():
        f.write_text(sid)
    if not worker_is_session({"session_id": sid}):
        return 0                                             # a nested claude -p
    sf = f.parent / "started.json"
    try:
        rec = read_json_retry(sf)
        rec["prompted"] = time.time()                        # `wait` trusts "finished" after `send` only once a prompt came in after it
        write_json_atomic(sf, rec)
    except (OSError, ValueError):
        pass
    return 0


def cmd_worker_report(_):
    """The Stop hook of a worker (HB_WORKER=1): <HB_REPORTS>/<date-time>-<slug>.md with the task, Claude's final message, branch, commits on the branches the
    worker created or moved, the PR URL and the transcript path. One report per worker run: a later Stop (after `send`) rewrites it, keeping the earlier final
    messages under "Earlier rounds". Reads the hook input (JSON) on stdin."""
    try:
        hook = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        hook = {}
    d = os.environ.get("HB_REPORTS")
    if not d:
        return 0
    if not worker_is_session(hook):                          # a nested `claude -p` of the worker: not the worker finishing
        return 0
    try:
        (Path(os.environ.get("HB_STATE", "")) / "claude").write_text("waiting finished responding\n")
    except OSError:
        pass
    try:                                                     # `wait` names it when no report follows
        (Path(os.environ.get("HB_STATE", "")) / "transcript").write_text(hook.get("transcript_path") or "")
    except OSError:
        pass
    sf = Path(os.environ.get("HB_STATE", "")) / "started.json"
    try:
        rec = read_json_retry(sf)
    except (OSError, ValueError):
        rec = {}
    path = rec.get("path") or hook.get("cwd") or os.getcwd()
    tp = hook.get("transcript_path") or ""
    msg = ""
    try:
        msg = last_assistant_message(tp, every=True) if tp else ""
    except OSError:
        pass
    msg = msg or hook.get("last_assistant_message") or "(no final message found)"
    branch = git_out(path, "rev-parse", "--abbrev-ref", "HEAD") or "-"
    commits = worker_commits(path, rec)
    pr = next(iter(re.findall(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+", msg)), "none")
    if pr == "none" and branch not in ("-", "HEAD", "main") and shutil.which("gh"):   # the message does not name it: ask GitHub by the branch
        try:
            r = subprocess.run(["gh", "pr", "list", "--head", branch, "--state", "all", "--json", "url", "-q", ".[0].url"], cwd=path, capture_output=True, text=True,
                               timeout=20, stdin=subprocess.DEVNULL)
            pr = r.stdout.strip() or "none"
        except (OSError, subprocess.SubprocessError):
            pass
    task = rec.get("task") or "worker task"
    slug = re.sub(r"[^a-z0-9]+", "-", task.lower()).strip("-")[:40] or "report"
    Path(d).mkdir(parents=True, exist_ok=True)
    slot = os.environ.get("HB_SLOT", "")
    f = Path(d) / (rec.get("report") or f"{time.strftime('%Y-%m-%d-%H%M%S')}-{slug}{'@' + slot if slot else ''}.md")
    earlier = ""
    if f.is_file():                                         # this run's report exists: a send round pushes the old final message down, a repeated Stop replaces it
        old = f.read_text()
        earlier = section(old, "Earlier rounds")
        if rec.get("sent", 0) > rec.get("reported", 0):
            earlier = (section(old, "Claude's final message") + ("\n\n---\n\n" + earlier if earlier else "")).strip()
    started = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(rec["time"])) if rec.get("time") else "-"
    f.write_text(f"# {task}\n\n- project: {os.environ.get('HB_PROJECT', '-')}{' (slot ' + slot + ')' if slot else ''}\n- started: {started}\n- finished: {time.strftime('%Y-%m-%d %H:%M:%S')}\n- branch: {branch}\n- PR: {pr}\n"
                 f"- transcript (the long form): {tp or '-'}\n\n## Claude's final message\n\n{msg.strip()}\n\n"
                 + (f"## Earlier rounds\n\n{earlier}\n\n" if earlier else "") + "## Commits since the worker started\n\n" + (commits or "none") + "\n")
    if rec:
        try:
            rec = read_json_retry(sf)                        # again: `send` may have written "sent" while the git calls above ran
            rec.update(report=f.name, reported=time.time())
            write_json_atomic(sf, rec)
        except (OSError, ValueError):
            pass
    return 0


# ---------- `hyperbeam reports`: what the workers did and what it cost ----------
def transcript_stats(tp):
    """(input+cache creation tokens, cache read tokens, output tokens, API calls, active minutes) of a conversation file. One API message is several
    records sharing an id: counted once. Active time: the gaps between records, those over 10 minutes (waiting for the user) removed."""
    msgs, stamps = {}, []
    try:
        lines = Path(tp).read_text(errors="replace").splitlines()
    except OSError:
        return None
    for line in lines:
        try:
            o = json.loads(line)
        except ValueError:
            continue
        ts = o.get("timestamp")
        if isinstance(ts, str):
            try:
                stamps.append(datetime.datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp())
            except ValueError:
                pass
        m = o.get("message") or {}
        if o.get("type") == "assistant" and isinstance(m, dict) and m.get("usage"):
            msgs[m.get("id") or f"anon{len(msgs)}"] = m["usage"]
    u = list(msgs.values())
    stamps.sort()
    active = sum(b - a for a, b in zip(stamps, stamps[1:]) if b - a <= 600)
    return (sum(x.get("input_tokens", 0) + x.get("cache_creation_input_tokens", 0) for x in u), sum(x.get("cache_read_input_tokens", 0) for x in u),
            sum(x.get("output_tokens", 0) for x in u), len(u), active / 60)


def parse_report(f):
    """A report file as a dict (task, project, started, finished, branch, pr, commits, transcript: strings; commits a count), or None if it is not one."""
    text = Path(f).read_text(errors="replace")
    if not text.startswith("# "):
        return None
    field = lambda k: (re.search(r"^- " + k + r"[^:\n]*: (.*)$", text, re.M) or [None, ""])[1].strip()
    c = section(text, "Commits since the worker started")
    return dict(file=Path(f), task=text.splitlines()[0][2:].strip(), project=field("project"), started=field("started"), finished=field("finished"), branch=field("branch"),
                pr=field("PR"), transcript=field("transcript"), commits=0 if c in ("", "none") else len(c.splitlines()))


def cached_transcript_stats(paths):
    """{path: transcript_stats(path)} for the paths, parsing only the files whose mtime or size changed since the last run (`transcript-stats.json` in the data folder)."""
    f = DATA_DIR / "transcript-stats.json"
    try:
        cache = json.loads(f.read_text())
    except (OSError, ValueError):
        cache = {}
    out, fresh = {}, {}
    for p in set(paths):
        try:
            stt = os.stat(p)
        except OSError:
            out[p] = None
            continue
        key = [stt.st_mtime_ns, stt.st_size]
        c = cache.get(p)
        if c and c[0] == key:
            out[p] = tuple(c[1]) if c[1] else None
        else:
            out[p] = transcript_stats(p)
        fresh[p] = [key, list(out[p]) if out[p] else None]
    if fresh != cache:
        try:
            f.parent.mkdir(parents=True, exist_ok=True)
            tmp = f.with_suffix(".tmp")
            tmp.write_text(json.dumps(fresh))
            tmp.replace(f)
        except OSError:
            pass
    return out


REFACTOR_WORDS = re.compile(r"refactor|cleanup|clean-up|audit", re.I)


def report_time(r):
    try:
        return datetime.datetime.strptime(r["finished"][:19], "%Y-%m-%d %H:%M:%S" if len(r["finished"]) > 16 else "%Y-%m-%d %H:%M").timestamp()
    except ValueError:
        return 0


def cmd_reports(a):
    """hyperbeam reports [--since DATE] [--since-refactor] [NAME...]: one row per worker report with what it cost, and a total. --since-refactor = reports
    after the last one whose task mentions refactor, cleanup or audit (a word match on the task's first line)."""
    names = {sanitize(n) for n in a.names}
    reps = []
    for f in (DATA_DIR / "projects").glob("*/reports/*.md"):
        try:
            r = parse_report(f)
        except OSError:
            continue
        if r and (not names or sanitize(r["project"]) in names):
            reps.append(r)
    reps.sort(key=report_time)
    if a.since_refactor:
        marks = [report_time(r) for r in reps if REFACTOR_WORDS.search(r["task"])]
        if marks:
            reps = [r for r in reps if report_time(r) > marks[-1]]
    if a.since:
        reps = [r for r in reps if r["finished"][:10] >= a.since]
    runs = read_lab_runs()
    stats = cached_transcript_stats([r["transcript"] for r in reps if r["transcript"] not in ("", "-")])
    for r in reps:
        r["stats"] = stats.get(r["transcript"])
        try:
            t0 = datetime.datetime.strptime(r["started"], "%Y-%m-%d %H:%M:%S").isoformat() if r["started"] != "-" else None
        except ValueError:
            t0 = None
        t1 = datetime.datetime.fromtimestamp(report_time(r)).isoformat()
        r["lab"] = sum(x["seconds"] for x in runs if t0 and t0 <= x["time"] <= t1 and x["project"] == r["project"] and not (x.get("why") or "").startswith("tool test:"))
    k = lambda n: f"{n / 1000:.0f}k" if n >= 10000 else str(int(n))
    rows = [("date", "project", "task", "branch", "PR", "commits", "in+cc", "cache", "out", "calls", "min", "lab s")]
    tot = [0, 0, 0, 0, 0.0, 0.0, 0]
    for r in reps:
        s = r["stats"] or (0, 0, 0, 0, 0.0)
        pr = "#" + r["pr"].rsplit("/", 1)[-1] if r["pr"].startswith("http") else "-"
        rows.append((r["finished"][:16], r["project"], first_line(r["task"], 38), r["branch"][:24], pr, str(r["commits"]), k(s[0]), k(s[1]), k(s[2]), str(s[3]), f"{s[4]:.0f}", f"{r['lab']:.0f}"))
        for i in range(4):
            tot[i] += s[i]
        tot[4] += s[4]
        tot[5] += r["lab"]
        tot[6] += r["commits"]
    rows.append(("total", f"{len(reps)} reports", "", "", "", str(tot[6]), k(tot[0]), k(tot[1]), k(tot[2]), str(tot[3]), f"{tot[4]:.0f}", f"{tot[5]:.0f}"))
    wid = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    for r in rows:
        print("  ".join(c.ljust(w) if i in (1, 2, 3) else c.rjust(w) if i > 3 else c.ljust(w) for i, (c, w) in enumerate(zip(r, wid))).rstrip())
    return 0


# ---------- tidy: merged branches and worktrees (`hyperbeam tidy [NAME] [--yes]`, and `close` for the worktree part) ----------
WORK_ROOT = Path.home() / ".cache" / "hyperbeam-work"       # where workers' git worktrees live


def _g(path, *a):
    r = subprocess.run(["git", "-C", str(path), *a], capture_output=True, text=True)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def tidy_plan(path, worktrees_only=False, only=None, fetch=True):
    """What can go in one repo: {"local": [...], "remote": [...], "worktrees": [(dir, branch)], "skipped": [(what, why)], "main": ref}.
    Merged means an ancestor of origin/<default branch> (squash merges are not detected, so those stay). Nothing is deleted here.
    `only` (a set of branch names): worktrees of other branches are not looked at (`close`: only the closing worker's own)."""
    plan = dict(local=[], remote=[], worktrees=[], skipped=[], main=None)
    if fetch:
        _g(path, "fetch", "-q", "--prune", "origin")
    rc, head, _ = _g(path, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    default = head.split("/", 1)[1] if rc == 0 and "/" in head else "main"
    main = f"origin/{default}"
    if _g(path, "rev-parse", "--verify", "-q", main)[0] != 0:
        plan["skipped"].append((str(path), f"no {main}"))
        return plan
    plan["main"] = main
    merged = lambda ref: _g(path, "merge-base", "--is-ancestor", ref, main)[0] == 0
    pushed = lambda b: _g(path, "merge-base", "--is-ancestor", b, f"origin/{b}")[0] == 0     # origin/<b> exists and has everything of b
    current = _g(path, "symbolic-ref", "--short", "HEAD")[1]
    root = WORK_ROOT.resolve()
    taken = {}                                              # branch -> worktree dir, for the checked-out branches
    removing = set()
    block, d = {}, None
    for line in _g(path, "worktree", "list", "--porcelain")[1].splitlines() + [""]:
        if line.startswith("worktree "):
            block = {"dir": Path(line[9:])}
        elif line.startswith("branch "):
            block["branch"] = line[7:].removeprefix("refs/heads/")
        elif line == "detached":
            block["detached"] = True
        elif line == "" and block:
            d = block["dir"]
            b = block.get("branch")
            if b:
                taken[b] = d
            if root in d.resolve().parents and (only is None or b in only):
                if not b:
                    plan["skipped"].append((str(d), "worktree on a detached HEAD"))
                elif (dirty := _g(d, "status", "--porcelain")[1]):      # once per worktree
                    plan["skipped"].append((str(d), f"worktree has uncommitted changes: dirty, {len(dirty.splitlines())} files changed"))
                elif not (merged(b) or (worktrees_only and pushed(b))):     # `close` also takes a worktree whose branch is pushed (the PR is open)
                    plan["skipped"].append((str(d), f"branch {b} is not merged" + ("" if not worktrees_only else " or pushed") + (" (pictures branch)" if "pic" in b.lower() else "")))
                else:
                    plan["worktrees"].append((d, b))
                    removing.add(b)
            block = {}
    if worktrees_only:
        return plan
    for b in _g(path, "for-each-ref", "--format=%(refname:short)", "refs/heads")[1].splitlines():
        if b == default:
            continue
        if b == current:
            plan["skipped"].append((b, "checked out"))
        elif b in taken and b not in removing:
            plan["skipped"].append((b, f"checked out in {taken[b]}"))
        elif not merged(b):
            plan["skipped"].append((b, "not merged"))
        else:
            plan["local"].append(b)
    for r in _g(path, "for-each-ref", "--format=%(refname:short)", "refs/remotes/origin")[1].splitlines():
        b = r.removeprefix("origin/")
        if b in ("HEAD", "origin", default):
            continue
        if merged(r):
            plan["remote"].append(b)
        else:
            plan["skipped"].append((r, "not merged"))
    return plan


def tidy_apply(path, plan, say):
    for d, b in plan["worktrees"]:
        r = _g(path, "worktree", "remove", str(d))          # never --force: git itself refuses a dirty one
        say(f"  worktree {d}: " + ("removed" if r[0] == 0 else f"kept ({r[2]})"))
        p = d.parent
        while p != WORK_ROOT.resolve() and p != WORK_ROOT and WORK_ROOT in p.parents and p.is_dir() and not any(p.iterdir()):
            p.rmdir()                                       # fix/ after fix/x
            p = p.parent
    _g(path, "worktree", "prune")
    for b in plan["local"]:
        r = _g(path, "branch", "-d", b)
        say(f"  local {b}: " + ("deleted" if r[0] == 0 else f"kept ({r[2]})"))
    for b in plan["remote"]:
        r = _g(path, "push", "origin", "--delete", b)
        say(f"  remote {b}: " + ("deleted" if r[0] == 0 else f"kept ({r[2]})"))


def empty_work_dirs():
    if not WORK_ROOT.is_dir():
        return []
    return sorted((p for p in WORK_ROOT.rglob("*") if p.is_dir() and not any(p.iterdir())), key=lambda p: -len(p.parts))


def cmd_trust(a):
    """hyperbeam trust [NAME|--all]: set Claude's trust and external-imports keys to true for projects with a manifest, also over an explicit false; prints what changed."""
    mans = load_manifests()
    if a.name:
        if a.name not in mans:
            sys.exit(f"hyperbeam trust: {a.name} has no manifest")
        names = [a.name]
    elif a.all:
        names = sorted(mans)
    else:
        sys.exit("hyperbeam trust: give a project NAME or --all")
    for n in names:
        try:
            path = known_path(n)
        except Exception:
            path = None
        if not path or not Path(path).is_dir():
            print(f"{n}: no folder, skipped")
            continue
        print(f"{n}: " + ("set" if trust_folder(path, force=True) else "already set (or the config could not be written)"))


def tidy_held(name):
    """A project whose manifest says `hold = true`: its remote is never touched by tidy."""
    return bool((load_manifests().get(name) or {}).get("hold"))


def tree_newest(d, cutoff):
    """True when a file under d (not .git, node_modules, .venv: they change by installs) was changed after `cutoff` (epoch seconds); stops at the first."""
    for root, dirs, files in os.walk(d):
        dirs[:] = [x for x in dirs if x not in (".git", "node_modules", ".venv")]
        for f in files:
            try:
                if os.lstat(os.path.join(root, f)).st_mtime > cutoff:
                    return True
            except OSError:
                pass
    return False


def old_worktrees(rows, days, run_set):
    """Worktrees under WORK_ROOT with no worker whose last commit and last file change are older than `days`:
    -> [(project path, dir, branch, why, removable, bytes)], oldest first."""
    cutoff = time.time() - days * 86400
    cand = []
    for r in rows:
        if not (r.get("git") and (Path(r["path"]) / ".git").exists()):
            continue
        live = live_slot_worktrees(r["name"]) if worker_sess(r["name"]) in run_set or running_slots(r["name"]) else set()
        for d, b in work_worktree_info(r["path"]):
            if not (worker_sess(r["name"]) in run_set or str(d) in live):
                cand.append((r["path"], d, b))

    def one(c):
        path, d, b = c
        ct = _g(d, "log", "-1", "--format=%ct")[1]
        if (ct.isdigit() and int(ct) > cutoff) or tree_newest(d, cutoff):
            return None
        why, ok = worktree_state(d, b)
        return (path, d, b, why, ok, dir_size(d))
    with cf.ThreadPoolExecutor(8) as ex:
        return [x for x in ex.map(one, cand) if x]


def tidy_old(rows, days, yes, say):
    """`tidy --old DAYS`: old worktrees and loose files under WORK_ROOT. --yes removes the clean ones with nothing only local, and the old loose files."""
    found = old_worktrees(rows, days, running_sessions())
    say(f"{len(found)} worktrees under {WORK_ROOT} with no worker and nothing changed for {days} days")
    for path, d, b, why, ok, size in found:
        if ok:
            say(f"  removable {d} ({b or 'detached'}; {why}; {human_size(size)})")
            if yes:
                if _g(d, "status", "--porcelain")[1] or _g(d, "rev-list", "--count", "HEAD", "--not", "--remotes")[1] not in ("0", ""):
                    say("    kept: it changed while tidy looked")
                    continue
                r = _g(path, "worktree", "remove", "--force", str(d))      # checked clean just above; --force only for ignored files (.venv, node_modules)
                say("    " + ("removed" if r[0] == 0 else f"kept ({r[2]})"))
        else:
            say(f"  kept {d} ({b or 'detached'}; {why}; {human_size(size)}); look: git -C {d} status")
    if found:
        _g(found[0][0], "worktree", "prune")
    cutoff = time.time() - days * 86400
    loose = sorted(p for p in WORK_ROOT.iterdir() if p.is_file() and not p.is_symlink()) if WORK_ROOT.is_dir() else []
    if loose:
        say(f"{len(loose)} loose files in {WORK_ROOT} (deleted with --yes --old when older than {days} days):")
    for p in loose:
        old = p.stat().st_mtime < cutoff
        say(f"  {p.name} ({human_size(p.stat().st_size)}, {'old' if old else 'newer'})")
        if yes and old:
            p.unlink()
            say("    deleted")


def cmd_tidy(a):
    """hyperbeam tidy [NAME] [--yes] [--remote] [--verbose] [--no-fetch] [--old DAYS]: local only by default (merged local branches, clean merged worktrees, empty dirs under ~/.cache/hyperbeam-work).
    Remote branches only with --remote, never for a project with `hold = true` in its manifest. Counts per project first; --verbose lists every line.
    The projects are fetched side by side (--no-fetch: not at all). --old DAYS: see tidy_old."""
    if a.name:
        paths = [(a.name, known_path(a.name))]
    else:
        paths = [(r["name"], r["path"]) for r in scan() if r["git"] and r["remote"]]
    for name, path in paths:
        if a.name and not (Path(path) / ".git").exists():
            sys.exit(f"hyperbeam tidy: {name} is not a git project")
    paths = [(n, p) for n, p in paths if (Path(p) / ".git").exists()]
    nofetch = bool(getattr(a, "no_fetch", False))
    with cf.ThreadPoolExecutor(8) as ex:                    # the plans only read: all projects at once
        plans = list(ex.map(lambda np: tidy_plan(np[1], fetch=not nofetch), paths))
    for (name, path), plan in zip(paths, plans):
        held = tidy_held(name)
        do_remote = bool(a.remote) and not held
        if not (plan["local"] or plan["remote"] or plan["worktrees"] or plan["skipped"]):
            continue
        remote_note = ("held, never touched" if held else "deleted" if do_remote else "left alone, add --remote")
        print(f"{name}: {len(plan['worktrees'])} worktrees, {len(plan['local'])} local branches to delete; "
              f"{len(plan['remote'])} merged remote branches ({remote_note}); {len(plan['skipped'])} skipped")
        for d, b in plan["worktrees"]:
            if a.verbose:
                print(f"  worktree {d} (merged {b})")
        for b in plan["local"]:
            if a.verbose:
                print(f"  local branch {b} (merged into {plan['main']})")
        if do_remote:
            for b in plan["remote"]:
                if a.verbose:
                    print(f"  remote branch origin/{b} (merged)")
        for what, why in plan["skipped"]:
            if a.verbose or what.startswith(str(WORK_ROOT)):         # a skipped worktree always says why and how to look
                print(f"  skipped {what}: {why}" + (f"; look: git -C {what} status" if what.startswith(str(WORK_ROOT)) else ""))
        if a.yes:
            tidy_apply(path, plan if do_remote else {**plan, "remote": []}, print)
    empties = [] if a.name else empty_work_dirs()
    for p in empties:
        if a.verbose or a.yes:
            print(f"empty dir {p}")
        if a.yes:
            p.rmdir()
    if empties and not a.verbose and not a.yes:
        print(f"{len(empties)} empty dirs under {WORK_ROOT}")
    if getattr(a, "old", None) is not None:
        rows = [r for r in scan() if not a.name or r["name"] == a.name]
        tidy_old(rows, a.old, a.yes, print)
    if not a.yes:
        print("nothing deleted: add --yes to delete the local things counted above (--remote adds merged remote branches of projects not on hold)")
    return 0
