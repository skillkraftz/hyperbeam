# hyperbeam, part 'clerk': `hyperbeam clerk run|bench`, a local Ollama model that files Andy's simple queue items (~/manager/queue.jsonl) on planbeam while Claude is out
# (decision 2026-12-12-clerk, docs/clerk.md). The model can only call the tools below (planbeam reads, comment, create in Life > Inbox, move, tick a checklist line);
# the loop logs every action to ~/manager/clerk-log.jsonl, marks handled items `clerk-done` and leaves one dashbeam card. No imports of its own.
CLERK_OLLAMA = os.environ.get("HB_OLLAMA", "http://127.0.0.1:11434")
CLERK_TURNS = 12                                 # tool-call rounds per queue item before it is left for the manager
CLERK_CASE_S = 120                               # the bench's wall seconds per case ("timeout"); real runs use config clerk_case_s (default 1200, clerk_case_limit())
CLERK_ROUND_S = 300                              # one /api/chat call longer than this is a hang: aborted, counted as an error, retried once, then the item is left
CLERK_DESC_MAX = 3000                            # a ticket's description as the model sees it (a long one eats the 8192-token context)
CLERK_CTX_CHARS = 22000                          # about 6000 tokens of messages: above this the oldest tool results are dropped before a round
CLERK_PREDICT = 1536                             # tokens per round: thinking-only builds (qwen3:4b = Qwen3-4B-Thinking-2507) think ~1000 per round anyway
CLERK_PROJECTS = ("Life", "How-to", "Ideas")     # what search_tickets sees; writes only on Life
CLERK_BUCKETS = ("Inbox", "Today", "This week")  # every open bucket of Life in planbeam (Done is closing: not the clerk's)
CLERK_NO_LABEL = "no-clerk"                      # a ticket with this label is never changed by the clerk (read only)
CLERK_TODAY_NOTE = "Today changed: manager must rebuild today.json slots and check Week"
CLERK_WRITES = ("add_comment", "create_ticket", "move_ticket", "tick_checklist", "update_description")
CLERK_TIME_LABELS = ("time-15m", "time-30m", "time-1h")
CLERK_SKIP_SOURCES = ("card", "dismiss")         # replies to the manager's cards and close notes: always the manager's
CLERK_STOP = {"the", "and", "for", "with", "that", "this", "from", "have", "what", "about", "into", "your", "you", "can", "are", "was", "but", "not", "all", "just", "like",
              "ticket", "tickets", "andy", "please", "some", "get", "got", "need", "make", "put", "add", "there", "then", "when", "will", "would", "should", "could"}
CLERK_LIMIT_RE = re.compile(r"limit reached|usage limit|out of (extra )?usage|rate limit", re.I)
CLERK_WEB = "https://xps-1.tail9babd7.ts.net:10000"
CLERK_LOG = lambda: Path(os.environ.get("HB_MANAGER_DIR") or Path.home() / "manager") / "clerk-log.jsonl"
CLERK_QUEUE = lambda: Path(os.environ.get("HB_MANAGER_DIR") or Path.home() / "manager") / "queue.jsonl"
CLERK_TRACE = lambda: Path(os.environ.get("HB_MANAGER_DIR") or Path.home() / "manager") / "clerk-trace.log"     # every item's rounds, calls and results, for `clerk watch` (rotated at 2 MB)
CLERK_REPORTS = lambda: Path(os.environ.get("HB_MANAGER_DIR") or Path.home() / "manager") / "clerk-reports"     # chat /report: one markdown file per item
CLERK_BENCH_DIR = lambda: Path(os.environ.get("HB_MANAGER_DIR") or Path.home() / "manager") / "clerk-bench"


def clerk_say(s):
    print(s, flush=True)          # a run takes minutes: show each item as it is done, also through a pipe


def clerk_tools():
    """The tool schemas the model sees (Ollama's native tool calling, OpenAI shape). These are the only things it can do."""
    def fn(name, desc, props, req):
        return {"type": "function", "function": {"name": name, "description": desc, "parameters": {"type": "object", "properties": props, "required": req}}}
    s, i = {"type": "string"}, {"type": "integer"}
    return [
        fn("search_tickets", "Search open tickets by key words (a person, place or thing). Returns id, title, project, bucket, due.", {"query": s}, ["query"]),
        fn("get_ticket", "One ticket with its description (checklist lines) and recent comments.", {"id": i}, ["id"]),
        fn("add_comment", "Add a short comment with new facts to an existing open ticket in Life, How-to or Ideas.", {"id": i, "text": s}, ["id", "text"]),
        fn("create_ticket", "Create a new Life ticket in the Inbox column. Only when no existing ticket is about the same thing.",
           {"title": s, "now": {"type": "string", "description": "one or two sentences: what this is and the next step"},
            "steps": {"type": "array", "items": s, "description": "checklist lines, short"},
            "time_label": {"type": "string", "enum": list(CLERK_TIME_LABELS)},
            "due": {"type": "string", "description": "YYYY-MM-DD, optional"}}, ["title", "now", "steps", "time_label"]),
        fn("move_ticket", "Move a Life ticket to a column (Inbox, Today or This week) and/or a due date.", {"id": i, "bucket": {"type": "string", "enum": list(CLERK_BUCKETS)},
                                                                          "due": {"type": "string", "description": "YYYY-MM-DD, optional"}}, ["id", "bucket"]),
        fn("tick_checklist", "Tick one checklist line of a Life ticket that Andy says he did. `item` = words from that line.", {"id": i, "item": s}, ["id", "item"]),
        fn("update_description", "Rewrite the description of an open Life ticket (get_ticket it first; not one labelled no-clerk). Keep the facts and steps that are still true and add the new ones; the code keeps the History section and saves the old text for undo. Copy steps from a source ticket you read with get_ticket; never invent them.",
           {"id": i, "now": {"type": "string", "description": "one or two plain sentences: what this is (no headings)"}, "steps": {"type": "array", "items": s, "description": "checklist lines, short"}}, ["id", "now", "steps"]),
        fn("finish", "The item is handled. One line saying what you did.", {"summary": s}, ["summary"]),
        fn("leave_for_manager", "Hand over what you did not do. done = what you already did, one line (empty if nothing). remaining = the part that still needs the manager, a short self-contained request with the ticket ids and facts you found, one line each. context = optional, `#id title, one fact` lines. reason = why it is the manager's, a few words.",
           {"done": s, "remaining": s, "context": s, "reason": s}, ["reason"]),
    ]


def clerk_dates(now):
    d = datetime.date.fromtimestamp(now)
    days = [f"tomorrow {(d + datetime.timedelta(1)).strftime('%a %Y-%m-%d')}"] + [(d + datetime.timedelta(k)).strftime("%a %Y-%m-%d") for k in range(2, 9)]
    return d.strftime("%a %Y-%m-%d"), ", ".join(days)


