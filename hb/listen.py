# hyperbeam, part 'listen': `hyperbeam listen`, the phone's queue (~/manager/queue.jsonl; memos.md until it exists) and comments on planbeam (Vikunja) tickets are pasted into the manager's
# main pane (`listen_target`; "second" = a second Claude pane), when its Claude is idle with an empty input box (decision 2026-12-04-listener). Runs in the namespace of the `hyperbeam` script: no imports of its own.
LISTEN_POLL = 30
LISTEN_ITEM_MAX = 1500
LISTEN_WEB = "https://xps-1.tail9babd7.ts.net:10000"
LISTEN_UNIT = "hyperbeam-listen.service"
LISTEN_MANAGER_USER = "claude"     # the planbeam account the manager's token posts as: its comments (comment author field) are never items
LISTEN_SKIP =("manager:", "andy (dashbeam):", "andy (voice):")     # the manager's own comments, and the ones dashbeam already put in the queue


def listen_state_file():
    return DATA_DIR / "listen.json"


def listen_load():
    try:
        d = json.loads(listen_state_file().read_text())
    except Exception:
        d = {}
    return {"memos": list(d.get("memos", [])), "comments": list(d.get("comments", [])), "queue": list(d.get("queue", [])), "seeded": bool(d.get("seeded")), "delivered_at": d.get("delivered_at") or 0, **({"waiting_logged": True} if d.get("waiting_logged") else {}),
            **{k: d[k] for k in ("clerk_tried", "clerk_card", "clerk_skip_logged", "wrapped", "compact", "compact_day") if d.get(k)}}


def listen_save(d):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = listen_state_file().with_name("listen.json.new")
    tmp.write_text(json.dumps(d))
    tmp.replace(listen_state_file())


def listen_log(msg):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(DATA_DIR / "listen.log", "a") as f:
        f.write(time.strftime("%F %T ") + msg + "\n")


def parse_memos(text):
    """Open items of memos.md: `- [ ] ...` at the start of a line plus its continuation lines (indented two spaces) -> [(hash of the item, text without the checkbox)]."""
    items, cur = [], None
    for l in text.split("\n"):
        if l.startswith("- [ ] "):
            cur = [l[6:]]
            items.append(cur)
        elif l.startswith("  ") and cur is not None:
            cur.append(l[2:])
        else:
            cur = None
    return [(hashlib.sha1("\n".join(i).encode()).hexdigest()[:16], "\n".join(i).strip()) for i in items]


def parse_queue(text):
    """~/manager/queue.jsonl: one JSON object per line, an item (id, source, text, ref, title...) or a later status line for the same id. Fields of later lines override
    earlier ones; -> [item] in first-seen order whose latest status is `new`."""
    items = {}
    for l in text.splitlines():
        try:
            r = json.loads(l)
            items.setdefault(str(r["id"]), {}).update(r)
        except Exception:
            continue
    return [i for i in items.values() if i.get("status", "new") == "new"]


def queue_line(q):
    """One queue item as a message line: `[id] reply to card c-1 "title": text`, `comment on task 34 "title": text`, `voice memo: text`."""
    src, ref, title = str(q.get("source", "")), str(q.get("ref") or ""), q.get("title") or ""
    kind, _, num = ref.partition(":")
    num = num or str(q.get("card") or q.get("task") or "")
    t = f' "{title}"' if title else ""
    if "card" in src or kind == "card":
        head = f"reply to card {num}{t}"
    elif "comment" in src or "ticket" in src or kind == "task":
        head = f"comment on task {num}{t}" + (f" ({LISTEN_WEB}/tasks/{num})" if num else "")
    elif "voice" in src:
        head = "voice memo"
    else:
        head = (src or "memo") + (f" ({ref})" if ref else "")
    note = f"\n  (clerk looked at it and left it: {q['clerk_left']})" if q.get("clerk_left") else ""
    return f"[{q['id']}] {head}: " + listen_clip(str(q.get("text", ""))).replace("\n", "\n  ") + note


def strip_html(s):
    s = re.sub(r"</p>|<br\s*/?>|</li>", "\n", s or "")
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\n{3,}", "\n\n", s.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&#39;", "'")).strip()


def vikunja_get(cfg, path, params=None):
    url = cfg["url"].rstrip("/") + "/api/v1" + path + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + cfg["token"]})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.loads(r.read())


