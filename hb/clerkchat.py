# hyperbeam, part 'clerkchat': the clerk you can watch and talk to (decision 2026-12-12-clerk-chat, docs/clerk.md): the trace of every item (ClerkTrace, ~/manager/clerk-trace.log),
# `hyperbeam clerk watch` (tail -f of it, coloured), `hyperbeam clerk chat` (a REPL on the same loop as the batch: clerk_handle), /report files, the tmux windows. No imports of its own.
CLERK_TRACE_MAX = 2_000_000                      # bytes: the trace file is renamed to clerk-trace.log.1 above this
CLERK_ANSI = {"head": "1;36", "round": "36", "dim": "2", "call": "33", "result": "32", "error": "1;31", "done": "1;32", "left": "1;35", "text": "0"}


def clerk_line_style(line):
    """The colour of a trace line, from how it starts (the file is plain text, so `watch` and the chat paint the same way)."""
    for prefix, style in (("== ", "head"), ("-- ", "round"), ("   think:", "dim"), ("   > ", "call"), ("   < ", "result"), ("   ! ", "error"), ("=> clerk-done", "done"), ("=> left", "left")):
        if line.startswith(prefix):
            return style
    return "text"


def clerk_paint(line, color):
    st = clerk_line_style(line)
    return f"\033[{CLERK_ANSI[st]}m{line}\033[0m" if color and st != "text" else line


def clerk_trace_lines(kind, d, full=False, scale=1):
    """One trace event -> plain text lines. Long texts are cut (full=True: not; scale: how much longer the cut is, for the file)."""
    def clip(s, n):
        s = " ".join(str(s).split())
        return s if full or len(s) <= n * scale else s[:n * scale] + f"... (+{len(s) - n * scale} chars)"
    if kind == "start":
        it = d["item"]
        return [f"== {time.strftime('%H:%M:%S')} {it['id']} ({it.get('source') or 'memo'}) {d.get('model', '')}{' DRY RUN: nothing is written' if d.get('dry') else ''}",
                f"   memo: {clip(it.get('text', ''), 400)}"]
    if kind == "round":
        return [f"-- round {d['n']}: {d['seconds']:.0f} s, {d['tokens']} tokens, {d['tps']:.1f} tok/s (prompt {d['prompt']} tokens)"]
    if kind == "think":
        return [f"   think: {clip(d['text'], 500)}"]
    if kind == "say":
        return [f"   says: {clip(d['text'], 400)}"]
    if kind == "call":
        return [f"   > {d['tool']} {clip(json.dumps(d['args'], ensure_ascii=False), 400)}"]
    if kind == "result":
        return [f"   < {clip(json.dumps(d['out'], ensure_ascii=False), 300)}"]
    if kind == "error":
        return [f"   ! {clip(d['text'], 600)}"]
    if kind == "end":
        r = d["res"]
        return [f"=> {'clerk-done' if r['outcome'] == 'done' else 'left for the manager (clerk-partial: ' + clip(r.get('remaining') or '', 200) + ')' if r['outcome'] == 'partial' else 'left for the manager'}: {clip(r['summary'], 300)} ({r['stats'].get('wall_s', 0):.0f} s, {r['stats'].get('eval', 0)} tokens)"]
    return []