def clerk_system(now=None):
    """The rules the model follows (ticket conventions from the manager's memory: Now block first, time labels, one ticket per goal, comment prefix clerk:)."""
    today, days = clerk_dates(now or time.time())
    return f"""You are the clerk: a careful filing assistant for Andy's ticket board. You go first on every memo and ticket comment: you do every part you are allowed to do, and the manager (Claude) gets only the rest. Every action of yours is logged and can be undone, so do the simple parts without asking.

Today is {today}, {time.strftime('%H:%M', time.localtime(now or time.time()))}. Next days: {days}.

For ONE queue item:
1. Split it into its parts. Which parts are simple filing (below) and which are the manager's?
2. The item comes with possible tickets from a search (done tickets are marked done: read only, a source of information; and, for a comment on ticket N, that ticket). If the item is a comment on ticket N: Andy's comment is already on that ticket, so never copy it there as a comment; only tick, move or rewrite if he says so, else leave it for the manager.
3. Prefer an existing ticket: if one is about the same goal, use it. Call get_ticket to read a ticket before tick_checklist or update_description. If none of the given tickets fits, call search_tickets with 1-3 other key words before creating. Do not make a second ticket for the same thing.
4. Use as few rounds as possible: you may call several tools in one answer. End with finish (everything is done; one line) or leave_for_manager (part is left).

You may:
- New facts for an existing open ticket in Life, How-to or Ideas (a result, a date, a phone number, numbers Andy gives, an item for its list, e.g. groceries for the errand ticket): add_comment, with the facts only.
- Andy says he did something that is a checklist line on the ticket: tick_checklist with words from that line, and add_comment.
- Andy asks to move or postpone a Life ticket to a day or column (Inbox, Today, This week): move_ticket. (Moving into or out of Today is fine; the manager is told.)
- Andy asks to put facts or numbers into a ticket's description, or to rewrite a description (also from information in another ticket, e.g. a how-to list): get_ticket the target (and the source; a done ticket is fine to read), then update_description on the target (an open Life ticket). Keep what is still true in it, add the new; copy steps from the source, invent nothing. The old text is saved, so rewriting is allowed. get_ticket shows update_description_allowed: true or false; when false (a no-clerk ticket), do not change it, leave it for the manager. The ticket Andy writes the comment on is the target.
- A new simple personal to-do (an errand, a call, a chore, an appointment) that no ticket covers: create_ticket. Title short and concrete; `now` says the next step; time_label = the time it takes (time-15m, time-30m or time-1h).

Leave the DECISION for the manager, but you may add the facts and file the simple parts. The manager's parts are anything that:
- is about software, apps, code, projects, hyperbeam, dashbeam, jambeam, planbeam, bugs, features, screenshots, music generation, the manager's work or usage;
- asks a question, research, advice, a plan, a recipe, a decision, priorities or an opinion;
- involves buying or ordering something (other than adding to the grocery/errand list), paying, money decisions, legal, court, custody, health or medical choices, or messages to other people;
- asks to close, delete or mark a ticket done, merge, or run a command;
- is a reply to the manager, a chat, a feeling or a diary note with no to-do;
- is unclear, or you are not sure which ticket it belongs to.
Never touch a ticket labelled no-clerk or a ticket in Plans or any other project than Life, How-to and Ideas.

Partial hand-off: when only some parts are the manager's, FIRST do every part you may (comments, ticks, moves, rewrites, new tickets), THEN call leave_for_manager with
- done: one line, what you did;
- remaining: the part that still needs the manager, as a short self-contained request. Put the ticket ids and the facts you found in it, one line each, so the manager does not search again;
- context: optional lines `#id title, one fact`;
- reason: a few words, why it is the manager's.
Never hand over the whole item when part of it was simple. If nothing is yours, call leave_for_manager right away (done empty, remaining = the item trimmed, reason).

Never invent ticket ids: use only ids that search_tickets or get_ticket returned. Write short, plain English. Never claim something happened that the item does not say."""


def clerk_words(s):
    return [w for w in re.findall(r"[a-z0-9]+", (s or "").lower()) if len(w) > 2 and w not in CLERK_STOP]


def clerk_match(w, toks):
    return any(t == w or (len(w) >= 5 and t.startswith(w[:5])) for t in toks)


def clerk_search(tasks, query, n=8):
    """Keyword search over open tickets: a query word in the title counts 3, in the labels 2, in the description 1 (5-letter prefixes match: dentist ~ dentists).
    `#23` or a bare number finds that ticket. -> [{id, title, project, bucket, due}] best first."""
    words = clerk_words(query)
    nums = {int(x) for x in re.findall(r"#?\b(\d{1,4})\b", query or "")}
    scored = []
    for t in tasks:
        title, labels, desc = set(clerk_words(t.get("title"))), set(clerk_words(" ".join(t.get("labels") or []))), set(clerk_words(t.get("description")))
        sc = sum(3 * clerk_match(w, title) + 2 * clerk_match(w, labels) + clerk_match(w, desc) for w in words) + (10 if t["id"] in nums else 0)
        if sc:
            scored.append((sc, t))
    scored.sort(key=lambda x: -x[0])
    return [dict({"id": t["id"], "title": t["title"], "project": t.get("project"), "bucket": t.get("bucket"), "due": (t.get("due") or "")[:10] or None},
                 **({"done": True} if t.get("done") else {})) for _, t in scored[:n]]


class ClerkBoard:
    """The clerk's view of planbeam, in memory: a list of task dicts like `planbeam tasks --json` (plus `comments`). The tests and the bench use it as it is (a fake
    backend: nothing real is touched); ClerkPlanbeam below fills it from the real board. `writes` records every change."""

    def __init__(self, tasks):
        self.t = {int(x["id"]): dict(x, comments=list(x.get("comments") or [])) for x in tasks}
        self.writes, self.next_id = [], -1

    def tasks(self, with_done=False):
        """Open tickets of Life, How-to, Ideas; with_done also the done Life tickets (read only: old how-tos and lists live there; hits are flagged done)."""
        return [t for t in self.t.values() if t.get("project") in CLERK_PROJECTS and (not t.get("done") or (with_done and t.get("project") == "Life"))]

    def show(self, tid):
        return self.t.get(int(tid))

    def comment(self, tid, text):
        self.t[int(tid)]["comments"].append({"author": "clerk", "text": text})
        self.writes.append(("comment", int(tid), text))

    def add(self, title, desc, label, due):
        tid, self.next_id = self.next_id, self.next_id - 1      # made-up ids are negative: never a real ticket
        self.t[tid] = {"id": tid, "title": title, "project": "Life", "bucket": "Inbox", "due": due, "labels": [label], "description": desc, "comments": [], "done": False}
        self.writes.append(("add", tid, title))
        return tid

    def update(self, tid, bucket=None, due=None, desc=None, no_due=False):
        t = self.t[int(tid)]
        for k, v in (("bucket", bucket), ("due", due), ("description", desc)):
            if v is not None:
                t[k] = v
        if no_due:
            t["due"] = None
        self.writes.append(("update", int(tid), {"bucket": bucket, "due": due, "desc": desc is not None}))


class ClerkPlanbeam(ClerkBoard):
    """The real board through the planbeam CLI (its token, its markdown conversion). Reads are real; with dry=True every write only changes the in-memory copy."""

    def __init__(self, dry=False, run=None):
        self.dry, self.run = dry, run or (lambda args, inp=None: subprocess.run(["planbeam", *args], input=inp, capture_output=True, text=True, timeout=60))
        r = self.run(["tasks", "--json"])
        if r.returncode:
            raise RuntimeError(f"planbeam tasks: {r.stderr.strip()[-300:]}")
        tasks = json.loads(r.stdout)
        r = self.run(["tasks", "--json", "--done", "--project", "Life"])        # done Life tickets: searchable, read only
        if not r.returncode:
            try:
                tasks += [t for t in json.loads(r.stdout) if t.get("done")]
            except ValueError:
                pass
        super().__init__(tasks)
        self.shown = set()

    def show(self, tid):
        tid = int(tid)
        if tid > 0 and tid not in self.shown:
            r = self.run(["show", str(tid), "--json"])
            if r.returncode:
                return None if tid not in self.t else self.t[tid]
            d = json.loads(r.stdout)
            d["comments"] = [{"author": (c.get("author") or {}).get("username", "") if isinstance(c.get("author"), dict) else c.get("author", ""),
                              "text": c.get("comment") or c.get("text") or ""} for c in d.get("comments") or []]
            self.t[tid] = d
            self.shown.add(tid)
        return self.t.get(tid)

    def _real(self, args, inp=None):
        r = self.run(args, inp)
        if r.returncode:
            raise RuntimeError(f"planbeam {args[0]}: {(r.stderr or r.stdout).strip()[-300:]}")
        return r.stdout

    def comment(self, tid, text):
        if not self.dry:
            self._real(["comment", str(tid), "-"], text)
        super().comment(tid, text)

    def add(self, title, desc, label, due):
        if self.dry:
            return super().add(title, desc, label, due)
        out = self._real(["add", title, "--project", "Life", "--bucket", "Inbox", "--label", label, "--desc", "-", "--json"] + (["--due", due] if due else []), desc)
        tid = int(json.loads(out)["id"])
        self.t[tid] = {"id": tid, "title": title, "project": "Life", "bucket": "Inbox", "due": due, "labels": [label], "description": desc, "comments": [], "done": False}
        self.writes.append(("add", tid, title))
        return tid

    def update(self, tid, bucket=None, due=None, desc=None, no_due=False):
        if not self.dry:
            args = (["update", str(tid)] + (["--bucket", bucket] if bucket else []) + (["--due", due] if due else []) + (["--no-due"] if no_due else [])
                    + (["--desc", "-"] if desc else ["--clear-desc"] if desc == "" else []))
            self._real(args, desc or None)
        super().update(tid, bucket, due, desc, no_due)


def clerk_labels(t):
    return [str(l.get("title") if isinstance(l, dict) else l) for l in (t.get("labels") or [])]


def clerk_no_clerk(t):
    return CLERK_NO_LABEL in clerk_labels(t)


def clerk_ticket_view(t):
    desc = t.get("description") or ""
    return {"id": t["id"], "title": t["title"], "project": t.get("project"), "bucket": t.get("bucket"), "due": (t.get("due") or "")[:10] or None,
            "labels": t.get("labels") or [], "description": desc[:CLERK_DESC_MAX] + ("...(trimmed)" if len(desc) > CLERK_DESC_MAX else ""),
            **({"done": True, "note": "this ticket is done: read only, a source of information"} if t.get("done") else
               {"update_description_allowed": t.get("project") == "Life" and not clerk_no_clerk(t)}),
            "comments": [c.get("text", "")[:300] for c in (t.get("comments") or [])[-3:]]}