def planbeam_comments(get=vikunja_get):
    """Comments on the open tasks of the projects in `listen_projects` (Life and Plans) (read only; token from ~/.config/planbeam/config.toml like dashbeam) -> [{id, task, title, project, text}],
    the manager's own (starting `manager:`) left out."""
    f = Path(os.environ.get("PLANBEAM_CONFIG") or Path.home() / ".config/planbeam/config.toml")
    cfg = tomllib.loads(f.read_text())
    if not cfg.get("url") or not cfg.get("token"):
        raise RuntimeError("planbeam config needs url and token")
    wanted = [str(x).lower() for x in cfg_get("listen_projects")]
    projects = [p for p in get(cfg, "/projects", {"per_page": 100}) if p["title"].lower() in wanted or str(p["id"]) in wanted]
    if not projects:
        raise RuntimeError(f"no planbeam project among {cfg_get('listen_projects')}")
    out = []
    for pr in projects:
        for t in get(cfg, f"/projects/{pr['id']}/tasks", {"per_page": 200}):
            for c in get(cfg, f"/tasks/{t['id']}/comments") or []:
                text = strip_html(c.get("comment", ""))
                if str((c.get("author") or {}).get("username", "")).lower() == LISTEN_MANAGER_USER:
                    continue
                if not text.lower().startswith(LISTEN_SKIP):
                    out.append({"id": c["id"], "task": t["id"], "title": t.get("title", ""), "project": pr["title"], "text": text})
    return out


def listen_collect(memos_file, comments_fn, state, queue_file=None):
    """-> (new memos [(hash, text)], new comments [dict], errors [str], new queue items [dict]). The queue file (queue_file, if it exists) replaces memos.md. The first time
    the planbeam side runs, the comments that exist are marked delivered, not sent."""
    errs, memos, comments, queue = [], [], [], []
    try:
        if queue_file and Path(queue_file).exists():
            queue = [q for q in parse_queue(Path(queue_file).read_text()) if str(q["id"]) not in state["queue"]]
        else:
            memos = [m for m in parse_memos(Path(memos_file).read_text()) if m[0] not in state["memos"]]
    except FileNotFoundError:
        pass
    except OSError as e:
        errs.append(f"memos: {e}")
    try:
        allc = comments_fn()
        if not state["seeded"]:
            state["comments"] = sorted({c["id"] for c in allc} | set(state["comments"]))
            state["seeded"] = True
        comments = [c for c in allc if c["id"] not in state["comments"]]
    except Exception as e:
        errs.append(f"planbeam: {e}")
    return memos, comments, errs, queue


def listen_clip(s):
    return s if len(s) <= LISTEN_ITEM_MAX else s[:LISTEN_ITEM_MAX] + " [...]"


def listen_message(memos, comments, queue=()):
    n = [f"{len(queue)} queue item{'s' * (len(queue) != 1)}" if queue else "", f"{len(memos)} memo{'s' * (len(memos) != 1)}" if memos else "", f"{len(comments)} ticket comment{'s' * (len(comments) != 1)}" if comments else ""]
    out = ["[listener] " + ", ".join(x for x in n if x), ""]
    for q in queue:
        out.append(queue_line(q))
    for _, t in memos:
        out.append("memo: " + listen_clip(t).replace("\n", "\n  "))
    for c in comments:
        out.append(f"ticket comment in {c.get('project', 'Life')} on task {c['task']} \"{c['title']}\" ({LISTEN_WEB}/tasks/{c['task']}): " + listen_clip(c["text"]).replace("\n", "\n  "))
    return "\n".join(out) + "\n\nHandle these per the manager role (Listener section)" + (": mark each queue item handled with `dashbeam queue done ID`." if queue else ".")


def listen_pane():
    """Where the listener pastes: `listen_pane` in config.toml (a pane id) if set; else the pane with the tmux pane option @hb_listen set (tmux set -p @hb_listen 1);
    else by `listen_target`: "manager" (the default) = manager_pane(), the one Andy talks to; "second" = the second Claude pane of the manager session's home window.
    None if there is none."""
    want = str(load_cfg().get("listen_pane") or "")
    rows = [l.split("\t") for l in tmux("list-panes", "-s", "-t", f"={MENU}", "-F", "#{pane_id}\t#{pane_current_command}\t#{window_name}\t#{pane_index}\t#{@hb_listen}",
                                        check=False).stdout.splitlines()]
    if want:
        return want if any(r[0] == want for r in rows) else None
    tagged = [r[0] for r in rows if len(r) > 4 and r[4]]
    if tagged:
        return tagged[0]
    first = manager_pane()
    if cfg_get("listen_target") != "second":
        return first
    rest = [r[0] for r in rows if r[1] == "claude" and r[2] == "home" and r[0] != first]
    return rest[0] if rest else None