def clerk_trace_write(path, lines):
    """Append lines to the trace file; above CLERK_TRACE_MAX it is first renamed to <name>.1 (one old copy is kept)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if path.stat().st_size > CLERK_TRACE_MAX:
            path.replace(path.with_name(path.name + ".1"))
    except OSError:
        pass
    with open(path, "a", encoding="utf-8") as f:
        f.write("".join(l + "\n" for l in lines))


class ClerkTrace:
    """The `trace` argument of clerk_handle: writes each event to the trace file (plain, longer cuts) and/or shows it (show(lines))."""

    def __init__(self, file=None, show=None, full=False, dry=False):
        self.file, self.show, self.full, self.dry = file, show, full, dry

    def __call__(self, kind, **d):
        if kind == "start":
            d["dry"] = self.dry
        try:
            if self.file:
                clerk_trace_write(self.file, clerk_trace_lines(kind, d, False, 4) + ([""] if kind == "end" else []))
        except OSError:
            pass                                           # a full disk must not stop the clerk
        if self.show:
            self.show(clerk_trace_lines(kind, d, self.full))


def clerk_watch(file=None, out=print, color=None, lines=40, follow=True, stop=lambda: False):
    """`hyperbeam clerk watch`: the last `lines` lines of the trace file, then new ones as they come (tail -f, coloured; follows a rotation)."""
    file = Path(file or CLERK_TRACE())
    color = sys.stdout.isatty() and not os.environ.get("NO_COLOR") if color is None else color
    try:
        text = file.read_text(errors="replace")
    except OSError:
        text = ""
    for l in text.split("\n")[-lines - 1:-1]:
        out(clerk_paint(l, color))
    if not follow:
        return 0
    pos, ino = len(text.encode()), (file.stat().st_ino if file.exists() else None)
    while not stop():
        try:
            time.sleep(0.5)
        except KeyboardInterrupt:
            return 0
        try:
            st = file.stat()
            if st.st_ino != ino or st.st_size < pos:       # rotated: start at the top of the new file
                ino, pos = st.st_ino, 0
            if st.st_size > pos:
                with open(file, "rb") as f:
                    f.seek(pos)
                    chunk = f.read()
                done = chunk[:chunk.rfind(b"\n") + 1]            # whole lines only: a half-written line waits for the next look
                pos += len(done)
                for l in done.decode(errors="replace").split("\n")[:-1]:
                    out(clerk_paint(l, color))
        except OSError:
            pass
    return 0


def clerk_report(item, res, model, dry, dir_=None, now=None):
    """/report: everything about one item (the prompt, every raw model message, calls, results, errors) as markdown. -> the path."""
    d = Path(dir_ or CLERK_REPORTS())
    d.mkdir(parents=True, exist_ok=True)
    base = time.strftime("%Y-%m-%d-%H%M", time.localtime(now or time.time()))
    p, k = d / f"{base}.md", 1
    while p.exists():
        k += 1
        p = d / f"{base}-{k}.md"
    st = res.get("stats") or {}
    out = [f"# Clerk report: {item['id']}", "",
           f"- model {model}, {'DRY RUN' if dry else 'LIVE'}, outcome **{res['outcome']}**: {res['summary']}",
           f"- {st.get('wall_s', 0):.0f} s, {res.get('turns', 0)} rounds, {st.get('eval', 0)} tokens generated, {st.get('prompt', 0)} prompt tokens",
           f"- actions: {len(res['actions'])}; refused calls / errors: {len(res['errors'])}", "", "## The memo", "", "```", str(item.get("text", "")), "```", "",
           "## What the model was given (all messages, in order)", ""]
    for m in res.get("msgs") or []:
        out += [f"### {m.get('role')}{' ' + m['tool_name'] if m.get('tool_name') else ''}", "", "```", str(m.get("content") or "").rstrip()]
        if m.get("tool_calls"):
            out.append("tool_calls: " + json.dumps(m["tool_calls"], ensure_ascii=False, indent=1))
        out += ["```", ""]
    out += ["## Raw answers from Ollama, per round", ""]
    for raw in res.get("raw") or []:
        out += [f"### round {raw['round']} ({raw.get('seconds', 0):.0f} s)", "", "```json", json.dumps(raw.get("response") or {"error": raw.get("error"), "status": raw.get("status"), "body": raw.get("body")},
                                                                                      ensure_ascii=False, indent=1), "```", ""]
    out += ["## Tool calls", ""] + [f"- `{c['tool']}` {json.dumps(c['args'], ensure_ascii=False)}" for c in res["calls"]]
    out += ["", "## Actions (before / after)", ""]
    for a in res["actions"]:
        out += [f"- `{a['tool']}` on #{a['ticket']} {a['title']}", "", "```", f"before: {a.get('before')}", f"after: {a.get('after')}", "```"]
    out += ["", "## Errors and refused calls", ""] + ([f"- {e}" for e in res["errors"]] or ["(none)"])
    p.write_text("\n".join(out) + "\n")
    return p


def clerk_chat_repl(model=None, dry=False, think=None, board=None, chat=clerk_chat, inp=None, out=print, color=None, report_dir=None, log_file=None,
                    trace_file=None, now=None, limit_s=None):
    """`hyperbeam clerk chat`: type a line, the clerk handles it as a memo (clerk_handle, the same loop, tools and guards as the batch), everything is shown as it happens.
    The conversation goes on between lines (/new starts again). Commands: /new /model NAME /dry /live /full /history /tail /report /help /quit. -> exit code."""
    model = model or cfg_get("clerk_model")
    color = sys.stdout.isatty() and not os.environ.get("NO_COLOR") if color is None else color
    inp = inp or (lambda p: input(p))
    own = board is None
    if own:
        bad = clerk_model_ok(model) if chat is clerk_chat else None
        if bad:
            out(f"clerk: {bad}")
            return 1
        try:
            board = ClerkPlanbeam(dry=dry)
        except (OSError, RuntimeError, ValueError) as e:
            out(f"clerk: cannot read the board with planbeam ({e})")
            return 1
    st = {"model": model, "dry": dry, "convo": {}, "full": False, "last": None, "n": 0, "history": []}
    run_id = uuid.uuid4().hex[:8]
    say = lambda s: out(clerk_paint(s, color))
    banner = lambda: say(f"== {'DRY RUN: nothing is written (reads are real)' if st['dry'] else 'LIVE: changes go to planbeam'} | model {st['model']} | /help for commands")
    banner()
    while True:
        try:
            line = inp("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            out("")
            return 0
        if not line:
            continue
        if line.startswith("/"):
            cmd, _, arg = line.partition(" ")
            if cmd in ("/quit", "/exit", "/q"):
                return 0
            elif cmd == "/new":
                st["convo"] = {}
                if own and isinstance(board, ClerkPlanbeam):
                    board = ClerkPlanbeam(dry=st["dry"])           # a fresh look at the real board
                out("(new conversation)")
            elif cmd == "/model" and arg.strip():
                bad = clerk_model_ok(arg.strip()) if chat is clerk_chat else None
                if bad:
                    out(f"clerk: {bad}")
                else:
                    st["model"], st["convo"] = arg.strip(), {}
                    out(f"(model {st['model']}, new conversation)")
            elif cmd in ("/dry", "/live"):
                st["dry"] = cmd == "/dry"
                board.dry = st["dry"]
                banner()
            elif cmd == "/full":
                st["full"] = not st["full"]
                out(f"(tool results {'in full' if st['full'] else 'cut short'})")
            elif cmd == "/history":
                for h in st["history"] or [None]:
                    out("(nothing yet)" if h is None else f"{h['n']:>2} {h['time']} {'dry ' if h['dry'] else 'live'} {h['outcome']:<5} {h['text'][:50]!r}: {h['summary'][:80]}")
            elif cmd == "/tail":
                clerk_watch(trace_file, out=out, color=color, lines=30, follow=False)
            elif cmd == "/report":
                if not st["last"]:
                    out("(nothing to report yet: type a memo first)")
                else:
                    out(f"report: {clerk_report(st['last'][0], st['last'][1], st['last'][2], st['last'][3], report_dir, now)}")
            elif cmd in ("/help", "/?"):
                out("type a memo: the clerk files it.  /new  /model NAME  /dry  /live  /full  /history  /tail  /report  /quit")
            else:
                out(f"(unknown command {cmd}; /help)")
            continue
        st["n"] += 1
        item = {"id": f"chat-{time.strftime('%H%M%S')}-{st['n']}", "source": "chat", "ref": None, "text": line, "at": datetime.datetime.now().isoformat(timespec="seconds")}
        tracer = ClerkTrace(show=lambda ls: [say(l) for l in ls], full=st["full"], dry=st["dry"])
        n0 = len(board.writes)
        try:
            r = clerk_handle(item, st["model"], board, chat, think, now, limit_s=limit_s if limit_s is not None else clerk_case_limit(), trace=tracer, convo=st["convo"])
        except Exception as e:
            r = {"id": item["id"], "outcome": "left", "summary": f"error: {e}", "actions": [], "calls": [], "bad_ids": [], "errors": [str(e)], "turns": 0, "raw": [], "msgs": [],
                 "stats": {"wall_s": 0}}
            say(f"   ! {e}")
        for a in r["actions"]:
            out(f"  {'would ' if st['dry'] else ''}{a['tool']} {clerk_link(a['ticket'], a['title'])}: {clerk_action_text(a)}")
        if not st["dry"]:
            clerk_record(item, r, st["model"], run_id, log_file, len(board.writes) - n0, source="chat")
        st["last"] = (item, r, st["model"], st["dry"])
        st["history"].append({"n": st["n"], "time": time.strftime("%H:%M"), "dry": st["dry"], "outcome": "done" if r["outcome"] == "done" else "left", "text": line, "summary": r["summary"]})


def clerk_window(name, args):
    """Open a window `name` running `hyperbeam clerk ARGS` in the manager session, without taking focus. -> exit code."""
    if not session_exists(MENU):
        print(f"clerk: no tmux session '{MENU}' (open the sidebar first)")
        return 1
    if name in tmux("list-windows", "-t", f"={MENU}:", "-F", "#{window_name}", check=False).stdout.split():
        print(f"clerk: the window '{name}' is already open in the {MENU} session")
        return 0
    tmux("new-window", "-d", "-t", f"={MENU}:", "-n", name, "-c", str(Path.home() / "manager"), "hyperbeam clerk " + " ".join(shlex.quote(a) for a in args))
    print(f"clerk: opened the window '{name}' in the {MENU} session")
    return 0