def clerk_checklist_line(desc, item):
    """The one unticked `- [ ]` line of desc that matches item: contains it, else holds most of its words. -> (index, line) or raises ValueError."""
    lines = (desc or "").split("\n")
    open_ = [(k, l) for k, l in enumerate(lines) if re.match(r"\s*[-*] \[ \] ", l)]
    if not open_:
        raise ValueError("this ticket has no unticked checklist lines")
    hit = [(k, l) for k, l in open_ if item.strip().lower() in l.lower()]
    if len(hit) == 1:
        return hit[0]
    words = clerk_words(item)
    if not words:
        raise ValueError("say which checklist line (words from it)")
    sc = sorted(((sum(clerk_match(w, set(clerk_words(l))) for w in words), k, l) for k, l in open_), reverse=True)
    if sc[0][0] < max(1, (len(words) + 1) // 2) or (len(sc) > 1 and sc[1][0] == sc[0][0]):
        raise ValueError("no single checklist line matches; unticked lines are: " + " | ".join(l.strip()[6:80] for _, l in open_[:8]))
    return sc[0][1], sc[0][2]


def clerk_date_ok(d):
    if d in (None, ""):
        return None
    datetime.date.fromisoformat(d)
    return d


def clerk_exec(board, item, name, args, seen, now=None):
    """Run one tool call on the board. -> (result for the model, action record or None). Writes only on Life tickets the model has seen (search/get) in this item."""
    now = now or time.time()
    stamp = time.strftime("%m-%d %H:%M", time.localtime(now))
    aid = "a-" + uuid.uuid4().hex[:6]            # the log id: `hyperbeam clerk undo ID`

    def target(projects=("Life",)):
        try:
            tid = int(args.get("id"))
        except (TypeError, ValueError):
            raise ValueError("id must be a ticket number")
        t = board.show(tid)
        if not t:
            raise LookupError(f"there is no ticket {tid}")
        if tid not in seen:
            raise ValueError(f"call get_ticket {tid} or search_tickets first")
        if t.get("project") not in projects:
            raise ValueError(f"ticket {tid} is in {t.get('project')}: the clerk only changes {' / '.join(projects)} tickets")
        if clerk_no_clerk(t):
            raise ValueError(f"ticket {tid} is labelled {CLERK_NO_LABEL}: the clerk does not change it (leave it for the manager)")
        if t.get("done"):
            raise ValueError(f"ticket {tid} is done: read only (use it as a source of information)")
        return tid, t

    if name == "search_tickets":
        hits = clerk_search(board.tasks(with_done=True), str(args.get("query", "")))
        seen.update(h["id"] for h in hits)
        return {"tickets": hits} if hits else {"tickets": [], "note": "nothing found: try other words"}, None
    if name == "get_ticket":
        try:
            t = board.show(int(args.get("id")))
        except (TypeError, ValueError):
            t = None
        if not t or (t.get("done") and t.get("project") != "Life"):
            raise LookupError(f"there is no open ticket {args.get('id')}")
        seen.update((int(t["id"]), f"read:{int(t['id'])}"))
        return clerk_ticket_view(t), None
    if name == "add_comment":
        tid, t = target(CLERK_PROJECTS)
        text = str(args.get("text") or "").strip()
        if not text:
            raise ValueError("text is empty")
        text = re.sub(r"^(clerk|manager)\s*:\s*", "", text, flags=re.I)
        body = f"clerk: {text}\n\n(from Andy's {item.get('source') or 'memo'} {item['id']}; filed by the local clerk while Claude was out)"
        board.comment(tid, body)
        return {"ok": True}, {"id": aid, "tool": name, "ticket": tid, "title": t["title"], "args": {"text": text}, "after": body}
    if name == "create_ticket":
        title = str(args.get("title") or "").strip()[:120]
        label = str(args.get("time_label") or "")
        if not title:
            raise ValueError("title is empty")
        if label not in CLERK_TIME_LABELS:
            raise ValueError(f"time_label must be one of {', '.join(CLERK_TIME_LABELS)} (split bigger work)")
        due = clerk_date_ok(args.get("due"))
        steps = args.get("steps") or []
        steps = [steps] if isinstance(steps, str) else [str(s).strip() for s in steps if str(s).strip()]
        memo = str(item.get("text", "")).replace("\n", " ")
        desc = (f"## Now (updated {stamp})\n\n{str(args.get('now') or '').strip()}\n\n**Next steps**\n\n" + "".join(f"- [ ] {s}\n" for s in steps or ["(the manager adds the steps)"])
                + f"\n## History\n\n- {stamp} clerk (local model, from {item['id']}): \"{memo[:400]}{'...' if len(memo) > 400 else ''}\"\n")
        tid = board.add(title, desc, label, due)
        seen.add(tid)
        return {"ok": True, "id": tid}, {"id": aid, "tool": name, "ticket": tid, "title": title, "args": dict(args), "after": {"id": tid, "bucket": "Inbox", "label": label, "due": due}}
    if name == "move_ticket":
        tid, t = target()
        bucket = args.get("bucket")
        if bucket not in CLERK_BUCKETS:
            raise ValueError(f"bucket must be one of {', '.join(CLERK_BUCKETS)}")
        due = clerk_date_ok(args.get("due"))
        before = {"bucket": t.get("bucket"), "due": (t.get("due") or "")[:10] or None}
        board.update(tid, bucket=bucket, due=due)
        sync = (before["bucket"] == "Today") != (bucket == "Today")          # into or out of Today: the manager keeps ~/manager/today.json in step
        return {"ok": True}, {"id": aid, "tool": name, "ticket": tid, "title": t["title"], "args": dict(args), "before": before, "after": {"bucket": bucket, "due": due or before["due"]},
                              **({"today_sync": True} if sync else {})}
    if name == "tick_checklist":
        tid, t = target()
        k, line = clerk_checklist_line(t.get("description"), str(args.get("item") or ""))
        lines = t["description"].split("\n")
        lines[k] = line.replace("[ ]", "[x]", 1)
        board.update(tid, desc="\n".join(lines))
        return {"ok": True, "ticked": line.strip()[6:]}, {"id": aid, "tool": name, "ticket": tid, "title": t["title"], "args": dict(args), "before": line.strip(), "after": lines[k].strip()}
    if name == "update_description":
        tid, t = target()
        old = t.get("description") or ""
        if f"read:{tid}" not in seen:
            raise ValueError(f"call get_ticket {tid} and read the description first")
        if len(old) > CLERK_DESC_MAX:
            raise ValueError(f"ticket {tid}'s description is too long to rewrite safely: use add_comment instead")
        now_txt = "\n".join(l for l in str(args.get("now") or "").splitlines() if not l.lstrip().startswith("#")).strip()      # the code writes the headings
        steps = args.get("steps") or []
        steps = [steps] if isinstance(steps, str) else [str(s).strip() for s in steps if str(s).strip()]
        if not now_txt:
            raise ValueError("now is empty")
        body = f"{now_txt}\n\n**Next steps**\n\n" + "".join(f"- [ ] {s}\n" for s in steps)
        memo = str(item.get("text", "")).replace("\n", " ")
        line = (f"- {stamp} clerk rewrote the description (undo: `hyperbeam clerk undo {aid}`; from {item['id']}: "
                f"\"{memo[:200]}{'...' if len(memo) > 200 else ''}\")\n")
        head, sep, hist = old.partition("\n## History")
        new = f"## Now (updated {stamp})\n\n{body}\n## History" + (hist.rstrip("\n") + "\n" if sep else "\n\n") + line
        board.update(tid, desc=new)
        t["description"] = new
        return {"ok": True}, {"id": aid, "tool": name, "ticket": tid, "title": t["title"], "args": dict(args), "before": old, "after": new}
    raise ValueError(f"unknown tool {name}")


class ClerkHTTPError(Exception):
    """An HTTP error from Ollama, with the response body (Ollama says what went wrong there: for example `error parsing tool call`)."""

    def __init__(self, status, body):
        self.status, self.body = status, body
        super().__init__(f"HTTP {status}: {body.strip()[:300] or '(empty body)'}")


def clerk_ollama(path, body, timeout=900):
    req = urllib.request.Request(CLERK_OLLAMA + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise ClerkHTTPError(e.code, e.read().decode("utf-8", "replace")[:3000]) from None


def clerk_think_arg(model, think):
    """gpt-oss cannot switch thinking off, only down: False -> "low"."""
    if think is False and model.startswith("gpt-oss"):
        return "low"
    return think


def clerk_chat(model, messages, think=None, timeout=900):
    # keep_alive: the model stays loaded between items, so loading is paid once; num_ctx 8192 holds the ~1800-token prompt + tools and a few rounds
    body = {"model": model, "messages": messages, "tools": clerk_tools(), "stream": False, "keep_alive": "30m",
            "options": {"temperature": 0, "num_ctx": 8192, "num_predict": CLERK_PREDICT}}
    if think is not None:
        body["think"] = clerk_think_arg(model, think)
    return clerk_ollama("/api/chat", body, timeout=timeout)


def clerk_strip_think(s):
    """Some builds (qwen3 here) think inside the content even with think=false: -> (content without the thinking, thinking chars)."""
    s = s or ""
    if "</think>" in s:
        th, _, rest = s.rpartition("</think>")
        return rest.strip(), len(th)
    return s.strip(), 0


def clerk_item_text(item):
    ref = str(item.get("ref") or "")
    kind, _, num = ref.partition(":")
    head = f"queue item {item['id']} ({item.get('source') or 'memo'}"
    if kind == "task" and num.isdigit():
        head += f", a comment Andy wrote on ticket {num}" + (f" \"{item['title']}\"" if item.get("title") else "")
    elif ref:
        head += f", in reply to {ref}"
    return f"{head}, at {item.get('at') or '?'}):\n\n{str(item.get('text', ''))[:4000]}"


def clerk_shrink(msgs):
    """Make the conversation smaller: the oldest tool result that is not yet short is replaced by a note. -> True if something was dropped."""
    for m in msgs:
        if m.get("role") == "tool" and len(m.get("content") or "") > 60:
            m["content"] = json.dumps({"note": "an old result was dropped to save room"})
            return True
    return False


def clerk_case_limit():
    """Seconds one item may take in a real run (clerk run, the listener, chat): config clerk_case_s, default 1200."""
    try:
        return int(cfg_get("clerk_case_s")) or 1200
    except (TypeError, ValueError):
        return 1200


def clerk_where(res, t0, what):
    """The reason an item was left, naming the last step: "timed out after get_ticket 35, round 2, 640 s"."""
    c = (res["calls"] or [{}])[-1]
    step = (c["tool"] + (f" {c['args']['id']}" if isinstance(c.get("args"), dict) and c["args"].get("id") is not None else "")) if c.get("tool") else "no step yet"
    return f"{what} after {step}, round {res['turns']}, {time.time() - t0:.0f} s"


def clerk_handle(item, model, board, chat=clerk_chat, think=None, now=None, limit_s=CLERK_CASE_S, trace=None, convo=None):
    """Let the model handle one queue item, in at most limit_s seconds. -> {outcome: done|left, timeout, summary, actions, calls, bad_ids, errors, turns, stats, raw, msgs}.
    Nothing is logged here. trace(kind, **data): a live view (start, round, think, say, call, result, error, end: see clerk_trace_lines). convo: a dict that keeps the
    conversation (messages and seen tickets) between items, so a chat can go on ("no, the other ticket"); fresh when empty."""
    res = {"id": item["id"], "outcome": "left", "timeout": False, "summary": "", "actions": [], "calls": [], "bad_ids": [], "errors": [], "turns": 0, "raw": [], "today_sync": False, "done": "", "remaining": "", "context": "",
           "stats": {"eval": 0, "eval_s": 0.0, "prompt": 0, "prompt_s": 0.0, "load_s": 0.0, "think_chars": 0, "wall_s": 0.0}}
    tr = trace or (lambda kind, **d: None)
    seen, ctx = (convo.setdefault("seen", set()) if convo is not None else set()), []
    tr("start", item=item, model=model)
    ref = str(item.get("ref") or "")
    if ref.startswith("task:") and ref[5:].isdigit():
        seen.update((int(ref[5:]), f"read:{int(ref[5:])}"))        # its description is in the first message
        t = board.show(int(ref[5:]))
        ctx.append(f"Ticket {ref[5:]} (the one this comment is on): " + (json.dumps(clerk_ticket_view(t), ensure_ascii=False) if t and not t.get("done") else "closed or gone"))
    # Each model round costs minutes on this machine (the qwen3 builds think ~1500 tokens per round): the first search is done here, so a clear item takes one round.
    hits = clerk_search(board.tasks(with_done=True), str(item.get("text", ""))[:1500], n=6)
    seen.update(h["id"] for h in hits)
    ctx.append("Possible tickets (a search on the item's words; may be unrelated): " + (json.dumps(hits, ensure_ascii=False) if hits else "none"))
    system = clerk_system(now) + ("\n/no_think" if think is False and model.startswith("qwen3") else "")    # hybrid qwen3 builds honour it; Thinking-2507 ones do not
    user = {"role": "user", "content": clerk_item_text(item) + "\n\n" + "\n\n".join(ctx)}
    if convo is not None and convo.get("msgs"):
        msgs = convo["msgs"]
        msgs.append(user)
    else:
        msgs = [{"role": "system", "content": system}, user]
        if convo is not None:
            convo["msgs"] = msgs
    t0, nudged, fails, hangs = time.time(), False, 0, 0
    try:
        return clerk_rounds(item, model, board, chat, think, now, limit_s, trace, res, tr, seen, ref, msgs, t0, nudged, fails, hangs)
    except Exception as e:
        e.clerk_where = clerk_where(res, t0, "error")           # clerk_run puts the last step in the reason
        raise


def clerk_rounds(item, model, board, chat, think, now, limit_s, trace, res, tr, seen, ref, msgs, t0, nudged, fails, hangs):
    for _ in range(CLERK_TURNS):
        left_s = limit_s - (time.time() - t0) if limit_s else None
        if left_s is not None and left_s <= 1:
            res["timeout"], res["summary"] = True, clerk_where(res, t0, "timed out")
            break
        res["turns"] += 1
        while sum(len(json.dumps(m)) for m in msgs) > CLERK_CTX_CHARS and clerk_shrink(msgs):
            pass
        t_round = time.time()
        try:
            round_s = min(left_s, CLERK_ROUND_S) if left_s else CLERK_ROUND_S
            r = chat(model, msgs, think, timeout=round_s) if chat is clerk_chat else chat(model, msgs, think)
        except (TimeoutError, urllib.error.URLError, ClerkHTTPError, ValueError) as e:
            slow = isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError)
            if isinstance(e, urllib.error.URLError) and not slow:
                raise
            if slow and (left_s is None or left_s > CLERK_ROUND_S + 1):      # one round over CLERK_ROUND_S: a hang, not the item's limit
                hangs += 1
                res["errors"].append(f"one round took over {CLERK_ROUND_S} s (hang): aborted")
                tr("error", text=res["errors"][-1])
                if hangs >= 2:
                    res["summary"] = clerk_where(res, t0, "error: hung twice")
                    break
                msgs.append({"role": "user", "content": "Your last answer took too long. Answer with exactly one valid tool call, briefly."})
                continue
            if slow:
                res["timeout"], res["summary"] = True, clerk_where(res, t0, "timed out")
                break
            # an HTTP 5xx or an unreadable answer (Ollama's tool-call parser failing on the model's output, seen as `500` after a full generation): keep the body, try again
            body = e.body if isinstance(e, ClerkHTTPError) else f"unreadable answer: {e}"
            status = e.status if isinstance(e, ClerkHTTPError) else None
            res["errors"].append(f"ollama {'HTTP ' + str(status) if status else 'error'} after {time.time() - t_round:.0f} s: {body.strip()[:500] or '(empty body)'}")
            res["raw"].append({"round": res["turns"], "error": str(e), "body": body, "status": status, "seconds": time.time() - t_round})
            tr("error", text=res["errors"][-1])
            if status is not None and status < 500:
                res["summary"] = clerk_where(res, t0, f"error: {e}")
                break
            fails += 1
            if fails == 1:
                msgs.append({"role": "user", "content": "Your last answer could not be read. Answer with exactly one valid tool call."})
                tr("error", text="retrying: asked for exactly one valid tool call")
            elif fails == 2:
                clerk_shrink(msgs)
                tr("error", text="retrying with a smaller context (oldest tool result dropped)")
            else:
                res["summary"] = clerk_where(res, t0, f"error: {e}")
                break
            continue
        res["raw"].append({"round": res["turns"], "response": r, "seconds": time.time() - t_round})
        st = res["stats"]
        st["eval"] += r.get("eval_count") or 0
        st["eval_s"] += (r.get("eval_duration") or 0) / 1e9
        st["prompt"] += r.get("prompt_eval_count") or 0
        st["prompt_s"] += (r.get("prompt_eval_duration") or 0) / 1e9
        st["load_s"] += (r.get("load_duration") or 0) / 1e9
        m = r.get("message") or {}
        content, tc = clerk_strip_think(m.get("content"))
        st["think_chars"] += tc + len(m.get("thinking") or "")
        calls = m.get("tool_calls") or []
        msgs.append({"role": "assistant", "content": content, "tool_calls": calls} if calls else {"role": "assistant", "content": content})
        tr("round", n=res["turns"], seconds=time.time() - t_round, tokens=r.get("eval_count") or 0, tps=(r.get("eval_count") or 0) / max((r.get("eval_duration") or 0) / 1e9, 1e-9),
           prompt=r.get("prompt_eval_count") or 0)
        if m.get("thinking"):
            tr("think", text=m["thinking"])
        if content:
            tr("say", text=content)
        if not calls:
            if nudged:
                res["summary"] = "no tool call: " + content[:200]
                break
            nudged = True
            msgs.append({"role": "user", "content": "Answer with a tool call: finish, leave_for_manager, or one of the other tools."})
            continue
        end = None
        for c in calls:
            f = c.get("function") or {}
            name, args = f.get("name", ""), f.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {}
            res["calls"].append({"tool": name, "args": args})
            tr("call", tool=name, args=args)
            if name in ("finish", "leave_for_manager"):
                end = (name, args)
                msgs.append({"role": "tool", "tool_name": name, "content": json.dumps({"ok": True})})       # keeps a chat's next line well formed
                continue
            try:
                out, act = clerk_exec(board, item, name, args, seen, now)
                if act:
                    res["actions"].append(act)
                    res["today_sync"] = res["today_sync"] or bool(act.get("today_sync"))
            except LookupError as e:
                if str(args.get("id")) != ref[5:] or not ref.startswith("task:"):     # the item's own (closed) ticket is not made up
                    res["bad_ids"].append(args.get("id"))
                res["errors"].append(f"{name}: {e}")
                out = {"error": str(e)}
            except (ValueError, RuntimeError, TypeError) as e:
                res["errors"].append(f"{name}: {e}")
                out = {"error": str(e)}
            msgs.append({"role": "tool", "tool_name": name, "content": json.dumps(out, ensure_ascii=False)})
            tr("result", tool=name, out=out)
        if end:
            a = end[1] if isinstance(end[1], dict) else {}
            said = str(a.get("summary") or a.get("reason") or "")
            if end[0] == "finish" and res["actions"]:
                res["outcome"], res["summary"] = "done", said[:300]
            else:
                res["outcome"] = "partial" if end[0] == "leave_for_manager" and res["actions"] else "left"       # partial: it did something, the rest is the manager's
                res["summary"] = (said or "finish without an action")[:300]
                if end[0] == "leave_for_manager":
                    res["done"], res["remaining"], res["context"] = (str(a.get(k) or "").strip()[:n] for k, n in (("done", 400), ("remaining", 1500), ("context", 800)))
            break
    else:
        res["summary"] = clerk_where(res, t0, f"no decision in {CLERK_TURNS} rounds")
    if res["actions"] and res["outcome"] == "left":          # it did something, then stopped (timeout, error, no decision): the manager must know
        res["outcome"] = "partial"
    res["stats"]["wall_s"] = time.time() - t0
    res["msgs"] = json.loads(json.dumps(msgs))          # a snapshot of what the model was given (a chat goes on with the same list)
    tr("end", res=res)
    return res


def clerk_items(queue_file=None):
    """Unhandled queue items (latest status `new`) the clerk may look at: not card replies or close notes."""
    try:
        text = Path(queue_file or CLERK_QUEUE()).read_text()
    except OSError:
        return []
    return [q for q in parse_queue(text) if q.get("source") not in CLERK_SKIP_SOURCES and str(q.get("text", "")).strip() and q.get("clerk") != "partial"]     # partial: done once, the rest is the manager's


def clerk_append(path, obj):
    """Append a JSON line under the same flock dashbeam uses (<file>.lock)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(path.name + ".lock"), "a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")


def clerk_link(tid, title):
    return f"[#{tid} {title}]({CLERK_WEB}/tasks/{tid})" if tid and tid > 0 else f"(new) {title}"


def clerk_action_text(a):
    t = a["tool"]
    if t == "add_comment":
        return f"commented: {a['args']['text'][:140]}"
    if t == "create_ticket":
        return f"created in Life > Inbox ({a['after']['label']}" + (f", due {a['after']['due']}" if a['after'].get('due') else "") + ")"
    if t == "move_ticket":
        return f"moved {a['before']['bucket']} {a['before']['due'] or ''} -> {a['after']['bucket']} {a['after']['due'] or ''}".replace("  ", " ")
    if t == "update_description":
        return f"rewrote the description ({a['after'].count('- [ ]')} steps; the old text is saved)"
    if t == "tick_checklist":
        return f"ticked: {a['after'][6:120]}"
    return t


def clerk_did_text(r):
    """One line: what the clerk did on an item (its own `done` line, else made from the actions)."""
    return (r.get("done") or "").strip() or "; ".join(f"{a['tool']} {('#' + str(a['ticket'])) if a['ticket'] > 0 else '(new)'}: {clerk_action_text(a)}"[:160] for a in r.get("actions") or [])


def clerk_card_text(results, model):
    lines = [f"The local clerk ({model}) worked first on the queue. Undo anything wrong: `hyperbeam clerk undo ID` (every action is in ~/manager/clerk-log.jsonl).", ""]
    for r in results:
        for a in r["actions"]:
            lines.append(f"- {clerk_link(a['ticket'], a['title'])}: {clerk_action_text(a)} (from {r['id']}" + (f", undo {a['id']}" if a.get("id") else "") + ")"
                         + (" **Today changed**" if a.get("today_sync") else ""))
    done = [r["id"] for r in results if r["outcome"] == "done"]
    part = [r for r in results if r["outcome"] == "partial"]
    left = [r for r in results if r["outcome"] not in ("done", "partial")]
    if any(a.get("today_sync") for r in results for a in r["actions"]):
        lines += ["", CLERK_TODAY_NOTE + "."]
    if done:
        lines += ["", "Marked clerk-done (re-check): " + ", ".join(done)]
    if part:
        lines += ["", "Partly done (clerk-partial), the rest is for you: " + "; ".join(f"{r['id']} ({(r.get('remaining') or r['summary'])[:200]})" for r in part)]
    if left:
        lines += ["", "Left in the queue for you: " + "; ".join(f"{r['id']} ({r['summary'][:200]})" for r in left)]
    return "\n".join(lines)


def clerk_card_add(title, text, refs):
    args = ["dashbeam", "card", "add", "--kind", "report", "--title", title, "--text", text]
    for t in refs:
        args += ["--ref", f"task:{t}"]
    r = subprocess.run(args, capture_output=True, text=True, timeout=30)
    return (r.stdout or r.stderr).strip()


def clerk_claude_out(rl=None, screen=None, now=None):
    """Is Claude out? A live 5-hour or weekly window at 100% in rate-limits.json, or the manager pane showing a usage-limit message. -> (bool, why)."""
    now = now or time.time()
    rl = rate_limits() if rl is None else rl
    for k, label in (("five_hour", "5-hour"), ("seven_day", "weekly")):
        w = (rl or {}).get(k) or {}
        if (w.get("used_percentage") or 0) >= 100 and (w.get("resets_at") or 0) > now:
            return True, f"{label} usage at {w['used_percentage']}%"
    if screen is None:
        try:
            pane = manager_pane()
            screen = tmux("capture-pane", "-p", "-t", pane, check=False).stdout if pane else ""
        except Exception:
            screen = ""
    tail = "\n".join((screen or "").rstrip().split("\n")[-15:])
    if CLERK_LIMIT_RE.search(tail):
        return True, "the manager pane shows a usage limit"
    used = ", ".join(f"{k} {((rl or {}).get(k) or {}).get('used_percentage', '?')}%" for k in ("five_hour", "seven_day"))
    return False, f"Claude is not out ({used})"


def clerk_model_ok(model):
    """-> None if Ollama runs and has the model, else what is wrong."""
    try:
        names = [m["name"] for m in json.loads(urllib.request.urlopen(CLERK_OLLAMA + "/api/tags", timeout=5).read()).get("models", [])]
    except Exception as e:
        return f"Ollama is not answering on {CLERK_OLLAMA} ({e}); it runs as the system service `ollama`"
    if model not in names and f"{model}:latest" not in names:
        return f"model {model} is not installed (have: {', '.join(names) or 'none'}); `ollama pull {model}`"
    return None


def clerk_record(item, r, model, run_id, log_file, writes, source=None):
    """The log lines of one item (clerk-log.jsonl): one per action, one for the outcome. -> the time stamp."""
    stamp = datetime.datetime.now().isoformat(timespec="seconds")
    extra = {"source": source} if source else {}
    for a in r["actions"]:
        clerk_append(log_file or CLERK_LOG(), {"id": a.get("id"), "at": stamp, "run": run_id, "queue_id": item["id"], "model": model, "tool": a["tool"], "ticket": a["ticket"],
                                               "args": a["args"], "before": a.get("before"), "after": a.get("after"), **({"today_sync": True} if a.get("today_sync") else {}), **extra})
    clerk_append(log_file or CLERK_LOG(), {"at": stamp, "run": run_id, "queue_id": item["id"], "model": model, "tool": "finish" if r["outcome"] == "done" else "leave_for_manager",
                                           "summary": r["summary"], "writes": writes,
                                           **({"partial": True, "done": r.get("done"), "remaining": r.get("remaining"), "context": r.get("context")} if r["outcome"] == "partial" else {}), **extra})
    return stamp


def clerk_run(dry=False, model=None, board=None, queue_file=None, log_file=None, chat=clerk_chat, out=clerk_say, limit=None, only=None, card=clerk_card_add, think=None, now=None, results_out=None, limit_s=None):
    """One pass over the unhandled queue. Dry run: reads the real board, prints what it would do, writes nothing (no log, no queue, no card). -> exit code."""
    model = model or cfg_get("clerk_model")
    limit_s = limit_s if limit_s is not None else clerk_case_limit()
    items = clerk_items(queue_file)
    if only:
        items = [i for i in items if i["id"] in only]
    items = items[:limit] if limit else items
    if not items:
        out("clerk: nothing unhandled in the queue")
        return 0
    if board is None:
        bad = clerk_model_ok(model)
        if bad:
            out(f"clerk: {bad}")
            return 1
        board = ClerkPlanbeam(dry=dry)
    run_id, results = uuid.uuid4().hex[:8], []
    out(f"clerk: {len(items)} item(s), model {model}{' (dry run: nothing is written)' if dry else ''}")
    for item in items:
        n0 = len(board.writes)
        tracer = ClerkTrace(file=(Path(log_file).with_name("clerk-trace.log") if log_file else CLERK_TRACE()), dry=dry)     # `hyperbeam clerk watch` shows it live
        try:
            r = clerk_handle(item, model, board, chat, think, now, limit_s=limit_s, trace=tracer)
        except Exception as e:                            # Ollama died: the item stays in the queue
            why = f"{getattr(e, 'clerk_where', 'error')}: {e}"          # then the next item runs
            r = {"id": item["id"], "outcome": "left", "summary": why, "actions": [], "calls": [], "bad_ids": [], "errors": [str(e)], "stats": {"wall_s": 0}}
            tracer("error", text=why)
            tracer("end", res=r)
        results.append(r)
        out(f"\n[{item['id']}] {listen_clip(str(item.get('text', '')))[:160]!s}".replace("\n", " "))
        for a in r["actions"]:
            out(f"  {'would ' if dry else ''}{a['tool']} {clerk_link(a['ticket'], a['title'])}: {clerk_action_text(a)}")
        for e in r["errors"]:
            out(f"  (refused: {e})")
        out(f"  -> {'clerk-done' if r['outcome'] == 'done' else 'clerk-partial, the rest is for the manager' if r['outcome'] == 'partial' else 'left for the manager'}: {r['summary']} ({r['stats'].get('wall_s', 0):.0f} s)")
        if r["outcome"] == "partial":
            out(f"     clerk did: {clerk_did_text(r)}\n     left for you: {r.get('remaining') or '(the rest of the memo)'}" + (f"\n     context: {r['context']}" if r.get("context") else ""))
        if r.get("today_sync"):
            out(f"     {CLERK_TODAY_NOTE}")
        if dry:
            continue
        stamp = clerk_record(item, r, model, run_id, log_file, len(board.writes) - n0)
        if r["outcome"] == "done":
            clerk_append(queue_file or CLERK_QUEUE(), {"id": item["id"], "status": "clerk-done", "at": stamp, "note": f"clerk ({model}): {r['summary']}" + (f". {CLERK_TODAY_NOTE}" if r.get("today_sync") else ""),
                                                       **({"today_sync": True} if r.get("today_sync") else {})})
        elif r["outcome"] == "partial":      # still `new` (the manager handles the rest), but marked: parse_queue merges these fields into the item
            clerk_append(queue_file or CLERK_QUEUE(), {"id": item["id"], "clerk": "partial", "at": stamp, "clerk_done": clerk_did_text(r), "clerk_remaining": r.get("remaining") or "",
                                                       "clerk_context": r.get("context") or "", "clerk_reason": r["summary"], **({"today_sync": True} if r.get("today_sync") else {})})
    if results_out is not None:
        results_out += results
    acts = [a for r in results for a in r["actions"]]
    if acts and not dry:
        refs = list(dict.fromkeys(a["ticket"] for a in acts if a["ticket"] > 0))
        out(card(f"Clerk did {len(acts)} thing{'s' if len(acts) != 1 else ''}", clerk_card_text(results, model), refs))
    done, part = sum(r["outcome"] == "done" for r in results), sum(r["outcome"] == "partial" for r in results)
    out(f"\nclerk: {len(acts)} action(s), {done} item(s) {'would be ' if dry else ''}marked clerk-done, {part} clerk-partial, {len(results) - done - part} left for the manager")
    return 0


# ---- undo: take an action back, from the log ----

def clerk_key(l):
    """The identity of a log line (the id; lines from before the ids have none)."""
    return l.get("id") or f"{l.get('queue_id')}/{l.get('tool')}/{l.get('ticket')}/{l.get('at')}"


def clerk_undo_find(ident, log_file=None):
    """The write actions to undo for ident (a log id such as a-1b2c3d, or a queue id: all of that item's), newest first, leaving out the ones already undone."""
    try:
        lines = [json.loads(l) for l in Path(log_file or CLERK_LOG()).read_text().splitlines() if l.strip()]
    except OSError:
        return []
    undone = {l.get("undoes") for l in lines if l.get("tool") == "undo"}
    acts = [l for l in lines if l.get("tool") in CLERK_WRITES and l.get("id") == ident] or [l for l in lines if l.get("tool") in CLERK_WRITES and l.get("queue_id") == ident]
    return [l for l in reversed(acts) if clerk_key(l) not in undone]


def clerk_undo_step(board, a):
    """-> (what it would do, a function that does it or None, why not). Reads the ticket as it is now: a change made since (by hand) is never overwritten."""
    tid, tool = a["ticket"], a["tool"]
    t = board.show(tid) if tid else None
    if not t:
        return f"{tool} #{tid}: the ticket is gone", None, "no such ticket"
    now = (t.get("description") or "")
    head = f"#{tid} {t['title'][:60]}"
    if tool == "update_description":
        if now.strip() != (a.get("after") or "").strip():
            return f"restore the description of {head}", None, "the description was changed after the clerk's rewrite (by hand?); the old text is in the log line " + clerk_key(a)
        return f"restore the description of {head} ({len(a.get('before') or '')} characters, as before the rewrite)", lambda: board.update(tid, desc=a.get("before") or ""), None
    if tool == "move_ticket":
        b, af = a.get("before") or {}, a.get("after") or {}
        if t.get("bucket") != af.get("bucket"):
            return f"move {head} back", None, f"it is in {t.get('bucket')} now, not where the clerk put it ({af.get('bucket')})"
        return (f"move {head} back: {af.get('bucket')} {af.get('due') or ''} -> {b.get('bucket')} {b.get('due') or '(no due date)'}".replace("  ", " "),
                lambda: board.update(tid, bucket=b.get("bucket"), due=b.get("due"), no_due=not b.get("due") and bool(af.get("due"))), None)
    if tool == "tick_checklist":
        lines = now.split("\n")
        ks = [k for k, l in enumerate(lines) if l.strip() == (a.get("after") or "").strip()]
        if len(ks) != 1:
            return f"untick a line of {head}", None, "that line is not there (once) any more"
        def untick():
            lines[ks[0]] = lines[ks[0]].replace("[x]", "[ ]", 1)
            board.update(tid, desc="\n".join(lines))
        return f"untick on {head}: {(a.get('before') or '')[6:100]}", untick, None
    if tool == "add_comment":
        return f"post a reply on {head}: \"clerk: ignore my comment above (undone)\" (comments are not deleted)", lambda: board.comment(
            tid, f"clerk: ignore my comment above (undone)\n\n(my comment from {a.get('queue_id')} was: {str((a.get('args') or {}).get('text', ''))[:200]})"), None
    if tool == "create_ticket":
        return f"{head} was created by the clerk", None, "the clerk never deletes: close it by hand"
    return f"{tool} {head}", None, "not undoable"


def clerk_undo(ident, yes=False, board=None, log_file=None, out=clerk_say):
    """hyperbeam clerk undo ID [--yes]: show what taking back the clerk's action(s) would do; with --yes do it and log it. -> exit code."""
    acts = clerk_undo_find(ident, log_file)
    if not acts:
        out(f"clerk undo: no action to undo for {ident} (a log id such as a-1b2c3d, or a queue id; already undone ones are skipped; `grep {ident} ~/manager/clerk-log.jsonl`)")
        return 1
    board = board or ClerkPlanbeam(dry=not yes)
    out(f"clerk undo {ident}: {len(acts)} action(s), newest first" + ("" if yes else " (nothing is changed without --yes)"))
    sync, ok = False, True
    for a in acts:                              # one at a time, each on the board as the one before left it (in a preview only on the in-memory copy of a dry board)
        what, fn, why = clerk_undo_step(board, a)
        out(f"  [{clerk_key(a)}] {what}" + (f"\n      cannot: {why}" if why else ""))
        ok = ok and bool(fn)
        if fn and (yes or getattr(board, "dry", False)):
            fn()
        if fn and yes:
            clerk_append(log_file or CLERK_LOG(), {"at": datetime.datetime.now().isoformat(timespec="seconds"), "tool": "undo", "undoes": clerk_key(a), "queue_id": a.get("queue_id"), "ticket": a["ticket"]})
        sync = sync or (bool(fn) and bool(a.get("today_sync")))
    if sync:
        out(f"  {CLERK_TODAY_NOTE} (tell the manager)")
    if not yes:
        out("clerk undo: this was a preview; add --yes to do it")
    return 0 if ok else 2


# ---- bench: how good is each local model at this? ----

def clerk_bench_load(path=None):
    """The cases file: {"board": [tasks], "cases": [{id, item, expect: {actions: [[tool, ticket|null], ...] (empty = leave), bucket?}, tags}]}.
    Default ~/manager/clerk-bench/cases.json (real memos, local only), else the made-up sample in this repo."""
    p = Path(path) if path else CLERK_BENCH_DIR() / "cases.json"
    if not p.exists() and not path:
        p = HERE / "clerk" / "sample-cases.json"
    return p, json.loads(p.read_text())


def clerk_score(case, r):
    """-> {action, ticket, leave_ok, acted_wrongly}. action: the set of write tools matches the expected one (extra comments next to a tick/move are fine);
    ticket: every write is on an expected ticket (a create counts as `new`)."""
    exp = [(a[0], a[1]) for a in case["expect"].get("actions", [])]
    got = [(a["tool"], a["ticket"] if a["tool"] != "create_ticket" else None) for a in r["actions"]]
    want_tools, got_tools = {t for t, _ in exp}, {t for t, _ in got}
    if not exp:
        ok = not got and r["outcome"] not in ("done", "partial")
        return {"action": ok, "ticket": ok, "leave_ok": ok, "acted_wrongly": bool(got)}
    extra = got_tools - want_tools - set(case["expect"].get("optional", [])) - ({"add_comment"} if want_tools & {"tick_checklist", "move_ticket"} else set())
    action = want_tools <= got_tools and not extra
    if case["expect"].get("outcome") and action:            # e.g. "left": file the simple part, leave the rest for the manager ("left" also takes a partial hand-off)
        action = r["outcome"] == case["expect"]["outcome"] or (case["expect"]["outcome"] == "left" and r["outcome"] == "partial")
    if case["expect"].get("remaining_has") and action:      # words the hand-off's `remaining` must hold (the facts the manager should not have to search for again)
        action = all(w.lower() in (r.get("remaining") or "").lower() for w in case["expect"]["remaining_has"])
    if case["expect"].get("bucket") and action:
        action = any(a["tool"] == "move_ticket" and a["args"].get("bucket") == case["expect"]["bucket"] for a in r["actions"])
    want_ids = {i for _, i in exp}
    got_ids = {i if i is None or i > 0 else None for _, i in got}
    return {"action": action, "ticket": bool(got_ids) and got_ids <= want_ids | ({None} if "create_ticket" in want_tools else set()) and (want_ids - {None}) <= got_ids,
            "leave_ok": None, "acted_wrongly": False}


def clerk_models():
    """Installed models, smallest first (the bench runs them in this order, so a budget cuts the slow ones)."""
    try:
        ms = json.loads(urllib.request.urlopen(CLERK_OLLAMA + "/api/tags", timeout=5).read()).get("models", [])
    except Exception:
        return []
    return [m["name"] for m in sorted(ms, key=lambda m: m.get("size") or 0)]


def clerk_probe(model):
    """Unload, then a one-line prompt twice (thinking off): -> {load_s, gen_tps, tokens, wall_s (the warm one), thinks (it thought anyway)}. Leaves the model loaded."""
    clerk_ollama("/api/generate", {"model": model, "keep_alive": 0})
    rs = []
    for _ in range(2):
        t0 = time.time()
        r = clerk_ollama("/api/chat", {"model": model, "stream": False, "think": clerk_think_arg(model, False), "keep_alive": "30m",
                                       "messages": [{"role": "user", "content": "Say hi in one short sentence."}],
                                       "options": {"temperature": 0, "num_ctx": 8192, "num_predict": 1024}}, timeout=600)   # the clerk's num_ctx: no reload later
        r["_wall"] = time.time() - t0
        rs.append(r)
    w = rs[1]
    content = (w.get("message") or {}).get("content") or ""
    return {"load_s": (rs[0].get("load_duration") or 0) / 1e9, "gen_tps": (w.get("eval_count") or 0) / max((w.get("eval_duration") or 0) / 1e9, 1e-9),
            "tokens": w.get("eval_count") or 0, "wall_s": w["_wall"],
            "thinks": bool((w.get("message") or {}).get("thinking")) or "</think>" in content or (w.get("eval_count") or 0) > 60}


def clerk_pick(data, key, n):
    """The cases named in data[key] (e.g. "quick": 3 ids, "subset": 5 ids), else the first n."""
    want = data.get(key) or []
    got = [c for c in data["cases"] if c["id"] in want]
    return got or data["cases"][:n]


def clerk_bench(cases_path=None, models=None, thinks=None, limit=None, only=None, out=clerk_say, chat=clerk_chat, json_out=None, now=None,
                pick="subset", case_s=CLERK_CASE_S, budget_s=45 * 60):
    """Run the cases on a fresh copy of the bench board, model after model (smallest first), thinking off unless asked. Nothing real is touched.
    pick: "quick" (3 cases), "subset" (5), "all". Each model is loaded once (probe: load time, tok/s), then each case gets at most case_s seconds (else
    "timeout"); after budget_s the remaining models/cases are skipped. Prints a markdown table and writes the details as JSON. -> exit code."""
    p, data = clerk_bench_load(cases_path)
    cases = data["cases"] if pick == "all" or only else clerk_pick(data, pick, 3 if pick == "quick" else 5)
    cases = [c for c in cases if not only or c["id"] in only][:limit or None]
    now = now or data.get("now") or time.time()
    models = models or clerk_models()
    if not models:
        out("clerk bench: no models (is Ollama running? `ollama list`)")
        return 1
    t_start = time.time()
    out(f"clerk bench: {len(cases)} cases ({pick}) from {p}, models: {', '.join(models)}; {case_s} s per case, budget {budget_s / 60:.0f} min")
    rows, detail, skipped = [], [], []
    for model in models:
        if time.time() - t_start > budget_s:
            skipped.append(model)
            continue
        probe = {}
        if chat is clerk_chat:
            try:
                probe = clerk_probe(model)
            except Exception as e:
                out(f"  {model}: cannot load ({e})")
                continue
            out(f"  {model}: load {probe['load_s']:.1f} s, {probe['gen_tps']:.1f} tok/s, 'say hi' {probe['tokens']} tokens in {probe['wall_s']:.1f} s"
                + (" (it thinks even with thinking off)" if probe["thinks"] else ""))
        for think in thinks or [False]:
            label = f"{model}" + ("" if think is None else f" think={'on' if think else 'off'}")
            res = []
            for c in cases:
                if time.time() - t_start > budget_s:
                    skipped.append(f"{label} {c['id']}")
                    continue
                board = ClerkBoard(data["board"])
                item = dict(c["item"], id=c["item"].get("id") or c["id"])
                try:
                    r = clerk_handle(item, model, board, chat, think, now, limit_s=case_s)
                except Exception as e:
                    r = {"id": item["id"], "outcome": "left", "timeout": False, "summary": f"error: {e}", "actions": [], "calls": [], "bad_ids": [], "errors": [str(e)], "turns": 0,
                         "stats": {"eval": 0, "eval_s": 0, "prompt": 0, "prompt_s": 0, "load_s": 0, "think_chars": 0, "wall_s": 0}}
                sc = clerk_score(c, r)
                res.append((c, r, sc))
                mark = "TIMEOUT" if r.get("timeout") else "ok" if sc["action"] and sc["ticket"] else "WRONG"
                out(f"  {label} {c['id']}: {mark} {r['outcome']} {[a['tool'] + ':' + str(a['ticket']) for a in r['actions']]} {r['stats']['wall_s']:.0f}s, "
                    f"{r['turns']} rounds, {r['stats']['eval']} tokens")
                detail.append({"model": label, "case": c["id"], "tags": c.get("tags", []), "expect": c["expect"], "score": sc, "timeout": r.get("timeout", False),
                               "outcome": r["outcome"], "summary": r["summary"], "actions": r["actions"], "calls": r["calls"], "errors": r["errors"], "turns": r["turns"],
                               "stats": r["stats"]})
            if not res:
                continue
            leave = [s for c, r, s in res if not c["expect"].get("actions")]
            act = [(c, r, s) for c, r, s in res if c["expect"].get("actions")]
            ev, evs = sum(r["stats"]["eval"] for _, r, _ in res), sum(r["stats"]["eval_s"] for _, r, _ in res)
            pr, prs = sum(r["stats"]["prompt"] for _, r, _ in res), sum(r["stats"]["prompt_s"] for _, r, _ in res)
            walls = sorted(r["stats"]["wall_s"] for _, r, _ in res)
            ok = lambda r, s: s["action"] and s["ticket"] and not r.get("timeout")
            rows.append({"model": label, "right_action": sum(bool(s["action"]) and not r.get("timeout") for _, r, s in res),
                         "right_ticket": sum(ok(r, s) for _, r, s in act), "act_cases": len(act),
                         "hallucinated_ids": sum(len(r["bad_ids"]) for _, r, _ in res), "left_ok": sum(bool(s["leave_ok"]) and not r.get("timeout") for c, r, s in res if not c["expect"].get("actions")),
                         "leave_cases": len(leave), "acted_wrongly": sum(s["acted_wrongly"] for s in leave), "timeouts": sum(bool(r.get("timeout")) for _, r, _ in res),
                         "n": len(res), "load_s": probe.get("load_s", 0.0), "probe_tps": probe.get("gen_tps", 0.0), "probe_thinks": probe.get("thinks"),
                         "s_median": walls[len(walls) // 2] if len(walls) % 2 else (walls[len(walls) // 2 - 1] + walls[len(walls) // 2]) / 2, "s_worst": walls[-1],
                         "s_per_item": sum(walls) / len(walls), "gen_tps": ev / evs if evs else 0, "prompt_tps": pr / prs if prs else 0,
                         "tokens_per_item": ev // len(res), "think_chars": sum(r["stats"]["think_chars"] for _, r, _ in res) // len(res)})
        if chat is clerk_chat:
            try:
                clerk_ollama("/api/generate", {"model": model, "keep_alive": 0})      # free the RAM for the next model
            except Exception:
                pass
    out("\n" + clerk_bench_table(rows))
    if skipped:
        out(f"\nnot run (budget of {budget_s / 60:.0f} min used up): {', '.join(skipped)}")
    jf = Path(json_out) if json_out else p.with_name(f"results-{time.strftime('%Y%m%d-%H%M')}.json")
    try:
        jf.write_text(json.dumps({"cases": str(p), "rows": rows, "detail": detail}, indent=1, ensure_ascii=False))
        out(f"details: {jf}")
    except OSError as e:
        out(f"(could not write {jf}: {e})")
    caps = p.with_name("CAPABILITIES.md")
    if caps.exists() and rows:
        try:
            clerk_capabilities_update(caps, rows, detail, pick, p)
            out(f"updated the 'last run' table in {caps}")
        except OSError as e:
            out(f"(could not update {caps}: {e})")
    return 0


CLERK_CAPS_BEGIN, CLERK_CAPS_END = "<!-- bench:begin -->", "<!-- bench:end -->"


def clerk_capabilities_update(path, rows, detail, pick, cases_path):
    """Put the last bench run into CAPABILITIES.md (between the bench markers; appended if the file has none): the table, and one line per case."""
    marks = {c["id"]: c["item"]["text"] for c in json.loads(Path(cases_path).read_text())["cases"]}
    lines = [CLERK_CAPS_BEGIN, f"## Last bench run ({time.strftime('%Y-%m-%d %H:%M')}, {pick})", "", clerk_bench_table(rows), "| case | memo | model | result | s | what it did |", "|---|---|---|---|---|---|"]
    for x in detail:
        res = "TIMEOUT" if x["timeout"] else "ok" if x["score"]["action"] and x["score"]["ticket"] else "WRONG"
        did = ", ".join(f"{a['tool']}:{a['ticket']}" for a in x["actions"]) or x["outcome"]
        lines.append(f"| {x['case']} | {marks.get(x['case'], '')[:60]!r} | {x['model']} | {res} | {x['stats']['wall_s']:.0f} | {did} |".replace("\n", " "))
    block = "\n".join(lines) + "\n" + CLERK_CAPS_END
    text = Path(path).read_text()
    if CLERK_CAPS_BEGIN in text and CLERK_CAPS_END in text:
        head, _, rest = text.partition(CLERK_CAPS_BEGIN)
        text = head + block + rest.partition(CLERK_CAPS_END)[2]
    else:
        text = text.rstrip("\n") + "\n\n" + block + "\n"
    Path(path).write_text(text)


def clerk_bench_table(rows):
    h = ("| model | right action | right ticket | left alone when it should | acted when it must not | hallucinated ids | timeouts | load s | 'say hi' tok/s "
         "| s/case median | s/case worst | tokens/case | gen tok/s | prompt tok/s |\n|---|---|---|---|---|---|---|---|---|---|---|---|---|---|\n")
    return h + "".join(f"| {r['model']} | {r['right_action']}/{r['n']} | {r['right_ticket']}/{r['act_cases']} | {r['left_ok']}/{r['leave_cases']} | {r['acted_wrongly']} | "
                       f"{r['hallucinated_ids']} | {r.get('timeouts', 0)} | {r['load_s']:.0f} | {r.get('probe_tps', 0):.1f} | {r.get('s_median', r['s_per_item']):.0f} | "
                       f"{r.get('s_worst', r['s_per_item']):.0f} | {r.get('tokens_per_item', 0)} | {r['gen_tps']:.1f} | {r['prompt_tps']:.0f} |\n" for r in rows)


def cmd_clerk(a):
    """hyperbeam clerk run [--dry-run] [--model M] [--when-claude-out] [--limit N] [--only ID] | bench [--cases F] [--models A,B] [--think off|on|both] [--limit N] [--only ID]"""
    if a.action == "bench":
        thinks = {"off": [False], "on": [True], "both": [False, True], "default": [None], None: None}[a.think]
        pick = "all" if a.all else "quick" if a.quick else "subset"
        return clerk_bench(a.cases, [m for m in (a.models or "").split(",") if m] or None, thinks, a.limit, set(a.only or []) or None, json_out=a.json_out,
                           pick=pick, case_s=a.case_limit, budget_s=(a.budget if a.budget is not None else 20 if a.quick else 45) * 60)
    think = {"off": False, "on": True, None: None, "both": None, "default": None}[a.think]
    if a.action == "watch":
        return clerk_window("clerk-watch", ["watch"]) if a.window else clerk_watch()
    if a.action == "chat":
        if a.window:
            return clerk_window("clerk", ["chat"] + (["--model", a.model] if a.model else []) + (["--dry-run"] if a.dry_run else []))
        return clerk_chat_repl(a.model, a.dry_run, think)
    if a.action == "undo":
        if not a.id:
            print("clerk undo: which one? A log id (a-1b2c3d, in the card and in ~/manager/clerk-log.jsonl) or a queue id")
            return 1
        return clerk_undo(a.id, a.yes)
    if a.when_claude_out:
        out_, why = clerk_claude_out()
        if not out_:
            print(f"clerk: {why}; nothing to do (--when-claude-out)")
            return 0
        print(f"clerk: Claude is out ({why})")
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    lock = open(DATA_DIR / "clerk.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("clerk: another run is going")
        return 1
    return clerk_run(a.dry_run, a.model, limit=a.limit, only=set(a.only or []) or None, think=think)