def pane_ready(pane):
    """Claude is there, not working ('esc to interrupt' on screen), and its input box is on screen and empty (so no typing, no permission prompt)."""
    if not claude_in_pane(pane):
        return False
    screen = tmux("capture-pane", "-p", "-e", "-t", pane, check=False).stdout
    return "esc to interrupt" not in screen and parse_input_box(screen) == ""


def paste_to(pane, text):
    tmux("set-buffer", "-b", "hb-listen", "--", text.strip())
    tmux("paste-buffer", "-p", "-d", "-b", "hb-listen", "-t", pane)
    time.sleep(0.5)
    tmux("send-keys", "-t", pane, "Enter")


def listen_clerk_card(state, results, model, card=None, close=None):
    """One open "Clerk did N things" card per day: the day's results are kept in the listener state; a later batch closes today's card and adds one that lists everything."""
    day = datetime.date.today().isoformat()
    c = state.get("clerk_card") or {}
    if c.get("date") != day:
        c = {"date": day, "card": None, "results": []}
    c["results"] += [{k: r[k] for k in ("id", "outcome", "summary", "actions")} for r in results]
    acts = [a for r in c["results"] for a in r["actions"]]
    state["clerk_card"] = c
    if not acts:
        return
    refs = list(dict.fromkeys(a["ticket"] for a in acts if a["ticket"] > 0))
    title = f"Clerk did {len(acts)} thing{'s' if len(acts) != 1 else ''}"
    if c["card"]:
        try:
            (close or (lambda i: subprocess.run(["dashbeam", "card", "close", i, "--by", "manager", "--status", "dismissed", "--note", "merged into the newer clerk card"],
                                                capture_output=True, text=True, timeout=30)))(c["card"])
        except Exception as e:
            listen_log(f"clerk card close: {e}")
    try:
        out = (card or clerk_card_add)(title, clerk_card_text(c["results"], model), refs)
        m = re.search(r"c-[\w-]+", out or "")
        c["card"] = m.group(0) if m else None
    except Exception as e:
        listen_log(f"clerk card: {e}")


CLERK_RETRY_LEFT_S = 3600            # a left item is looked at again after an hour (or at once when its text changed)
CLERK_RETRY_SKIP_S = 300             # Ollama was down: try again after 5 minutes
CLERK_JOB = {"lock": threading.Lock(), "thread": None, "inflight": set(), "out": [], "current": None, "released": set()}


def listen_clerk_batch(job, items, model, queue_file, board, chat):
    """The background thread: the clerk on the items one after another, each with at most clerk_case_s (default 20 min); nothing here touches the listener state or the manager
    pane. job["current"] is the item it is on; items the poll released (Claude is in: the manager gets them) are skipped. The results go to job["out"] (the next poll picks
    them up); the items are released in the same locked step, so none is ever neither held nor tried."""
    out = []
    try:
        if board is None:
            bad = clerk_model_ok(model)
            if bad:
                out.append(("skip", [str(i["id"]) for i in items], bad))
                return
            board = ClerkPlanbeam()
        for item in items:
            with job["lock"]:
                if str(item["id"]) in job["released"]:       # the manager has it
                    continue
                job["current"] = str(item["id"])
            res = []
            kw = {"chat": chat} if chat else {}
            try:
                clerk_run(False, model, board, queue_file, None, out=lambda s: None, only={item["id"]}, card=lambda *a: "", results_out=res, **kw)
            except Exception as e:                           # one item's failure never stops the next
                listen_log(f"clerk first: {item['id']}: {e}")
            out += [("result", r, listen_clip(str(item.get("text", "")))) for r in res]
            with job["lock"]:                                # visible to the next poll at once, not only when the whole batch is over
                job["out"] += out
                out = []
                job["current"] = None
    except Exception as e:
        listen_log(f"clerk first: error: {e}")
    finally:
        with job["lock"]:
            job["out"] += out
            job["inflight"], job["released"], job["current"] = set(), set(), None
            job["thread"] = None


def listen_text_hash(q):
    return hashlib.sha1(str(q.get("text", "")).encode()).hexdigest()[:10]


