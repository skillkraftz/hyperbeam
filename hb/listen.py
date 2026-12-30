# hyperbeam, part 'listen': `hyperbeam listen`, the phone's queue (~/manager/queue.jsonl; memos.md until it exists) and comments on planbeam (Vikunja) tickets are pasted into the manager's
# main pane (`listen_target`; "second" = a second Claude pane), when its Claude is idle with an empty input box (decision 2026-12-04-listener); the final message of the
# turn such a paste started is posted back to where Andy wrote (`_listen-reply`, run by the Stop hook; decision 2026-12-22-listener-answers-reach-the-phone).
# `manager_chat = "mycue"` (decision 2026-12-30-listener-mycue): mycue's inbox (HTTP API) replaces queue.jsonl and planbeam comments, answers go through mycue's /api/say.
# Runs in the namespace of the `hyperbeam` script: no imports of its own.
LISTEN_POLL = 30         # planbeam comments, usage, idle stop and the rest
LISTEN_TICK = 1          # seconds between looks at queue.jsonl's size and mtime
LISTEN_RETRY = 2         # seconds between looks at a busy manager pane while a queue item waits
LISTEN_ITEM_MAX = 20000  # characters of one item: a safety limit, far above any real message
LISTEN_WEB = "https://xps-1.tail9babd7.ts.net:10000"
LISTEN_UNIT = "hyperbeam-listen.service"
LISTEN_MANAGER_USER = "claude"     # the planbeam account the manager's token posts as: its comments (comment author field) are never items
LISTEN_SKIP =("manager:", "andy (dashbeam):", "andy (voice):")     # the manager's own comments, and the ones dashbeam already put in the queue
MYCUE_URL = "http://127.0.0.1:3105"     # mycue's API (projects/mycue.toml port); HB_MYCUE_URL overrides it (tests)
MYCUE_TICK = 3                          # seconds between looks at mycue's inbox between two polls


def listen_chat():
    """`manager_chat` in config.toml: "dashbeam" (the default) or "mycue"."""
    return cfg_get("manager_chat")


def mycue_api(path, body=None):
    """GET (body None) or POST JSON to mycue's API -> the decoded answer."""
    url = (os.environ.get("HB_MYCUE_URL") or MYCUE_URL).rstrip("/") + path
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"} if data else {})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.loads(r.read())


