# hyperbeam, part 'done': Done's findings file, the hand-off to the manager (paste, answer file, approval), and the fresh manager start after it
# (decision 2026-11-30-done-hands-wrapup-to-manager). Runs in the namespace of the `hyperbeam` script: no imports of its own.
DONE_BUSY_WAIT = 300        # seconds Done waits for a busy manager before it falls back
DONE_ANSWER_WAIT = 600      # seconds Done waits for the manager's answer file / wrap-up reply
DONE_APPROVE_WAIT = 90      # seconds the dialog waits; no answer counts as No
DONE_POLL = 2
DONE_NO_CLAUDE_WAIT = 90    # seconds without a running manager Claude after the paste before Done gives up
FRESH_PROMPT = ("Fresh start after Done. Read now.md and handoff.md (and any unread findings in {dir}), and skim profile/andy.md. "
                "Tell the user in three lines where we left off and what waits on them.")


def done_dir():
    return DATA_DIR / "done"


def fresh_marker():
    return DATA_DIR / "manager-fresh"


def done_project_findings(name, path):
    """Plain sentences about one project besides the wrap-up check: setup, open PRs, a worker still open, stray worktrees. gh failing is silent."""
    out = []
    man = load_manifests().get(name)
    if not man:
        out.append("has no manifest, so hyperbeam does not know how it starts: it was never onboarded (send ONBOARDING.md)")
    else:
        if not onboarded_on(name, path):
            out.append("was never onboarded (no onboarding date): send ONBOARDING.md")
        if not (man.get("port") or man.get("service") or man.get("commands")):
            out.append("its manifest has only a path (no port, services or commands)")
        out += drift_notes(name, path)
    slug = github_slug(path) if (Path(path) / ".git").exists() else None
    if slug:
        rc, text, _ = gh_run(slug, "pr", "list", "--author", "@me", "--state", "open", "--json", "number,title,headRefName", timeout=10)
        try:
            out += [f"open PR #{x['number']} \"{x['title']}\" (branch {x['headRefName']})" for x in (json.loads(text) if rc == 0 else [])]
        except (ValueError, KeyError, TypeError):
            pass
    for spec in running_workers(name):
        st, detail, _ = worker_state(spec)
        out.append(f"the worker session {worker_sess(spec)} is still open (state: {st}{': ' + detail if detail else ''}); read its report, then close it")
    wt, br, cur = [], {}, None
    for l in git_out(path, "worktree", "list", "--porcelain").splitlines():
        if l.startswith("worktree "):
            cur = l[9:]
            wt.append(cur)
        elif l.startswith("branch ") and cur:
            br[cur] = l[7:].replace("refs/heads/", "")
    wt = wt[1:]
    out += [f"stray worktree {w}" + (f" (branch {br[w]})" if w in br else "") for w in wt]
    return out


def done_usage():
    rl = rate_limits() or {}
    p = (rl.get("five_hour") or {}).get("used_percentage")
    return round(p) if p is not None else None


def write_done_findings(names, results):
    """Write ~/.local/share/hyperbeam/done/<time>.md: every finding in plain sentences, the usage and the project list. -> (path, {name: [sentences]})."""
    per = {}
    for n in names:
        r = next((x for x in results if x["name"] == n), None)
        lines = []
        if r and not wrapup_clean(r):
            lines += [f"git: {g}" for g in r["git"]] + [f"steno file: {g}" for g in r["steno"]] + [f"secret-looking text: {s}" for s in r["secrets"][:12]]
        try:
            lines += done_project_findings(n, known_path(n))
        except Exception as e:
            lines.append(f"could not check setup, PRs and worktrees ({e})")
        per[n] = lines
    u = done_usage()
    L = ["# Done was pressed", "", f"Time: {time.strftime('%Y-%m-%d %H:%M:%S')}",
         f"Usage: {u}% of the 5-hour window." if u is not None else "Usage: unknown (no rate-limits.json).",
         f"Projects worked on: {', '.join(names)}.", ""]
    for n in names:
        L.append(f"## {n}")
        L += [f"- {x}" for x in per[n]] if per[n] else ["- nothing found: clean."]
        L.append("")
    d = done_dir()
    d.mkdir(parents=True, exist_ok=True)
    f = d / (time.strftime("%Y-%m-%d-%H%M%S") + ".md")
    f.write_text("\n".join(L))
    return f, per