def listen_clerk_first(queue, state, queue_file, board=None, chat=None, card=None, close=None, job=None):
    """clerk_first (config), called on every poll whether or not the manager pane can take a paste (Claude may be out). It never waits: the clerk works in a background thread
    (listen_clerk_batch, one item at a time, clerk_case_s each, default 20 min) and its results are picked up here on a later poll. The item it is on is held back from the
    message, and so are the ones it has not started yet while Claude is out; while Claude is in, those go to the manager at once (and the clerk skips them); items it files are `clerk-done` in the queue; the ones it leaves stay `new`, get q["clerk_left"] (the reason) and are looked at again after an hour or when the
    text changes. Ollama down: one log line, the items go on. -> the items for the manager."""
    job = job or CLERK_JOB
    tried = state.setdefault("clerk_tried", {})
    now = time.time()
    with job["lock"]:                                    # pick up the finished work and see what is still in the thread, in one step
        outs, job["out"] = job["out"], []
        inflight, running, current = set(job["inflight"]), job["thread"] is not None, job["current"]
    results, done, model = [], set(), cfg_get("clerk_model")
    for o in outs:
        if o[0] == "skip":
            if state.get("clerk_skip_logged") != o[2]:           # one line per cause, not one per poll
                state["clerk_skip_logged"] = o[2]
                listen_log(f"clerk first: skipped ({o[2]})")
            for i in o[1]:
                tried[i] = {"at": now, "skip": True}
        else:
            r = o[1]
            state.pop("clerk_skip_logged", None)
            results.append(r)
            if r["outcome"] == "done":
                done.add(str(r["id"]))
            else:
                tried[str(r["id"])] = {"at": now, "reason": r["summary"] or "left", "h": o[2]}
    if results:
        listen_log(f"clerk first: {len(done)} filed, {len(results) - len(done)} left")
        if any(r["actions"] for r in results):
            listen_clerk_card(state, results, model, card, close)
    qids = {str(x["id"]) for x in queue}
    def due(q):
        t = tried.get(str(q["id"]))
        if not t:
            return True
        if str(q["id"]) in state["queue"]:
            return False
        return now - t["at"] > (CLERK_RETRY_SKIP_S if t.get("skip") else CLERK_RETRY_LEFT_S) or ("h" in t and t["h"] != listen_clip(str(q.get("text", ""))))
    elig = {str(q["id"]): q for q in clerk_items(queue_file) if str(q["id"]) in qids and str(q["id"]) not in done}    # not card replies or close notes
    if not running:
        todo = [q for q in elig.values() if due(q)]
        if todo:
            with job["lock"]:
                job["inflight"] = inflight = {str(q["id"]) for q in todo}
                job["current"] = current = str(todo[0]["id"])      # the first item is the clerk's from this poll on
                job["thread"] = t = threading.Thread(target=listen_clerk_batch, args=(job, todo, model, queue_file, board, chat), daemon=True)
            t.start()
    out, out_cache = [], []
    def clerk_out():                                     # asked once per poll, and only when an item waits for the clerk
        if not out_cache:
            try:
                out_cache.append(clerk_claude_out()[0])
            except Exception:
                out_cache.append(False)
        return out_cache[0]
    release = set()                                      # not started, and handed to the manager now
    for q in queue:
        i = str(q["id"])
        if i in done or i == current:
            continue
        if i in inflight or (i in elig and due(elig[i])):    # not started: waits for the clerk only while Claude is out; else the manager gets it as before
            if clerk_out():
                continue
            if i in inflight:
                release.add(i)
        t = tried.get(i)
        if t and t.get("reason"):
            q = {**q, "clerk_left": t["reason"]}
        out.append(q)
    if release:
        with job["lock"]:
            job["released"] |= release
    return out