def listen_ts(at):
    """An item's `at` (ISO local time, or seconds) -> seconds; 0 if unreadable."""
    try:
        return float(at)
    except (TypeError, ValueError):
        pass
    try:
        return datetime.datetime.fromisoformat(str(at).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0


def listen_state_file():
    return DATA_DIR / "listen.json"


def listen_load():
    try:
        d = json.loads(listen_state_file().read_text())
    except Exception:
        d = {}
    return {"memos": list(d.get("memos", [])), "comments": list(d.get("comments", [])), "queue": list(d.get("queue", [])), "seeded": bool(d.get("seeded")), "delivered_at": d.get("delivered_at") or 0, **({"waiting_logged": True} if d.get("waiting_logged") else {}),
            **{k: d[k] for k in ("wrapped", "compact", "compact_day", "mycue", "chat") if d.get(k)}}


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
    return f"[{q['id']}] {head}: " + listen_clip(str(q.get("text", "")), f"~/manager/queue.jsonl under id {q['id']}").replace("\n", "\n  ")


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


def listen_switched(state, chat, items):
    """On the first look after `manager_chat` changed (state["chat"], missing = dashbeam): the items of the source now read that are not newer than the last delivery
    were (most likely) delivered through the other source (mycue's bridge copies Andy's messages into dashbeam's queue): -> their ids, to mark seen, not send."""
    if state.get("chat", "dashbeam") == chat:
        return []
    return [str(i["id"]) for i in items if listen_ts(i.get("at")) <= state.get("delivered_at", 0)]


def mycue_collect(state):
    """mycue's inbox items not handled yet and not delivered -> (items, errors). After a switch from dashbeam, older items are marked seen (listen_switched)."""
    try:
        items = [i for i in mycue_api("/api/inbox?new=1") if i.get("status", "new") == "new"]
    except Exception as e:
        return [], [f"mycue: {e}"]
    seen = listen_switched(state, "mycue", items)
    state["mycue"] = list(state.get("mycue", [])) + [i for i in seen if i not in state.get("mycue", [])]
    state["chat"] = "mycue"
    return [i for i in items if str(i["id"]) not in state["mycue"]], []


def mycue_line(q):
    """One mycue inbox item as a message line: `[q-1] comment on mycue task 12: text`, `[q-2] reply to t-1: text`, `[q-3] voice memo: text`, photos listed."""
    src, ref = str(q.get("source", "")), str(q.get("ref") or "")
    kind, _, num = ref.partition(":")
    if kind == "task":
        head = f"comment on mycue task {num}"
    elif kind == "talk":
        head = f"reply to {num}"
    elif src == "voice":
        head = "voice memo"
    else:
        head = src or "memo"
    text = listen_clip(str(q.get("text", "")), f"`mycue queue list --new` under id {q['id']}")
    if q.get("files"):
        text += "\nfiles: " + ", ".join(map(str, q["files"]))
    return f"[{q['id']}] {head}: " + text.replace("\n", "\n  ")


def listen_collect(memos_file, comments_fn, state, queue_file=None):
    """-> (new memos [(hash, text)], new comments [dict], errors [str], new queue items [dict]). The queue file (queue_file, if it exists) replaces memos.md.
    comments_fn None: planbeam is not asked. The first time the planbeam side runs, the comments that exist are marked delivered, not sent."""
    errs, memos, comments, queue = [], [], [], []
    try:
        if queue_file and Path(queue_file).exists():
            queue = parse_queue(Path(queue_file).read_text())
            if state.get("chat"):                    # back from mycue: what it delivered is not sent again
                state["queue"] += [i for i in listen_switched(state, "dashbeam", queue) if i not in state["queue"]]
                state.pop("chat")
            queue = [q for q in queue if str(q["id"]) not in state["queue"]]
        else:
            memos = [m for m in parse_memos(Path(memos_file).read_text()) if m[0] not in state["memos"]]
    except FileNotFoundError:
        pass
    except OSError as e:
        errs.append(f"memos: {e}")
    if comments_fn is None:
        return memos, comments, errs, queue
    try:
        allc = comments_fn()
        if not state["seeded"]:
            state["comments"] = sorted({c["id"] for c in allc} | set(state["comments"]))
            state["seeded"] = True
        comments = [c for c in allc if c["id"] not in state["comments"]]
    except Exception as e:
        errs.append(f"planbeam: {e}")
    return memos, comments, errs, queue


def listen_clip(s, where):
    """The whole text; over LISTEN_ITEM_MAX it is cut and ends with a line saying how much is missing and where the full text is."""
    if len(s) <= LISTEN_ITEM_MAX:
        return s
    return s[:LISTEN_ITEM_MAX] + f"\n[cut here: {len(s) - LISTEN_ITEM_MAX} more characters are missing; the full text is in {where}]"


def listen_message(memos, comments, queue=(), chat="dashbeam"):
    if chat == "mycue":
        out = [f"[listener] {len(queue)} inbox item{'s' * (len(queue) != 1)} (mycue)", "", *map(mycue_line, queue)]
        return "\n".join(out) + ("\n\nHandle these per the manager role (Listener section): mark each item handled with `mycue queue done ID --note TEXT`; "
                                 "answer one with `mycue say --to ID`.")
    n = [f"{len(queue)} queue item{'s' * (len(queue) != 1)}" if queue else "", f"{len(memos)} memo{'s' * (len(memos) != 1)}" if memos else "", f"{len(comments)} ticket comment{'s' * (len(comments) != 1)}" if comments else ""]
    out = ["[listener] " + ", ".join(x for x in n if x), ""]
    for q in queue:
        out.append(queue_line(q))
    for _, t in memos:
        out.append("memo: " + listen_clip(t, "~/manager/memos.md").replace("\n", "\n  "))
    for c in comments:
        out.append(f"ticket comment in {c.get('project', 'Life')} on task {c['task']} \"{c['title']}\" ({LISTEN_WEB}/tasks/{c['task']}): " + listen_clip(c["text"], f"the comments of task {c['task']}").replace("\n", "\n  "))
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
    return not status_line_working(screen) and parse_input_box(screen) == ""


def paste_to(pane, text):
    text = text.strip()
    sock = os.environ.get("HB_TMUX_SOCKET")
    # load-buffer from stdin: `set-buffer TEXT` fails ("command too long") from about 16 KB, tmux's message size
    subprocess.run(["tmux", *(["-L", sock] if sock else []), "load-buffer", "-b", "hb-listen", "-"], input=text, text=True, capture_output=True, check=True)
    tmux("paste-buffer", "-p", "-d", "-b", "hb-listen", "-t", pane)
    time.sleep(0.5 + min(len(text) / 20000, 3))              # let Claude's input take the paste before Enter
    tmux("send-keys", "-t", pane, "Enter")


def listen_once(dry_run=False, memos_file=None, comments_fn=planbeam_comments, say=print, queue_file=None, chat=None):
    """One check. -> True if something was delivered (or printed). New items count as delivered only after the paste.
    chat (default: the manager_chat setting) "mycue": the items come from mycue's inbox; memos.md, queue.jsonl and planbeam are not read."""
    chat = chat or listen_chat()
    memos_file = memos_file or Path.home() / "manager" / "memos.md"
    queue_file = queue_file or Path.home() / "manager" / "queue.jsonl"
    state = listen_load()
    if dry_run:
        state["seeded"] = True       # show every undelivered item, existing comments included; nothing is saved
    if chat == "mycue":
        (queue, errs), memos, comments = mycue_collect(state), [], []
    else:
        memos, comments, errs, queue = listen_collect(memos_file, comments_fn, state, queue_file)
    for e in errs:
        listen_log(e)
        say(f"listen: {e}")
    if not dry_run:
        listen_save(state)           # keeps the first-run seeding
    if not memos and not comments and not queue:
        return False
    msg = listen_message(memos, comments, queue, chat)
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
    turn = listen_turn_save(memos, comments, queue, chat)          # before the paste: a fast turn's Stop hook looks for it
    try:
        paste_to(pane, msg)
    except Exception:
        turn.unlink(missing_ok=True)
        raise
    state["memos"] += [h for h, _ in memos]
    state["comments"] += [c["id"] for c in comments]
    state["mycue" if chat == "mycue" else "queue"] = state.get("mycue" if chat == "mycue" else "queue", []) + [str(q["id"]) for q in queue]
    state["delivered_at"] = time.time()          # manager-state.json: busy because of Andy, not a shift
    listen_save(state)
    listen_log(f"delivered {len(queue)} queue items, {len(memos)} memos, {len(comments)} comments to {pane}")
    return True


# ---------- the answer goes back to where Andy wrote: one small file per paste, taken by the Stop hook of the turn that paste started ----------
def listen_turns_dir():
    return DATA_DIR / "listen-turns"


def listen_turn_save(memos, comments, queue, chat="dashbeam"):
    """Record a paste: {at, marks (texts the paste contains, to recognise the turn's prompt), talk: [queue ids, None for a memos.md line], tasks: [N]}. -> the file.
    chat "mycue": every item is a talk id (an answer to a ticket comment shows on the ticket too) and the record says "chat": "mycue". Files older than two days go."""
    talk, tasks = [None] * len(memos), [int(c["task"]) for c in comments]
    for q in queue:
        m = re.fullmatch(r"task:(\d+)", str(q.get("ref") or "")) if chat != "mycue" else None
        if m:
            tasks.append(int(m.group(1)))
        else:
            talk.append(str(q["id"]))
    d = listen_turns_dir()
    d.mkdir(parents=True, exist_ok=True)
    now = time.time()
    for f in d.iterdir():
        if now - f.stat().st_mtime > 2 * 86400:
            f.unlink(missing_ok=True)
    f = d / f"{time.time_ns()}.json"
    f.write_text(json.dumps({"at": now, "marks": [f"[{q['id']}]" for q in queue] + [f"/tasks/{c['task']})" for c in comments], "talk": talk, "tasks": sorted(set(tasks)), **({"chat": chat} if chat == "mycue" else {})}))
    return f


def turn_prompt(transcript):
    """(text, time) of the prompt that started the conversation's last turn, or None when that was not a prompt typed or pasted in an interactive Claude: a notice (a finished
    background task) starts a turn of its own, and a `claude -p` is never the manager."""
    last = None
    for line in Path(transcript).read_text(errors="replace").splitlines():
        if '"user"' not in line:
            continue
        try:
            o = json.loads(line)
        except ValueError:
            continue
        if o.get("type") == "user" and not (o.get("isSidechain") or o.get("isMeta") or o.get("isCompactSummary")) and (_user_text(o) or "").strip():
            last = o
    if not last or not is_human_prompt(last) or str(last.get("entrypoint") or "").startswith("sdk"):
        return None
    try:
        at = datetime.datetime.fromisoformat(last["timestamp"].replace("Z", "+00:00")).timestamp()
    except (KeyError, AttributeError, ValueError):
        at = time.time()
    return _user_text(last), at


def listen_turn_take(text, at):
    """The recorded paste that is this prompt (its newest record not after `at`), taken so that a second Stop finds nothing. Claude Code wraps a paste in <pasted_content> tags,
    so the header may stand a little into the text. None: the turn was not started by a [listener] paste."""
    if "[listener]" not in text[:200]:
        return None
    found = None
    try:
        files = sorted(listen_turns_dir().glob("*.json"), reverse=True)
    except OSError:
        return None
    for f in files:
        try:
            rec = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if rec["at"] <= at + 2 and all(m in text for m in rec["marks"]):
            try:
                f.rename(f.with_suffix(".taken"))            # one Stop wins
            except FileNotFoundError:
                continue
            found = found or rec                             # older ones with the same marks never became a turn: taken too
    return found


def answered_in_talk(since):
    """The ids answered with `dashbeam say --to ID` since then (reply_to in ~/manager/talk.jsonl)."""
    out = set()
    try:
        lines = (MANAGER_DIR / "talk.jsonl").read_text().splitlines()
    except OSError:
        return out
    for l in lines:
        try:
            r = json.loads(l)
            if r.get("reply_to") and datetime.datetime.fromisoformat(r["at"]).timestamp() >= int(since):
                out.add(str(r["reply_to"]))
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return out


def mycue_answered(since):
    """The ids the manager answered in mycue since then (reply_to of its messages in the Talk thread)."""
    try:
        msgs = mycue_api("/api/talk").get("messages", [])
    except Exception as e:
        listen_log(f"reply: mycue's Talk not read ({e}); posting anyway")
        return set()
    return {str(m["reply_to"]) for m in msgs if m.get("who") == "manager" and m.get("reply_to") and float(m.get("ts") or 0) >= int(since)}


def answered_on_task(task, since, get=vikunja_get):
    """Did the manager's account comment on the ticket since then? (dashbeam posts Andy's own comments too, with an `Andy (...)` prefix: those are not answers.)"""
    cfg = tomllib.loads(Path(os.environ.get("PLANBEAM_CONFIG") or Path.home() / ".config/planbeam/config.toml").read_text())
    for c in get(cfg, f"/tasks/{task}/comments") or []:
        if str((c.get("author") or {}).get("username", "")).lower() != LISTEN_MANAGER_USER or strip_html(c.get("comment", "")).lower().startswith("andy ("):
            continue
        try:
            if datetime.datetime.fromisoformat(c["created"].replace("Z", "+00:00")).timestamp() >= int(since):
                return True
        except (KeyError, ValueError, AttributeError):
            continue
    return False


def listen_post(cmd, text):
    """Run cmd with text on stdin. `mycue say [--to ID] -` goes to mycue's /api/say instead (the same thing; `mycue` need not be on PATH)."""
    if cmd[:2] == ["mycue", "say"]:
        mycue_api("/api/say", {"text": text, **({"to": cmd[cmd.index("--to") + 1]} if "--to" in cmd else {})})
        return
    r = subprocess.run(cmd, input=text, capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise RuntimeError(f"exit {r.returncode}: {(r.stderr or r.stdout).strip()[:200]}")


def listen_reply(hook, post=listen_post, get=vikunja_get):
    """The manager's turn ended (`hook`: the Stop hook's input). If a [listener] paste started it, post its final message: one Talk message to the newest item without a ticket,
    one `manager: ` comment per ticket; not where the manager already answered during the turn. -> the places posted to."""
    tp = hook.get("transcript_path")
    prompt = turn_prompt(tp) if tp else None
    rec = listen_turn_take(*prompt) if prompt else None
    if not rec:
        return []
    msg = str(hook.get("last_assistant_message") or "").strip()
    if not msg and "last_assistant_message" not in hook:     # an older Claude Code: from the conversation file
        msg = last_assistant_message(tp).strip()
    if not msg:
        return []
    mycue = rec.get("chat") == "mycue"
    done, answered = [], (mycue_answered if mycue else answered_in_talk)(rec["at"])
    jobs = [(f"talk {i or '(memo)'}", ["mycue" if mycue else "dashbeam", "say", *(["--to", i] if i else []), "-"], msg) for i in [i for i in rec["talk"] if i not in answered][-1:]]
    for n in rec["tasks"]:
        try:
            if answered_on_task(n, rec["at"], get):
                continue
        except Exception as e:
            listen_log(f"reply: comments of task {n} not read ({e}); posting anyway")
        jobs.append((f"task {n}", ["planbeam", "comment", str(n), "-"], "manager: " + msg))
    for where, cmd, text in jobs:
        try:
            post(cmd, text)
            done.append(where)
        except Exception as e:
            listen_log(f"reply: not posted to {where}: {e}")
    if done:
        listen_log("reply: the manager's answer posted to " + ", ".join(done))
    return done


def cmd_listen_reply(_):
    """Run detached by the Stop hook of the manager's session (hook_command): never a worker, never an error the hook would show."""
    if os.environ.get("HB_WORKER") or os.environ.get("HB_PROJECT") != MENU:
        return 0
    try:
        listen_reply(json.loads(sys.stdin.read() or "{}"))
    except Exception as e:
        listen_log(f"reply: {e}")
    return 0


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


def listen_queue_file():
    return Path.home() / "manager" / "queue.jsonl"


def listen_fast(st, now=None, queue_file=None):
    """Between two polls: has queue.jsonl changed (one stat)? A new item is pasted at once if the manager is ready, else tried again every LISTEN_RETRY s with only a look at the pane.
    With manager_chat "mycue": mycue's new inbox ids, looked at every MYCUE_TICK s. `st` is the loop's memory {sig, waiting, retry, look}. -> True if something was delivered."""
    now = time.monotonic() if now is None else now
    f = queue_file or listen_queue_file()
    if listen_chat() == "mycue":
        waiting = lambda: bool(mycue_collect(listen_load())[0])
        if now < st.get("look", 0) and "sig" in st:
            sig = st["sig"]
        else:
            st["look"] = now + MYCUE_TICK
            items, errs = mycue_collect(listen_load())
            if errs:
                return False
            sig = tuple(str(i["id"]) for i in items)
    else:
        waiting = lambda: bool(listen_collect(os.devnull, None, listen_load(), f)[3])
        try:
            s = f.stat()
            sig = (s.st_mtime_ns, s.st_size)
        except OSError:
            return False
    if sig != st.get("sig"):
        st.update(sig=sig, waiting=waiting(), retry=0)
    if not st["waiting"] or now < st["retry"]:
        return False
    st["retry"] = now + LISTEN_RETRY
    pane = listen_pane()
    if not pane or not pane_ready(pane):
        return False
    done = listen_once(comments_fn=None, queue_file=f)
    st["waiting"] = waiting()
    return done


def cmd_listen(a):
    """hyperbeam listen [--once] [--dry-run] [--install]: paste what is new in the queue (looked at every second) and on planbeam (every 30 s) into the manager's pane;
    with manager_chat "mycue", what is new in mycue's inbox (looked at every MYCUE_TICK s)."""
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
    usage_at, fast = 0, {}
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
        end = time.monotonic() + LISTEN_POLL
        while time.monotonic() < end:
            time.sleep(LISTEN_TICK)
            try:
                listen_fast(fast)
            except Exception as e:
                listen_log(f"queue: {e}")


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