PANE_SHELLS = ("bash", "zsh", "sh", "fish")
DONE_FRESH_WAIT = 30        # seconds Done waits for the manager to be idle with an empty box before the fresh start
DONE_EXIT_WAIT = 20         # seconds the idle manager Claude gets to end after /exit


def claude_in_pane(pane):
    """True if Claude runs in the pane: its foreground command is `claude`, or a `claude` process hangs under the pane's pid."""
    if pane_command(pane) == "claude":
        return True
    pid = tmux("display-message", "-p", "-t", pane, "#{pane_pid}", check=False).stdout.strip()
    if not pid.isdigit():
        return False
    kids, comm = {}, {}
    for l in run("ps", "-e", "-o", "pid=,ppid=,comm=").splitlines():
        f = l.split(None, 2)
        if len(f) == 3 and f[0].isdigit() and f[1].isdigit():
            kids.setdefault(f[1], []).append(f[0])
            comm[f[0]] = f[2].strip()
    todo = [pid]
    while todo:
        for k in kids.get(todo.pop(), []):
            if comm.get(k) == "claude":
                return True
            todo.append(k)
    return False


def manager_state():
    """'none' (no Claude in the manager's pane), 'working', 'prompt' (a permission prompt or other question), else 'idle'. Whether a Claude is there is decided
    from the pane; the hooks' state file only says what it does, and a missing or unknown state with a live Claude counts as idle."""
    pane = manager_pane() if session_exists(MENU) else None
    if not pane or not claude_in_pane(pane):
        return "none"
    kind, reason = claude_state(MENU)
    if kind == "working":
        return "working"
    if kind == "waiting" and not reason.startswith("finished"):
        return "prompt"
    return "idle"


def manager_pane():
    return find_claude_pane(MENU) if session_exists(MENU) else None


def input_box_text(pane):
    """-> parse_input_box of the pane's screen."""
    return parse_input_box(tmux("capture-pane", "-p", "-e", "-t", pane, check=False).stdout)


def parse_input_box(screen):
    """What is typed into Claude's input box in the pane ('' = empty), None if no input box is on screen. The box is the last line starting with the prompt
    char after a rule line; Claude shows a prompt suggestion there in dim (SGR 2) text, which is not typing and is dropped."""
    lines = screen.split("\n")
    plain = lambda t: re.sub(r"\x1b\[[0-9;]*m", "", t)
    idx = [i for i, l in enumerate(lines) if plain(l).startswith(("\u276f", ">"))]
    if not idx:
        return None
    out = []
    for l in lines[idx[-1]:]:
        if out and plain(l).lstrip().startswith("\u2500"):                    # the rule under the box
            break
        l = re.sub(r"\x1b\[2m.*?(\x1b\[(0|22)m|$)", "", l)                    # dim = placeholder / suggestion
        out.append(plain(l))
        if len(out) > 12:
            break
    return re.sub(r"^[\u276f>]", "", "\n".join(out)).replace("\xa0", " ").strip()


def wait_input_empty(pane, say, limit):
    """Poll every DONE_POLL seconds until Claude's input box in the pane is empty (the user is not typing). False after `limit` seconds. Never pastes itself."""
    t0 = time.time()
    while input_box_text(pane) != "":
        say("Done: waiting for you to finish typing in the manager (send or clear it)")
        if time.time() - t0 > limit:
            return False
        time.sleep(DONE_POLL)
    return True


def paste_to_manager(text):
    """One bracketed paste and Enter into the manager's Claude (like `hyperbeam send`), and the state is 'working' until its hook says otherwise.
    Callers wait for an empty input box first (wait_input_empty)."""
    pane = manager_pane()
    if not pane:
        raise RuntimeError("no manager session")
    tmux("set-buffer", "-b", "hb-done", "--", text.strip())
    tmux("paste-buffer", "-p", "-d", "-b", "hb-done", "-t", pane)
    time.sleep(0.5)
    tmux("send-keys", "-t", pane, "Enter")
    claude_file(MENU).write_text("working\n")