def listen_once(dry_run=False, memos_file=None, comments_fn=planbeam_comments, say=print, queue_file=None, clerk=None):
    """One check. -> True if something was delivered (or printed). New items count as delivered only after the paste."""
    memos_file = memos_file or Path.home() / "manager" / "memos.md"
    queue_file = queue_file or Path.home() / "manager" / "queue.jsonl"
    state = listen_load()
    if dry_run:
        state["seeded"] = True       # show every undelivered item, existing comments included; nothing is saved
    memos, comments, errs, queue = listen_collect(memos_file, comments_fn, state, queue_file)
    for e in errs:
        listen_log(e)
        say(f"listen: {e}")
    if not dry_run and cfg_get("clerk_first"):    # config clerk_first: the clerk tries first (docs/clerk.md); a function of ours for the tests
        try:
            queue = (clerk or listen_clerk_first)(queue, state, queue_file)
        except Exception as e:
            listen_log(f"clerk first: error: {e}")
    if not dry_run:
        listen_save(state)           # keeps the first-run seeding
    if not memos and not comments and not queue:
        return False
    msg = listen_message(memos, comments, queue)
    if dry_run:
        say(msg)
        return True
    pane = listen_pane()
    if not pane or not pane_ready(pane):
        if not state.get("waiting_logged"):          # one line per wait, so a stuck queue does not look like an empty one
            state["waiting_logged"] = True
            listen_save(state)
            listen_log(f"{len(queue)} queue items, {len(memos)} memos, {len(comments)} comments waiting: the manager pane is " + ("busy or has typing in it" if pane else "not there"))
        return False                 # no manager pane, or busy / typing: next poll
    state.pop("waiting_logged", None)
    paste_to(pane, msg)
    state["memos"] += [h for h, _ in memos]
    state["comments"] += [c["id"] for c in comments]
    state["queue"] += [str(q["id"]) for q in queue]
    state["delivered_at"] = time.time()          # manager-state.json: busy because of Andy, not a shift
    listen_save(state)
    listen_log(f"delivered {len(queue)} queue items, {len(memos)} memos, {len(comments)} comments to {pane}")
    return True


LISTEN_WRAP_MSG = ("[context] This conversation is over 100k tokens. Wrap up now: do the wrap-up steps (notes, now.md, handoff.md, commit), "
                   "then say 'wrap-up committed' and stop.")


def listen_wrap(say=print):
    """Once per manager conversation (session id kept in listen.json) that re-reads >= `context_wrap` tokens per request: paste the wrap-up message when the manager is idle.
    -> True if pasted."""
    limit = cfg_get("context_wrap")
    mine = [r for r in conversation_sizes(within=3 * 3600) if r[0] == MENU]
    if not limit or not mine or mine[0][2] < limit:
        return False
    sid = mine[0][1]
    state = listen_load()
    if sid in state.get("wrapped", []):
        return False
    pane = listen_pane()
    if not pane or not pane_ready(pane):
        return False                 # busy or typing: next poll
    paste_to(pane, LISTEN_WRAP_MSG)
    state["wrapped"] = (state.get("wrapped", []) + [sid])[-20:]
    state["delivered_at"] = time.time()
    listen_save(state)
    listen_log(f"context wrap-up pasted to {pane} ({fmt_tok(mine[0][2])} per request, session {sid})")
    return True


WORKER_COMPACT_MSG = ("/compact Keep: the task prompt and its done-criteria, what is finished and what remains, files changed and why, test commands and their last results, "
                      "open problems, decisions made. Drop: tool output, file dumps, logs, dead ends.")
COMPACT_GAP = 600       # seconds between two compactions of one worker
COMPACT_MAX = 6         # per conversation; then the worker should be closed/restarted


def worker_conversations():
    """[(worker spec, session id, tokens per request)] of every running worker (`claude-NAME`, `claude-NAME-LABEL`) whose conversation is known: the session id
    its first prompt recorded in its state folder, looked up in conversation_sizes(). The manager is not a worker."""
    sizes = {r[1]: r[2] for r in conversation_sizes(within=6 * 3600)}
    out = []
    for r in scan():
        for spec in running_workers(r["name"]):
            try:
                sid = (worker_state_dir(spec) / "session_id").read_text().strip()
            except OSError:
                continue
            if sid in sizes:
                out.append((spec, sid, sizes[sid]))
    return out


def worker_pane_busy(pane):
    """True when the worker's footer lists background shells/monitors (BACKGROUND_RE)."""
    screen = tmux("capture-pane", "-p", "-t", pane, check=False).stdout.rstrip().splitlines()
    return any(BACKGROUND_RE.search(l) for l in screen[-3:])


def listen_compact(now=None):
    """Every worker conversation re-reading >= `worker_compact` tokens per request (0 = off) gets `/compact ...` pasted when its pane is idle with an empty input and
    no background shells. Again only after the size was seen below the limit once more, at least COMPACT_GAP s apart, at most COMPACT_MAX times per conversation
    (state "compact" in listen.json). -> the specs pasted to."""
    limit = cfg_get("worker_compact")
    if not limit:
        return []
    now = now or time.time()
    state = listen_load()
    comp = state.get("compact", {})
    done = []
    for spec, sid, size in worker_conversations():
        c = comp.get(sid) or {"n": 0, "at": 0, "wait_drop": False}
        if size < limit:
            c["wait_drop"] = False
            if sid in comp:
                comp[sid] = c
            continue
        if c["wait_drop"] or now - c["at"] < COMPACT_GAP:
            continue
        if c["n"] >= COMPACT_MAX:
            if not c.get("capped"):
                c["capped"] = True
                comp[sid] = c
                listen_log(f"worker compact: {spec} {fmt_tok(size)}, compacted {c['n']} times already: close and restart this worker instead")
            continue
        pane = f"={worker_sess(spec)}:"
        if not pane_ready(pane) or worker_pane_busy(pane):
            continue                     # busy or typing: next poll
        paste_to(pane, WORKER_COMPACT_MSG)
        c.update(n=c["n"] + 1, at=now, wait_drop=True)
        comp[sid] = c
        day = time.strftime("%F", time.localtime(now))
        state["compact_day"] = {"date": day, "n": (state.get("compact_day") or {}).get("n", 0) if (state.get("compact_day") or {}).get("date") == day else 0}
        state["compact_day"]["n"] += 1
        listen_log(f"worker compact: {spec} {fmt_tok(size)}, pasted")
        done.append(spec)
    state["compact"] = dict(list(comp.items())[-60:])
    listen_save(state)
    return done


def cmd_listen(a):
    """hyperbeam listen [--once] [--dry-run] [--install]: poll memos.md and planbeam every 30 s and paste what is new into the second manager."""
    if a.install:
        return listen_install()
    if a.dry_run:
        listen_once(True)
        return 0
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    lock = open(DATA_DIR / "listen.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("hyperbeam listen: already running (the service; --dry-run shows what is waiting)")
        return 1
    if a.once:                                       # the same lock as the service: two deliveries of one item cannot happen
        listen_once()
        return 0
    listen_log("started")
    usage_at = 0
    while True:
        try:
            listen_once()
        except Exception as e:
            listen_log(f"error: {e}")
        try:
            listen_wrap()
        except Exception as e:
            listen_log(f"context wrap: {e}")
        try:
            listen_compact()
        except Exception as e:
            listen_log(f"worker compact: {e}")
        manager_state_write()                    # for dashbeam (shift part)
        if time.time() - usage_at >= SHIFT_USAGE_EVERY:
            usage_at = time.time()
            try:
                if shift_usage_check():
                    listen_log("shift: usage over the limit, stopping the shift")
            except Exception as e:
                listen_log(f"shift usage check: {e}")
        try:
            for proj, svc in idle_tick():            # every poll: a request leaves a TIME-WAIT socket for a minute, so a 30 s look sees it
                listen_log(f"idle: stopped {proj}/{svc}")
        except Exception as e:
            listen_log(f"idle stop: {e}")
        try:
            shift_stop_retry()
        except Exception as e:
            listen_log(f"shift stop retry: {e}")
        time.sleep(LISTEN_POLL)


def listen_install():
    """The user service that keeps `hyperbeam listen` running (restarts it on failure; a restart also loads new code). Skipped quietly where systemd --user is missing
    or under the tests (HB_TMUX_SOCKET). -> 0."""
    if os.environ.get("HB_TMUX_SOCKET") or not shutil.which("systemctl"):
        return 0
    unit = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "systemd" / "user" / LISTEN_UNIT
    text = ("[Unit]\nDescription=hyperbeam listen: phone memos and ticket comments to the second manager\n\n[Service]\n"
            f"ExecStart={HERE / 'hyperbeam'} listen\nRestart=always\nRestartSec=10\n\n[Install]\nWantedBy=default.target\n")
    unit.parent.mkdir(parents=True, exist_ok=True)
    if not unit.exists() or unit.read_text() != text:
        unit.write_text(text)
        subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True)
    r = subprocess.run(["systemctl", "--user", "enable", "--now", LISTEN_UNIT], capture_output=True, text=True)
    subprocess.run(["systemctl", "--user", "restart", LISTEN_UNIT], capture_output=True)
    print("listen: " + ("service running" if r.returncode == 0 else f"service not started ({r.stderr.strip()})"))
    return 0