def send_shell_line(pane, text):
    """send_line, but only into a pane whose foreground command is a shell: text typed into Claude (or any program) arrives as its input."""
    cmd = pane_command(pane)
    if cmd not in PANE_SHELLS:
        raise RuntimeError(f"the manager pane runs {cmd or 'something'}, not a shell: nothing was typed into it")
    send_line(pane, text)


def start_manager_fresh(prompt):
    """No Claude runs in the manager session: start one, fresh, with `prompt` as its first prompt (typed into a shell only)."""
    pane = manager_pane()
    if not pane:
        raise RuntimeError("no manager session")
    send_shell_line(pane, manager_cmd(cont=False, prompt=prompt))
    claude_file(MENU).write_text("working\n")


def read_answer(f):
    try:
        d = json.loads(Path(f).read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict):
        return None
    offer = [o for o in d.get("offer") or [] if isinstance(o, dict) and o.get("project")]
    return {"offer": offer, "needs_you": [str(x) for x in d.get("needs_you") or []], "summary": str(d.get("summary") or "")}


def done_handoff(findings_file, names, say, approve):
    """Hand the findings to the manager and carry the approval back. say(text): a line for the sidebar. approve(text, offer) -> bool (the dialog).
    -> dict(ok, approved, offered, fallback): ok = the manager finished its part (or is carrying on with approved work); fallback = why not."""
    res = dict(ok=False, approved=False, offered=[], fallback="")
    answer = Path(str(findings_file) + ".answer.json")
    u = done_usage()
    msg = (f"Done was pressed. Findings: {findings_file}. Usage: {u if u is not None else 'unknown'}%. "
           f'Follow "When Done is pressed" in your role. Answer file: {answer}')
    t0 = time.time()
    if not session_exists(MENU):
        res["fallback"] = "the manager session is not running"
        return res
    st = manager_state()
    if st in ("working", "prompt"):
        say("Done: the manager is busy, Done waits (up to 5 minutes)...")
        while st in ("working", "prompt") and time.time() - t0 < DONE_BUSY_WAIT:
            time.sleep(DONE_POLL)
            st = manager_state()
        if st in ("working", "prompt"):
            res["fallback"] = "the manager stayed busy for 5 minutes"
            return res
    if st == "none":
        say("Done: starting the manager fresh with the findings...")
        try:
            start_manager_fresh(msg)
        except RuntimeError as e:
            res["fallback"] = str(e)
            return res
    else:
        if not wait_input_empty(manager_pane(), say, DONE_BUSY_WAIT):
            res["fallback"] = "you were still typing in the manager after 5 minutes"
            return res
        say("Done: the findings go to the manager...")
        paste_to_manager(msg)
    t1 = time.time()
    say("Done: waiting for the manager's answer (up to 10 minutes)...")
    gone = 0
    while not answer.exists():
        time.sleep(DONE_POLL)
        s = manager_state()
        if time.time() - t1 > DONE_ANSWER_WAIT:
            res["fallback"] = "the manager wrote no answer in 10 minutes"
            return res
        gone = gone + DONE_POLL if s == "none" else 0
        if gone > DONE_NO_CLAUDE_WAIT:
            res["fallback"] = "the manager's Claude is not running"
            return res
        if s == "idle" and time.time() - t1 > 5 and not answer.exists():
            res["fallback"] = "the manager finished without writing the answer file"
            return res
    time.sleep(0.3)
    ans = read_answer(answer)
    if ans is None:
        time.sleep(1)
        ans = read_answer(answer)
    if ans is None:
        res["fallback"] = f"the answer file {answer} is not readable JSON"
        return res
    res["offered"] = [o["project"] for o in ans["offer"]]
    lines = [ans["summary"] or "The manager has finished its part.", ""]
    if ans["needs_you"]:
        lines += ["Waits on you:"] + [f"- {x}" for x in ans["needs_you"]] + [""]
    if ans["offer"]:
        lines += [f"Start these {len(ans['offer'])} workers while you're away?"] + [f"- {o['project']}: {o.get('why', '')}" for o in ans["offer"]]
    yes = approve("\n".join(lines).strip(), ans["offer"])                           # no offer: the same dialog with a single OK
    ok = bool(ans["offer"]) and bool(yes)
    res["approved"] = ok
    st = manager_state()
    if st in ("working", "prompt"):                                                 # still busy with its own answer: it must be idle before the paste
        t2 = time.time()
        while st in ("working", "prompt") and time.time() - t2 < 60:
            time.sleep(DONE_POLL)
            st = manager_state()
    if not wait_input_empty(manager_pane(), say, DONE_BUSY_WAIT):
        res["approved"] = False
        res["fallback"] = "you were typing in the manager, so the " + ("approval" if ok else "answer") + " was not sent"
        return res
    paste_to_manager("Approved: start the offered workers." if ok else "Not approved (or no answer): queue them.")
    if ok:
        say("Approved: the manager runs the workers now; you can walk away")
        res["ok"] = True                                                            # the manager carries on by itself: no waiting
        return res
    t3 = time.time()
    say("Done: waiting for the manager's \"wrap-up committed\"...")
    while manager_state() != "idle":
        time.sleep(DONE_POLL)
        if time.time() - t3 > DONE_ANSWER_WAIT:
            res["fallback"] = "the manager did not report the wrap-up in 10 minutes"
            return res
    res["ok"] = True
    return res


def manager_fresh_pending():
    return fresh_marker().exists()


def manager_fresh_prompt():
    return FRESH_PROMPT.format(dir=done_dir())


def manager_launch_cmd(cont=True):
    """The command that starts the manager's Claude. With the marker a completed Done left: fresh, with the injected prompt (and the marker is removed)."""
    if manager_fresh_pending():
        fresh_marker().unlink(missing_ok=True)
        return manager_cmd(cont=False, prompt=manager_fresh_prompt())
    return manager_cmd(cont=cont)


def manager_fresh_if_pending(say=None):
    """The manager is opened or restarted with the marker there: if its Claude is idle with an empty input box (or none runs), end it with /exit (what Claude
    Code supports; no kill) and start a fresh one with the injected prompt. Working, at a prompt, text in the input box, or not ended in time: leave it alone,
    the marker stays and `say` tells why. -> True if a fresh Claude was started."""
    say = say or (lambda t: None)
    if not manager_fresh_pending() or not session_exists(MENU):
        return False
    pane = manager_pane()
    if not pane:
        return False
    st = manager_state()
    if st in ("working", "prompt"):
        say("manager: fresh start waits, the manager is busy")
        return False
    if st == "idle":
        if input_box_text(pane) != "":
            say("manager: fresh start waits, there is text in its input box (send or clear it)")
            return False
        send_line(pane, "/exit")
        t0 = time.time()
        while claude_in_pane(pane) and time.time() - t0 < DONE_EXIT_WAIT:
            time.sleep(0.3)
        pane = manager_pane()
        if not pane or claude_in_pane(pane):
            say("manager: Claude did not end after /exit, the fresh start stays pending")
            return False
    try:
        send_shell_line(pane, f"export HB_CLAUDE_PANE={pane}; " + manager_cmd(cont=False, prompt=manager_fresh_prompt()))
    except RuntimeError as e:
        say(f"manager: {e}")
        return False
    fresh_marker().unlink(missing_ok=True)
    claude_file(MENU).write_text("working\n")
    return True


def done_finish(res, say):
    """After done_handoff: a completed hand-off leaves the marker. Nothing approved: the manager is restarted fresh now (waits up to DONE_FRESH_WAIT for it
    to be idle with an empty box; the guards of manager_fresh_if_pending stay, and say tells why when it does not). Approved work: the manager carries on and
    the marker waits for the next open. Fallback (not ok): nothing. -> True if a fresh Claude was started."""
    if not res.get("ok"):
        return False
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        fresh_marker().write_text(time.strftime("%Y-%m-%d %H:%M:%S\n"))
    except OSError:
        return False
    if res.get("approved"):
        say("manager: restarts fresh when you next open it after its work")
        return False
    end = time.time() + DONE_FRESH_WAIT
    while time.time() < end:
        st = manager_state()
        pane = manager_pane()
        if st == "none" or (st == "idle" and pane and input_box_text(pane) == ""):
            break
        time.sleep(DONE_POLL)
    started = manager_fresh_if_pending(say)
    if started:
        say("manager: restarted fresh")
    return started
