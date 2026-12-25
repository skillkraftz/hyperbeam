# hyperbeam, part 'lab': the lab (agent testing), lab digest. Runs in the namespace of the `hyperbeam` script (see its loader): no imports of its own.
# ---------- the lab: agent testing runs as the user `hblab`, whose home is a disk image (see lab/setup.sh) ----------
LAB_USER, LAB_HOME, LAB_DISPLAY = "hblab", Path("/srv/hblab"), ":99"
LAB_USERS_OWN = "The lab's setup (lab/setup.sh, remove.sh, podman-setup.sh, the sudoers rule, the disk image) is the user's: report this, and don't run or suggest running them."
LAB_SETUP = f"The lab user {LAB_USER} does not exist on this machine. {LAB_USERS_OWN}"
LAB_NESTED = ("This command starts the lab, and you are already in it (HB_LAB=1: a `hyperbeam lab run` is running you), where hblab has no sudo. Nothing is wrong with "
              "the lab and nothing on the machine needs changing. `hyperbeam tool`, `shot`, `NAME test` and `lab run` start the lab themselves, so do not put them inside "
              "`hyperbeam lab run`: run the program directly instead (a tool: `$HB_TOOLS/NAME/NAME`; tests: the project's own test command).")


TOOLS_SRC = Path(os.environ.get("HB_TOOLS_SRC") or HERE / "tools")       # the tools folder (HB_TOOLS_SRC: tests)
LAB_RUN_USAGE = ("usage: hyperbeam lab run [--dir DIR] [--name NAME] [--why TEXT] [--fresh] [--keep] [--timeout SECONDS] [--] COMMAND...\n"
                 "options go before the command; one argument = a shell command line, several = argv.\n\n"
                 "example:  hyperbeam lab run --why \"unit tests\" --timeout 300 -- uv run pytest -q")
LAB_TOOLS = "/srv/hblab/cache/tools"       # pnpm lives here: npm-installed into the lab disk (corepack 0.24 can't run pnpm 12)
LAB_SYNC_EXCLUDE = [".git", "node_modules", ".venv", "venv", "__pycache__", ".next", "target", ".pytest_cache", ".hyperbeam",
                    "steno-*.txt", ".env", ".env.*", "*.pem", "*.key", "id_rsa*", "id_ed25519*"]
LAB_MAX_AGE = 6 * 3600                 # a run older than this (and not started with --keep) is stopped by the next `lab run` / `lab status`
LAB_PORTS = (39000, 39999)          # the lab shares the machine's network: its servers use these (or port 0), never the projects' 3100+
LAB_LOG = lambda: DATA_DIR / "lab-runs.jsonl"


def lab_project_name(src):
    """The project a directory belongs to: for a worktree the name of the main checkout (not the branch folder), else the folder's name."""
    r = subprocess.run(["git", "-C", str(src), "rev-parse", "--path-format=absolute", "--git-common-dir"], capture_output=True, text=True)
    common = Path(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else None
    return common.parent.name if common and common.name == ".git" else src.name


def lab_copy_name(src):
    """The name of a directory's lab copy: the project's name for its main checkout, `project--folder` for a worktree (two worktrees must not share one copy:
    an rsync --delete from one would rewrite the tree under a run from the other)."""
    name = lab_project_name(src)
    return name if src.name == name else f"{name}--{src.name}"


class LabDepError(Exception):
    pass


def lab_abs_dep(rel):
    """For an absolute path dependency: its folder name under ROOT, or None for a relative path. Outside ROOT: LabDepError."""
    if not rel or not Path(rel).is_absolute():
        return None
    try:
        parts = Path(os.path.normpath(rel)).relative_to(ROOT).parts
    except ValueError:
        parts = ()
    if not parts:
        raise LabDepError(f"path dependency {rel} is outside {ROOT}: the lab stages only folders under {ROOT}. Move the dependency there or use a published package.")
    return parts[0]


def lab_rewrite_abs(text):
    """pyproject text with `path = "<ROOT>/name/..."` turned into `path = "../name/..."`: in the lab the staged dependencies sit beside the project's copy
    (the user's home is not visible there). Only the lab's copy is rewritten."""
    root = re.escape(str(ROOT).rstrip("/"))
    return re.sub(rf'(path\s*=\s*["\']){root}/', r"\1../", text)


def lab_patch_abs(src, dest):
    """After the sync: rewrite absolute path dependencies in the lab copy's pyproject.toml (the next sync restores the original, and this runs again)."""
    try:
        text = (Path(src) / "pyproject.toml").read_text()
    except OSError:
        return
    new = lab_rewrite_abs(text)
    if new != text:
        subprocess.run(lab_sudo("tee", f"{dest}/pyproject.toml"), input=new, text=True, stdout=subprocess.DEVNULL)


def lab_path_deps(src, seen=None):
    """Sibling folders a project needs, from the `path = ...` entries of [tool.uv.sources], transitively: [(name, real folder)]. `../name` and absolute paths
    under the projects folder (ROOT) are staged next to the project's lab copy (lab_patch_abs rewrites the absolute ones there). The folder is looked for
    beside the project; for a worktree, beside the main checkout. A missing one is skipped. An absolute path outside ROOT raises LabDepError."""
    src, seen = Path(src), seen if seen is not None else {}
    try:
        srcs = tomllib.loads((src / "pyproject.toml").read_text()).get("tool", {}).get("uv", {}).get("sources", {})
    except (OSError, ValueError):
        return []
    r = subprocess.run(["git", "-C", str(src), "rev-parse", "--path-format=absolute", "--git-common-dir"], capture_output=True, text=True)
    main = Path(r.stdout.strip()).parent if r.returncode == 0 and r.stdout.strip() else src
    for spec in srcs.values():
        rel = spec.get("path") if isinstance(spec, dict) else None
        ab = lab_abs_dep(rel)
        parts = ("..", ab) if ab else Path(rel).parts if rel and not Path(rel).is_absolute() else ()
        if len(parts) < 2 or parts[0] != ".." or parts[1] in ("..", ".") or parts[1] in seen:
            continue
        real = next((b / parts[1] for b in ((ROOT, src.parent, main.parent) if ab else (src.parent, main.parent)) if (b / parts[1]).is_dir()), None)
        if real is None:
            continue
        seen[parts[1]] = real.resolve()
        lab_path_deps(real, seen)
    return list(seen.items())


def lab_log_run(project, cwd, cmd, why, seconds, rc, tail):
    """One JSON line per `lab run`, written by this script (hblab can't write there): the base for a later digest of repeated lab work."""
    rec = dict(time=time.strftime("%Y-%m-%dT%H:%M:%S"), project=project, cwd=str(cwd), command=cmd[0] if len(cmd) == 1 else shlex.join(cmd),
               why=why, seconds=round(seconds, 1), exit=rc, tail=tail[-20:])
    try:
        LAB_LOG().parent.mkdir(parents=True, exist_ok=True)
        with LAB_LOG().open("a") as f:
            f.write(json.dumps(rec) + "\n")
        LAB_LOG().chmod(0o600)
    except OSError as e:
        print(f"(lab: could not write the run log: {e})", file=sys.stderr)


def cmd_lab_log(a):
    try:
        runs = [json.loads(l) for l in LAB_LOG().read_text().splitlines() if l.strip()]
    except (OSError, ValueError):
        runs = []
    if a.today:
        runs = [r for r in runs if r["time"].startswith(time.strftime("%Y-%m-%d"))]
    if not runs:
        print("no lab runs logged" + (" today" if a.today else "") + f" ({home_rel(LAB_LOG())})")
        return 0
    for r in runs:
        cmd = r["command"] if len(r["command"]) < 70 else r["command"][:69] + "…"
        print(f"{r['time'][5:16].replace('T', ' ')}  {r['project']:<14} {'ok ' if r['exit'] == 0 else 'rc' + str(r['exit']):<5}{r['seconds']:>6.1f}s  {r['why'] or '(no why)'}  | {cmd}")
    fails = [r for r in runs if r["exit"] != 0]
    print(f"\n{len(runs)} runs, {sum(r['seconds'] for r in runs) / 60:.1f} min, {len(fails)} failed")
    again = {}
    for r in runs:
        again.setdefault((r["project"], r["command"]), []).append(r)
    rep = [(k, v) for k, v in again.items() if len(v) > 1]
    if rep:
        print("repeated (candidates for a small tool):")
        for (proj, c), v in sorted(rep, key=lambda kv: -sum(r["seconds"] for r in kv[1])):    # by total time, not by count
            print(f"  {len(v)}x  {sum(r['seconds'] for r in v) / 60:.1f} min  {proj}: {c[:90]}")
    return 0


# Runs as hblab (`sudo -u hblab python3 -c LAB_PY MODE ARGS`). Every `lab run` has an id; its processes (and everything they start, even daemonised
# ones) carry HB_RUN_ID=<id> in their environment, and the run is recorded in /srv/hblab/runs/<id>.json while it is alive. A run is alive while some
# process has its tag: records of dead runs are removed here. Modes: list | stop PROJECT | stopids ID... | reap MAXAGE_SECONDS | done ID | killall | clean.
# Every run also has its own TMPDIR, {HOME}/tmp/<id> (on the lab disk, not /tmp), removed with the run.
LAB_PY = r"""
import glob, json, os, shutil, signal, sys, time
HOME = "/srv/hblab"; ME = os.getpid(); UID = os.getuid()
def tagged():
    out = {}
    for p in os.listdir("/proc"):
        if not p.isdigit() or int(p) == ME:
            continue
        try:
            if os.stat(f"/proc/{p}").st_uid != UID:
                continue
            env = open(f"/proc/{p}/environ", "rb").read().split(b"\0")
        except OSError:
            continue
        for e in env:
            if e.startswith(b"HB_RUN_ID="):
                out.setdefault(e[10:].decode(), []).append(int(p))
                break
    return out
def records(alive):
    recs = []
    for f in glob.glob(HOME + "/runs/*.json"):
        try:
            r = json.load(open(f))
        except Exception:
            r = None
        if r and r.get("id") in alive:
            recs.append(r)
        else:
            try: os.unlink(f)
            except OSError: pass
    return recs
def kill(ids, everything=False):
    n = 0
    for sig, wait in ((signal.SIGTERM, 3), (signal.SIGKILL, 0)):
        pids = [p for i, ps in tagged().items() if everything or i in ids for p in ps]
        if everything:
            pids = [int(p) for p in os.listdir("/proc") if p.isdigit() and int(p) != ME and os.stat(f"/proc/{p}").st_uid == UID]
        if not pids:
            break
        for p in pids:
            try: os.kill(p, sig); n += 1
            except OSError: pass
        t = time.time() + wait
        while wait and time.time() < t and any(os.path.exists(f"/proc/{p}") for p in pids):
            time.sleep(0.2)
    return n
def cleanup(i):
    for d in (f"{HOME}/rt/{i}", f"{HOME}/tmux/{i}", f"{HOME}/tmp/{i}"):
        shutil.rmtree(d, ignore_errors=True)
    try: os.unlink(f"{HOME}/runs/{i}.json")
    except OSError: pass
mode = sys.argv[1]
if mode == "list":
    print(json.dumps(records(tagged())))
elif mode == "stop":
    recs = [r for r in records(tagged()) if r["project"] == sys.argv[2]]
    ids = {r["id"] for r in recs}
    n = kill(ids)
    for i in ids: cleanup(i)
    print(json.dumps({"stopped": sorted(ids), "killed": n}))
elif mode == "stopids":
    ids = set(sys.argv[2:]) & {r["id"] for r in records(tagged())}
    n = kill(ids)
    for i in ids: cleanup(i)
    print(json.dumps({"stopped": sorted(ids), "killed": n}))
elif mode == "reap":                      # runs older than MAXAGE (and not started with --keep) are stopped: what is left of them is a forgotten server
    old = [r for r in records(tagged()) if time.time() - r.get("start", time.time()) > float(sys.argv[2]) and not r.get("keep")]
    ids = {r["id"] for r in old}
    n = kill(ids)
    for i in ids: cleanup(i)
    print(json.dumps({"reaped": old, "killed": n}))
elif mode == "done":
    kill({sys.argv[2]}); cleanup(sys.argv[2])
elif mode == "killall":
    n = kill(set(), everything=True)
    for f in glob.glob(HOME + "/runs/*.json"): os.unlink(f)
    print(json.dumps({"killed": n}))
elif mode == "clean":
    alive = set(tagged())
    for d in glob.glob(HOME + "/rt/*") + glob.glob(HOME + "/tmux/*") + glob.glob(HOME + "/tmp/*"):
        b = os.path.basename(d)
        if len(b) == 8 and all(c in "0123456789abcdef" for c in b) and b not in alive:      # per-run folders only (never older, shared ones)
            shutil.rmtree(d, ignore_errors=True)
"""


def lab_py(*args):
    r = subprocess.run(lab_sudo("python3", "-c", LAB_PY, *args), capture_output=True, text=True, stdin=subprocess.DEVNULL)
    try:
        return json.loads(r.stdout) if r.stdout.strip() else None
    except ValueError:
        return None


def lab_runs():
    """Active lab runs: [{id, project, why, command, cwd, pgid, start}] (records of runs that are gone are removed on the way)."""
    return sorted(lab_py("list") or [], key=lambda r: r.get("start", 0))


def lab_reap(say=lambda m: None):
    """Stop the lab runs older than LAB_MAX_AGE that were not started with --keep (a demo server a worker forgot), log each one. -> the runs reaped."""
    res = lab_py("reap", str(LAB_MAX_AGE)) or {}
    for r in res.get("reaped", []):
        age = fmt_age(time.time() - r.get("start", time.time()))
        say(f"(lab: stopped run {r['id']} of {r['project']}: {age} old, over the {LAB_MAX_AGE // 3600} h limit; start with --keep to allow it)")
        lab_log_run(r["project"], r.get("cwd", ""), [r.get("command", "")], f"reaped after {age} (over {LAB_MAX_AGE // 3600} h): {r.get('why', '')}", time.time() - r.get("start", time.time()), -15, [])
    return res.get("reaped", [])


TMP_LOW = 10                              # percent free (inodes or space) under which /tmp is reported


def tmp_owners(path="/tmp"):
    """{user: (entries, bytes)} under path, one `find` (only called when /tmp is low, so the walk is worth it)."""
    try:
        out = subprocess.run(["find", path, "-xdev", "-printf", "%u %s\n"], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.TimeoutExpired) as e:
        out = e.stdout.decode(errors="replace") if isinstance(getattr(e, "stdout", None), bytes) else (getattr(e, "stdout", None) or "")
    res = {}
    for line in out.splitlines():
        u, _, size = line.rpartition(" ")
        n, b = res.get(u, (0, 0))
        res[u] = (n + 1, b + (int(size) if size.isdigit() else 0))
    return res


def tmp_warning(path="/tmp", statvfs=os.statvfs, owners=tmp_owners):
    """A one-paragraph warning when path has under TMP_LOW percent of its inodes or space free, naming the top owners; None when there is room.
    (12-10: lab runs left servers and temp dirs, /tmp ran out of inodes, and every command failed.)"""
    try:
        v = statvfs(path)
    except OSError:
        return None
    ino = 100 * v.f_ffree / v.f_files if v.f_files else 100
    space = 100 * v.f_bavail / v.f_blocks if v.f_blocks else 100
    low = [f"{ino:.0f}% of inodes" for _ in [0] if ino < TMP_LOW] + [f"{space:.0f}% of space ({v.f_bavail * v.f_frsize / 2**30:.1f} GB)" for _ in [0] if space < TMP_LOW]
    if not low:
        return None
    by_inodes = ino < TMP_LOW
    top = sorted(owners(path).items(), key=lambda kv: -kv[1][0 if by_inodes else 1])[:3]
    who = ", ".join(f"{u} {n} files" if by_inodes else f"{u} {b / 2**30:.1f} GB" for u, (n, b) in top)
    return f"{path} has only {' and '.join(low)} free (top owners: {who or 'unknown'}). Check `hyperbeam lab status` for forgotten runs (`hyperbeam lab stop NAME`)."


def lab_caller_project():
    """The project the caller means: the folder's project when inside a git repo, else $HB_PROJECT."""
    cwd = Path.cwd()
    if subprocess.run(["git", "-C", str(cwd), "rev-parse", "--git-dir"], capture_output=True).returncode == 0:
        return lab_project_name(cwd)
    return os.environ.get("HB_PROJECT") or None


def fmt_age(sec):
    sec = int(sec)
    return f"{sec}s" if sec < 60 else f"{sec // 60}m{sec % 60:02d}s" if sec < 3600 else f"{sec // 3600}h{sec % 3600 // 60:02d}m"


# ---------- lab digest: what the day's lab runs show (plain script, no tokens) ----------
lab_stop_note = lambda rc, timeout: f"(lab: stopped after {timeout} s; raise it with --timeout)" if rc in (124, 137) else ""   # timeout's 124, or its kill -k (137)
KILLED = lambda rc: rc < 0 or rc in (137, 143)        # stopped by a signal (a reset, a timeout kill): not a test result
TRIVIAL_MIN_SECONDS = 30                              # a repeated command is only worth a tool if it cost this much in total


def norm_command(cmd):
    """A command with what changes between runs stripped: a leading `cd X &&`, `2>&1`, `| tail/head`, paths, ids, long numbers."""
    c = " ".join(str(cmd).split())
    c = re.sub(r"^(?:cd \S+ && )+", "", c)
    c = re.sub(r"\s*2>&1", "", c)
    c = re.sub(r"\s*\|\s*(?:tail|head)(?: -\w+)*(?: \d+)?\s*$", "", c)
    out = []
    for t in c.split(" "):
        if "/" in t or re.search(r"\.(?:py|js|ts|tsx|jsx|mjs|toml|json|md|txt|sh|log|csv|yml|yaml)$", t):
            t = "<path>"
        elif re.fullmatch(r"[0-9a-f]{7,}", t):
            t = "<id>"
        elif re.fullmatch(r"\d{3,}", t):
            t = "<n>"
        if not (out and out[-1] == t == "<path>"):
            out.append(t)
    return " ".join(out)


def read_lab_runs(since=None):
    """The run log (lab-runs.jsonl) as a list of dicts, oldest first; `since` = 'YYYY-MM-DD' keeps runs from that day on."""
    try:
        runs = [json.loads(l) for l in LAB_LOG().read_text().splitlines() if l.strip()]
    except (OSError, ValueError):
        return []
    return [r for r in runs if not since or r["time"][:10] >= since]


def lab_digest(runs):
    """-> dict: per-project totals, flaky commands, slowest, repeated commands and sequences, and the tool candidates among them. Runs of the tools'
    own tests ('tool test: ...') are not work and are left out."""
    runs = [r for r in runs if not (r.get("why") or "").startswith("tool test:")]
    for r in runs:
        r["_n"] = norm_command(r["command"])
    proj = {}
    for r in runs:
        d = proj.setdefault(r["project"], dict(runs=0, seconds=0.0, failed=0, killed=0))
        d["runs"] += 1
        d["seconds"] += r["seconds"]
        d["failed"] += r["exit"] > 0 and not KILLED(r["exit"])
        d["killed"] += KILLED(r["exit"])
    groups = {}
    for r in runs:
        groups.setdefault((r["project"], r["_n"]), []).append(r)
    flaky = []
    for (pj, n), rs in groups.items():
        for day in sorted({x["time"][:10] for x in rs}):
            d = [x for x in rs if x["time"][:10] == day]
            seen_fail = False
            for x in d:
                if x["exit"] > 0 and not KILLED(x["exit"]):
                    seen_fail = True
                elif x["exit"] == 0 and seen_fail:
                    flaky.append(dict(project=pj, command=n, day=day, failed=sum(1 for y in d if y["exit"] > 0 and not KILLED(y["exit"])), passed=sum(1 for y in d if y["exit"] == 0)))
                    break
    slow = sorted(({"project": pj, "command": n, "max": max(x["seconds"] for x in rs), "count": len(rs), "total": sum(x["seconds"] for x in rs)} for (pj, n), rs in groups.items()),
                  key=lambda d: -d["total"])[:5]                # where the time went: count x duration, so 6 x 15 min ranks above 1 x 45 min
    repeated = sorted(({"project": pj, "command": n, "count": len(rs), "total": sum(x["seconds"] for x in rs),
                        "failed": sum(1 for x in rs if x["exit"] > 0 and not KILLED(x["exit"]))} for (pj, n), rs in groups.items() if len(rs) >= 3), key=lambda d: -d["total"])
    seqs = {}
    for pj in {r["project"] for r in runs}:
        rs = sorted((r for r in runs if r["project"] == pj), key=lambda r: r["time"])
        sessions, cur = [], []
        for r in rs:                                    # a new session after a 20 minute gap
            if cur and time.mktime(time.strptime(r["time"], "%Y-%m-%dT%H:%M:%S")) - time.mktime(time.strptime(cur[-1]["time"], "%Y-%m-%dT%H:%M:%S")) > 1200:
                sessions.append(cur)
                cur = []
            cur.append(r)
        sessions.append(cur)
        for n in (3, 2):
            for sess in sessions:
                for i in range(len(sess) - n + 1):
                    win = sess[i:i + n]
                    key = (pj, tuple(x["_n"] for x in win))
                    if len(set(key[1])) > 1:
                        e = seqs.setdefault(key, dict(count=0, total=0.0))
                        e["count"] += 1
                        e["total"] += sum(x["seconds"] for x in win)
    sequences = [dict(project=k[0], commands=list(k[1]), **v) for k, v in seqs.items() if v["count"] >= 3]
    sequences = [q for q in sequences if not any(len(o["commands"]) > len(q["commands"]) and o["project"] == q["project"] and o["count"] == q["count"]
                                                 and any(o["commands"][i:i + len(q["commands"])] == q["commands"] for i in range(len(o["commands"]))) for o in sequences)]
    sequences.sort(key=lambda d: -d["total"])
    cands = [dict(kind="command", project=r["project"], what=r["command"], count=r["count"], total=r["total"]) for r in repeated if r["total"] >= TRIVIAL_MIN_SECONDS] + \
            [dict(kind="sequence", project=q["project"], what=" -> ".join(q["commands"]), count=q["count"], total=q["total"]) for q in sequences if q["total"] >= TRIVIAL_MIN_SECONDS]
    cands.sort(key=lambda c: -c["total"])                       # commands and sequences together, biggest total cost first
    tools = {}
    for n in tool_names():
        pats = []
        try:
            pats = [re.compile(x.strip()) for x in (TOOLS_SRC / n / "replaces").read_text().splitlines() if x.strip()]
        except (OSError, re.error):
            pass
        used = [r for r in runs if (r.get("why") or "") == f"tool {n}"]
        by_hand = [r for r in runs if (r.get("why") or "") != f"tool {n}" and any(p.search(r["command"]) for p in pats)]
        tools[n] = dict(used=len(used), failed=sum(1 for r in used if r["exit"] != 0), by_hand=len(by_hand))
    return dict(runs=len(runs), seconds=sum(r["seconds"] for r in runs), projects=proj, flaky=flaky, slow=slow, repeated=repeated, sequences=sequences, candidates=cands,
                tools=tools)


def mins(sec):
    return f"{sec / 60:.1f} min" if sec >= 60 else f"{sec:.0f} s"


def format_digest(d, tool_notes=(), title="Lab digest"):
    if not d["runs"]:
        return f"{title}: no lab runs logged."
    L = [f"{title}: {d['runs']} runs, {mins(d['seconds'])}", "", "per project"]
    for pj, v in sorted(d["projects"].items(), key=lambda kv: -kv[1]["seconds"]):
        L.append(f"  {pj:<16} {v['runs']:>3} runs  {mins(v['seconds']):>9}  {v['failed']} failed" + (f", {v['killed']} killed (stopped by a signal)" if v["killed"] else ""))
    L += ["", "flaky (the same command failed, then passed, the same day)"] + ([f"  {x['project']}: {x['command'][:90]}  ({x['failed']} failed, {x['passed']} passed, {x['day']})" for x in d["flaky"]] or ["  none"])
    L += ["", "where the time went (total = count x average; the biggest total first, so a command run often can outrank one slow run)"]
    L += [f"  {mins(x['total']):>9}  {x['project']}: {x['command'][:80]}  ({x['count']}x, avg {mins(x['total'] / x['count'])}, longest {mins(x['max'])})" for x in d["slow"]]
    L += ["", "tool candidates (repeated work that cost real time)"]
    L += [f"  {c['count']}x  {mins(c['total']):>9}  {c['project']}: {c['what'][:100]}  [{c['kind']}]" for c in d["candidates"]] or ["  none"]
    tl = [f"  {n}: used {v['used']}x, failed {v['failed']}" + (f", done by hand {v['by_hand']}x (use the tool)" if v["by_hand"] else "")
          for n, v in d.get("tools", {}).items()]
    if tl or tool_notes:
        L += ["", "tools"] + tl + [f"  {n}" for n in tool_notes]
    return "\n".join(L)


def tool_names():
    """Tools: tools/NAME/ with an executable NAME, or a Go tool (go.mod) that is built on first use."""
    t = TOOLS_SRC
    return [x.name for x in sorted(t.iterdir()) if x.is_dir() and ((x / x.name).exists() or (x / "go.mod").exists())] if t.is_dir() else []


def build_tool(n):
    """A Go tool (tools/NAME/go.mod) is built to tools/NAME/NAME when a source is newer than the binary. Compiling is not a test: it runs as
    the user, and the binary goes into the lab with tools/. -> None, or why the build failed."""
    d = TOOLS_SRC / n
    if not (d / "go.mod").exists():
        return None
    b = d / n
    newest = max(f.stat().st_mtime for f in [d / "go.mod", *d.rglob("*.go")])
    if b.exists() and b.stat().st_mtime >= newest:
        return None
    try:
        r = subprocess.run(["go", "build", "-o", n, "."], cwd=d, capture_output=True, text=True, timeout=300)
    except FileNotFoundError:
        return "go is not installed (it builds this tool)"
    return None if r.returncode == 0 else "go build failed: " + ((r.stderr or r.stdout).strip().splitlines() or ["?"])[-1][:120]


def run_tool_tests(names=None):
    """Run each tool's test (tools/NAME/test) in the lab. -> [(name, ok, last output line)]. Needs the lab; ([] and no error) without tools."""
    out = []
    for n in names or tool_names():
        err = build_tool(n)
        if err:
            out.append((n, False, err))
            continue
        if not (TOOLS_SRC / n / "test").exists():
            out.append((n, False, "no test file (tools/%s/test)" % n))
            continue
        ns = types.SimpleNamespace(action="run", dir=str(TOOLS_SRC), name="hyperbeam-tools", why=f"tool test: {n}", fresh=False, timeout=180, cmd=["--", "bash", f"{n}/test"], quiet=True)
        rc = cmd_lab(ns)
        tail = (read_lab_runs()[-1:] or [{"tail": []}])[0]["tail"]
        out.append((n, rc == 0, (tail[-1] if tail else "")[:100]))
    return out


def tool_test_notes():
    """Notes for the digest: a failing tool test (or a lab that is not there to run them)."""
    if not tool_names():
        return []
    if lab_ready():
        return ["tool tests not run: the lab is not ready"]
    return [f"tool {n}: its test FAILS ({tail})" for n, ok, tail in run_tool_tests() if not ok]


TOOLS_CHECK = DATA_DIR / "tools-check.json"


def daily_tool_check():
    """Once a day (the first sidebar start): every tool's test in the lab, so a broken tool shows before agents route around it.
    -> the failing [(name, why)], or None when it already ran today, there are no tools, or the lab isn't ready."""
    try:
        if json.loads(TOOLS_CHECK.read_text()).get("date") == time.strftime("%Y-%m-%d"):
            return None
    except (OSError, ValueError):
        pass
    if not tool_names() or lab_ready():
        return None
    failing = [(n, tail) for n, ok, tail in run_tool_tests() if not ok]
    TOOLS_CHECK.write_text(json.dumps({"date": time.strftime("%Y-%m-%d"), "failing": failing}))
    return failing


def tool_check_findings():
    """Quiet notes for the hyperbeam row from the last daily check (cleared by the next check, or by `hyperbeam tool --test` passing)."""
    try:
        failing = json.loads(TOOLS_CHECK.read_text()).get("failing", [])
    except (OSError, ValueError):
        return []
    return [f"tool {n} fails its test: {why} (hyperbeam tool --test {n})" for n, why in failing if n in tool_names()]


def cmd_lab_digest(a):
    since = a.since or (time.strftime("%Y-%m-%d") if a.today else None)
    d = lab_digest(read_lab_runs(since))
    print(format_digest(d, tool_test_notes() if not a.no_tests else (), "Lab digest" + (f" since {since}" if since else "")))
    return 0


def cmd_tool(a):
    """hyperbeam tool NAME [ARGS]: a tool of tools/ in the lab, in the current project's synced copy. --list prints TOOLS.md. --test [NAME] runs tests."""
    if a.list:
        print((HERE / "TOOLS.md").read_text() if (HERE / "TOOLS.md").is_file() else "no TOOLS.md")
        return 0
    if os.environ.get("HB_LAB"):
        print(LAB_NESTED)
        return 2
    global TOOLS_SRC
    if a.dir and (Path(a.dir).expanduser() / "tools").is_dir():     # --dir X: X's tools (a branch's), not the installed copy's
        TOOLS_SRC = Path(a.dir).expanduser().resolve() / "tools"
    if a.test:
        res = run_tool_tests([a.name] if a.name else None)
        try:                                       # a passing test clears that tool's red finding
            d = json.loads(TOOLS_CHECK.read_text())
            d["failing"] = [f for f in d.get("failing", []) if not any(n == f[0] and ok for n, ok, _ in res)]
            TOOLS_CHECK.write_text(json.dumps(d))
        except (OSError, ValueError):
            pass
        for n, ok, tail in res:
            print(f"{'PASS' if ok else 'FAIL'} {n}" + ("" if ok else f"  {tail}"))
        return 0 if all(ok for _, ok, _ in res) else 1
    if not a.name:
        print("usage: hyperbeam tool NAME [ARGS...]   (hyperbeam tool --list shows the tools, hyperbeam tool --test [NAME] runs their tests)")
        return 2
    if a.name not in tool_names():
        print(f"hyperbeam tool: no tool called {a.name}. Tools: {', '.join(tool_names()) or 'none yet'}  (hyperbeam tool --list)")
        return 2
    err = build_tool(a.name)
    if err:
        print(f"hyperbeam tool {a.name}: {err}  (hyperbeam tool --test {a.name})")
        return 1
    if (TOOLS_SRC / a.name / "host").exists():     # a tool that reads the user's own data (recall) runs as the user, read-only and offline by design
        return subprocess.run([str(TOOLS_SRC / a.name / a.name), *a.args]).returncode
    ns = types.SimpleNamespace(action="run", dir=a.dir, name=None, why=f"tool {a.name}", fresh=False, timeout=a.timeout, cmd=["--", f"{LAB_HOME}/tools/{a.name}/{a.name}", *a.args])
    return cmd_lab(ns)




def lab_ready():
    """None if the lab works, else the reason it doesn't. States facts only: the lab's setup is the user's, no message tells anyone to run it."""
    if os.environ.get("HB_LAB"):
        return LAB_NESTED
    try:
        pwd.getpwnam(LAB_USER)
    except KeyError:
        return LAB_SETUP
    if not os.path.ismount(LAB_HOME):
        return f"The lab user exists but {LAB_HOME} is not mounted. {LAB_USERS_OWN}"
    if subprocess.run(["sudo", "-n", "-u", LAB_USER, "true"], capture_output=True, stdin=subprocess.DEVNULL).returncode:
        return f"`sudo -n -u {LAB_USER} true` failed from this process. If you are inside a lab run this is expected (no nesting); otherwise {LAB_USERS_OWN}"
    return None


def lab_sudo(*args):
    return ["sudo", "-n", "-H", "-u", LAB_USER, *args]


def lab_xvfb():
    """Make sure the lab's virtual display (Xvfb on :99, run as hblab, no network) is up. False if Xvfb isn't installed."""
    sock = Path("/tmp/.X11-unix/X99")
    if sock.exists():
        return True
    if not shutil.which("Xvfb"):
        return False
    subprocess.run(lab_sudo("setsid", "-f", "sh", "-c", f"exec Xvfb {LAB_DISPLAY} -screen 0 1280x800x24 -nolisten tcp >{LAB_HOME}/xvfb.log 2>&1"),
                   stdin=subprocess.DEVNULL, capture_output=True)
    for _ in range(25):
        if sock.exists():
            return True
        time.sleep(0.2)
    return False


# podman and docker for lab runs (rootless podman, see docs/PODMAN.md). Ubuntu's AppArmor profile for pasta (podman's network helper) only lets it open
# network namespaces under /tmp, so podman gets one runtime dir there, `/tmp/hblab-podman`, for all runs (podman records its runtime dir in its state, so a per-run dir breaks the second run). `docker` is a shim to a podman socket in that dir,
# so `docker compose up` works unchanged and can never reach the user's real Docker.
LAB_SHIM_PODMAN = """#!/bin/sh
# hyperbeam-lab-shim v2: podman with a runtime dir under /tmp
d=/tmp/hblab-podman
mkdir -p -m 700 "$d"
XDG_RUNTIME_DIR="$d" exec /usr/bin/podman "$@"
"""
LAB_SHIM_DOCKER = """#!/bin/sh
# hyperbeam-lab-shim v2: docker through a podman socket
d=/tmp/hblab-podman
mkdir -p -m 700 "$d"
if [ ! -S "$d/podman.sock" ]; then
  (XDG_RUNTIME_DIR="$d" setsid /usr/bin/podman system service --time=0 "unix://$d/podman.sock" >/dev/null 2>&1 &)
  i=0; while [ ! -S "$d/podman.sock" ] && [ $i -lt 50 ]; do sleep 0.2; i=$((i+1)); done
fi
DOCKER_HOST="unix://$d/podman.sock" exec /usr/bin/docker "$@"
"""


def lab_ensure_shims():
    """podman/docker shims in hblab's ~/.local/bin (first on PATH in a lab run); written once, only when podman is installed."""
    if not shutil.which("podman"):
        return
    for name, body in (("podman", LAB_SHIM_PODMAN), ("docker", LAB_SHIM_DOCKER)):
        f = f"{LAB_HOME}/.local/bin/{name}"
        have = subprocess.run(lab_sudo("grep", "-qF", body.splitlines()[1], f), capture_output=True, stdin=subprocess.DEVNULL).returncode == 0
        if not have:
            subprocess.run(lab_sudo("sh", "-c", 'mkdir -p "$(dirname "$1")" && cat > "$1" && chmod 755 "$1"', "_", f), input=body.encode(), capture_output=True)


# ---------- lab prune: synced copies nobody used for N days, and old cache files ----------
LAB_PRUNE_DAYS, LAB_PRUNE_AUTO_DAYS, LAB_PRUNE_AUTO_PERCENT, LAB_CACHE_DAYS = 3, 1, 70, 14


def lab_copy_last_use(name, mtime, log):
    """When a synced copy was last used: the later of its newest run in the run log and the folder's own mtime (epoch seconds)."""
    return max(mtime, log.get(name, 0))


def lab_prune_pick(copies, keep, active, now, days):
    """The copies to remove: [(name, kb, last use epoch)] unused for `days` days, not a base copy (name in `keep`), no active run (`active` names). -> the same tuples, oldest first."""
    return sorted((c for c in copies if c[0] not in keep and c[0] not in active and now - c[2] >= days * 86400), key=lambda c: c[2])


def lab_prune_keep():
    """Base copies that are never pruned: the manifests' project names, hyperbeam itself and the tools' copy."""
    return {f.stem for f in MANIFESTS.glob("*.toml")} | {"hyperbeam", "hyperbeam-tools"}


def lab_run_log_last():
    """{copy name: epoch of its last logged run}."""
    last = {}
    for r in read_lab_runs():
        try:
            last[r["project"]] = time.mktime(time.strptime(r["time"], "%Y-%m-%dT%H:%M:%S"))
        except (KeyError, ValueError):
            pass
    return last


def lab_copies():
    """The synced copies in /srv/hblab/projects: [(name, kb, mtime)] (read as hblab, the folder is his)."""
    sh = f'cd {LAB_HOME}/projects 2>/dev/null || exit 0; for d in *; do [ -d "$d" ] && printf "%s\\t%s\\t%s\\n" "$d" "$(du -sk -- "$d" | cut -f1)" "$(stat -c %Y -- "$d")"; done'
    r = subprocess.run(lab_sudo("sh", "-c", sh), capture_output=True, text=True, stdin=subprocess.DEVNULL)
    out = []
    for l in r.stdout.splitlines():
        f = l.split("\t")
        if len(f) == 3 and f[1].isdigit() and f[2].isdigit():
            out.append((f[0], int(f[1]), int(f[2])))
    return out


def fmt_kb(kb):
    return f"{kb / 2**20:.1f} GB" if kb >= 2**20 else f"{kb / 1024:.0f} MB"


def lab_prune(days=LAB_PRUNE_DAYS, dry=False, caches=False, say=print, extra_keep=()):
    """Remove the lab's synced copies unused for `days` days (see lab_prune_pick); with `caches` also old cache files. Prints each removal. -> kb freed (copies only)."""
    log, active = lab_run_log_last(), {r["project"] for r in lab_runs()} | set(extra_keep)
    copies = [(n, kb, lab_copy_last_use(n, mt, log)) for n, kb, mt in lab_copies()]
    # a run's project name is the copy's name, except for path dependencies (their own folder name): both are protected by name
    pick = lab_prune_pick(copies, lab_prune_keep(), active, time.time(), days)
    freed = 0
    for n, kb, last in pick:
        say(f"{'would remove' if dry else 'removed'} {n}  {fmt_kb(kb)}  (last used {fmt_age(time.time() - last)} ago)")
        if not dry and re.fullmatch(r"[A-Za-z0-9._-]+", n) and n not in (".", ".."):
            subprocess.run(lab_sudo("rm", "-rf", "--", f"{LAB_HOME}/projects/{n}"), stdin=subprocess.DEVNULL, capture_output=True)
        freed += kb
    if pick:
        say(f"{'would free' if dry else 'freed'} {fmt_kb(freed)} in {len(pick)} copies")
    if caches:
        freed += lab_prune_caches(dry, say)
    return freed


def lab_prune_caches(dry, say):
    """uv cache prune, plus the playwright browsers (a whole browser folder only when no file in it was read for LAB_CACHE_DAYS days), pnpm and npm files not read for that long."""
    c, d = f"{LAB_HOME}/cache", LAB_CACHE_DAYS
    du = subprocess.run(lab_sudo("sh", "-c", f"cd {c} 2>/dev/null && du -sh uv playwright pnpm-store npm 2>/dev/null"), capture_output=True, text=True, stdin=subprocess.DEVNULL)
    say("caches before: " + ", ".join(f"{l.split(chr(9))[1]} {l.split(chr(9))[0]}" for l in du.stdout.splitlines() if "\t" in l))
    if dry:
        say(f"(dry run: would run `uv cache prune` and remove cache files not read for {d} days)")
        return 0
    env = ["env", "-i", f"HOME={LAB_HOME}", f"UV_CACHE_DIR={c}/uv", "PATH=/usr/local/bin:/usr/bin:/bin:" + f"{LAB_HOME}/.local/bin"]
    r = subprocess.run(lab_sudo("sh", "-c", 'cd "$1" && shift && exec "$@"', "_", str(LAB_HOME), *env, "uv", "cache", "prune"), capture_output=True, text=True, stdin=subprocess.DEVNULL)
    say("uv cache prune: " + ((r.stdout + r.stderr).strip().splitlines() or ["done"])[-1])
    sh = (f'cd {c} 2>/dev/null || exit 0; '
          f'for e in playwright/*; do [ -e "$e" ] && [ -z "$(find "$e" -type f -atime -{d} -print -quit)" ] && rm -rf -- "$e" && echo "removed $e"; done; '
          f'find pnpm-store npm -type f -atime +{d} -delete 2>/dev/null; find pnpm-store npm -mindepth 1 -type d -empty -delete 2>/dev/null; true')
    r = subprocess.run(lab_sudo("sh", "-c", sh), capture_output=True, text=True, stdin=subprocess.DEVNULL)
    for l in r.stdout.splitlines():
        say(l)
    du = subprocess.run(lab_sudo("sh", "-c", f"cd {c} 2>/dev/null && du -sh uv playwright pnpm-store npm 2>/dev/null"), capture_output=True, text=True, stdin=subprocess.DEVNULL)
    say("caches after: " + ", ".join(f"{l.split(chr(9))[1]} {l.split(chr(9))[0]}" for l in du.stdout.splitlines() if "\t" in l))
    return 0


def lab_auto_prune(keep_name=None):
    """At the start of `lab run`: when the lab disk is over LAB_PRUNE_AUTO_PERCENT full, remove copies unused for a day. Quiet unless it removes something."""
    try:
        u = shutil.disk_usage(LAB_HOME)
        if u.used * 100 < u.total * LAB_PRUNE_AUTO_PERCENT:
            return 0
        return lab_prune(LAB_PRUNE_AUTO_DAYS, say=lambda m: print(f"(lab: disk {u.used * 100 // u.total}% full, pruning: {m})", file=sys.stderr), extra_keep=[keep_name] if keep_name else [])
    except Exception as e:                      # housekeeping must never stop a run
        print(f"(lab: auto prune failed: {e})", file=sys.stderr)
        return 0


def cmd_lab(a):
    """hyperbeam lab run|reset|status. The code goes in as a copy; everything runs as hblab (it can't signal the user's processes)."""
    if a.action == "log":
        return cmd_lab_log(a)
    if a.action == "digest":
        return cmd_lab_digest(a)
    msg = lab_ready()
    if msg:
        print(msg)
        return 2
    if a.action == "status":
        u = shutil.disk_usage(LAB_HOME)
        img = Path("/var/lib/hyperbeam-lab.img")
        print(f"lab: user {LAB_USER}, {LAB_HOME} mounted; disk {u.used / 2**30:.1f} of {u.total / 2**30:.1f} GB used"
              + (f" (image file {img.stat().st_size / 2**30:.0f} GB)" if img.exists() else ""))
        # /srv/hblab is hblab's (mode 750): list it as hblab, and say so instead of crashing if that fails
        du = subprocess.run(lab_sudo("sh", "-c", f"cd {LAB_HOME} 2>/dev/null && du -sh projects/* cache/* 2>/dev/null"), capture_output=True, text=True, stdin=subprocess.DEVNULL)
        rows = [l.split("\t") for l in du.stdout.splitlines() if "\t" in l]
        print("synced projects: " + (", ".join(f"{n.split('/', 1)[1]} {sz}" for sz, n in rows if n.startswith("projects/")) or "none"))
        print("caches: " + (", ".join(f"{n.split('/', 1)[1]} {sz}" for sz, n in rows if n.startswith("cache/")) or "none"))
        print(f"virtual display {LAB_DISPLAY}: " + ("up" if Path("/tmp/.X11-unix/X99").exists() else "not running (starts with the next `lab run`)"))
        lab_reap(print)
        runs = lab_runs()
        print("active runs: " + ("none" if not runs else ""))
        for r in runs:
            print(f"  {r['project']:<16} {fmt_age(time.time() - r.get('start', time.time())):>8}  {r.get('why') or '(no why)'}  | {r.get('command', '')[:60]}  [{r['id']}]")
        ps = subprocess.run(["ps", "-u", LAB_USER, "-o", "pid,etime,args"], capture_output=True, text=True).stdout.strip()
        print("processes:\n" + (ps if len(ps.splitlines()) > 1 else "  none"))
        return 0
    if a.action == "prune":
        before = shutil.disk_usage(LAB_HOME)
        lab_prune(a.days, a.dry_run, a.caches)
        after = shutil.disk_usage(LAB_HOME)
        print(f"disk: {before.used / 2**30:.1f} -> {after.used / 2**30:.1f} of {after.total / 2**30:.1f} GB used" + (" (dry run, nothing removed)" if a.dry_run else ""))
        return 0
    if a.action == "stop":
        name = a.project or lab_caller_project()
        if not name:
            print("hyperbeam lab stop: which project? Give a name (hyperbeam lab stop dotwork), or run it inside the project's folder.")
            return 2
        res = lab_py("stop", name)
        if res is None:
            print("hyperbeam lab stop: could not reach the lab")
            return 1
        print(f"lab stop {name}: " + (f"stopped {len(res['stopped'])} run(s) ({res['killed']} processes); other projects and the display were not touched" if res["stopped"] else "no active runs of this project"))
        return 0
    if a.action == "reset":
        if not os.path.ismount(LAB_HOME):
            print("refusing to wipe: the lab disk is not mounted")
            return 1
        mine = lab_caller_project()
        others = [r for r in lab_runs() if r["project"] != mine]
        if others and not a.force:
            print("lab reset refused: other projects have runs going:\n" + "\n".join(
                f"  {r['project']}  {fmt_age(time.time() - r.get('start', time.time()))}  {r.get('why') or '(no why)'}" for r in others) +
                "\nReset would kill them. Stop only your own runs with `hyperbeam lab stop`. (The user can override with `lab reset --force`.)")
            return 1
        if a.force:                                          # the user only (the guard blocks agents): everything hblab runs, the display too
            lab_py("killall")
            subprocess.run(lab_sudo("rm", "-f", "/tmp/.X11-unix/X99", "/tmp/.X99-lock"), capture_output=True, stdin=subprocess.DEVNULL)
        elif mine:
            lab_py("stop", mine)
        lab_py("clean")
        if a.all:
            subprocess.run(lab_sudo("sh", "-c", f"find {LAB_HOME} -mindepth 1 -maxdepth 1 ! -name lost+found ! -name runs ! -name tmux ! -name rt ! -name tmp -exec rm -rf -- {{}} +"),
                           capture_output=True, stdin=subprocess.DEVNULL)
        print("lab reset: " + ("everything hblab ran was stopped (forced), " if a.force else f"your runs ({mine or 'none'}) stopped, other projects' runs and the display left alone, ")
              + ("synced projects and caches wiped" if a.all else "leftover run files removed; synced projects and caches kept (--all wipes them too)"))
        return 0
    explicit = a.cmd[:1] == ["--"]
    cmd = a.cmd[1:] if explicit else a.cmd
    if not cmd:
        print(LAB_RUN_USAGE)
        return 2
    # Options go before the command (or before `--`). argparse hands everything after the command to it, so a misplaced option would run as part of the
    # command. After `--` only the two names no real command uses are refused; a single-argument shell line is never scanned.
    stray = [c for c in cmd[1:] if (c.split("=")[0] in ("--why", "--fresh", "--collect") or (not explicit and c.split("=")[0] in ("--timeout", "--dir", "--name")))] if len(cmd) > 1 else []
    if stray:
        i = cmd.index(stray[0], 1)
        took = 2 if stray[0] != "--fresh" and "=" not in stray[0] and i + 1 < len(cmd) else 1       # the option and its value
        opt = shlex.join(cmd[i:i + took])
        print(f"hyperbeam lab run: {stray[0].split('=')[0]} comes after the command, so it would be passed to the command. Put the options before it:\n\n"
              f"  hyperbeam lab run {opt} -- {shlex.join(cmd[:i] + cmd[i + took:])}\n\n"
              f"(if the command itself needs {stray[0].split('=')[0]}, give it as one quoted shell line: hyperbeam lab run -- {shlex.quote(' '.join(cmd))})", file=sys.stderr)
        return 2
    if not a.why:
        print("hyperbeam lab run: --why is needed. Give a short reason before the command, e.g.\n\n  hyperbeam lab run --why 'unit tests' -- uv run pytest -q\n\n(it goes in the run log)", file=sys.stderr)
        return 2
    src = Path(a.dir or os.getcwd()).resolve()
    if src in (Path("/"), Path.home()):
        print(f"refusing to copy {src} into the lab: give the project or worktree directory")
        return 2
    try:
        deps = lab_path_deps(src)
    except LabDepError as e:
        print(f"lab: {e}", file=sys.stderr)
        return 2
    name = re.sub(r"[^A-Za-z0-9._-]", "_", a.name or lab_copy_name(src))
    dest = f"{LAB_HOME}/projects/{name}"
    if a.name and a.name not in lab_prune_keep() and a.name != lab_copy_name(src):
        print(f"(lab: --name {a.name} makes a copy of its own, which stays on the lab disk until `hyperbeam lab prune`. Leave --name out: {lab_copy_name(src)} is reused on every run.)", file=sys.stderr)
    subprocess.run(lab_sudo("sh", "-c", 'mkdir -p -m700 "$1/rt" "$1/tmux" "$1/tmp" "$1/cache" && if [ -n "$3" ]; then rm -rf -- "$2"; fi; mkdir -p -m750 "$2"',
                            "_", str(LAB_HOME), dest, "fresh" if a.fresh else ""), check=True, stdin=subprocess.DEVNULL)
    if subprocess.run(lab_sudo("test", "-x", f"{LAB_TOOLS}/node_modules/.bin/pnpm"), stdin=subprocess.DEVNULL).returncode:      # once: pnpm for the lab
        print("(lab: installing pnpm once into the lab disk...)", file=sys.stderr)
        subprocess.run(lab_sudo("env", "-i", f"HOME={LAB_HOME}", "PATH=/usr/local/bin:/usr/bin:/bin", f"npm_config_cache={LAB_HOME}/cache/npm", "sh", "-c",
                                f'mkdir -p {LAB_TOOLS} && npm install --silent --no-audit --no-fund --prefix {LAB_TOOLS} pnpm'), stdin=subprocess.DEVNULL, capture_output=True)
    if subprocess.run(lab_sudo("sh", "-c", f"ls -d {LAB_HOME}/cache/playwright/chromium-* >/dev/null 2>&1"), stdin=subprocess.DEVNULL).returncode:     # once: a shared chromium
        print("(lab: installing Playwright chromium once into the lab disk...)", file=sys.stderr)
        subprocess.run(lab_sudo("env", "-i", f"HOME={LAB_HOME}", "PATH=/usr/local/bin:/usr/bin:/bin", f"npm_config_cache={LAB_HOME}/cache/npm",
                                f"PLAYWRIGHT_BROWSERS_PATH={LAB_HOME}/cache/playwright", "sh", "-c",
                                f'npm install --silent --no-audit --no-fund --prefix {LAB_TOOLS} playwright && {LAB_TOOLS}/node_modules/.bin/playwright install chromium'),
                       stdin=subprocess.DEVNULL, capture_output=True)
    # One synced copy per project: rsync (as hblab) from the worktree or checkout. What the lab built there (node_modules, .venv, ...) is excluded from
    # the sync, so it is neither copied from you nor deleted: only the first run installs. Secrets and personal files are never copied.
    ex = [f"--exclude={x}" for x in LAB_SYNC_EXCLUDE]
    sync = subprocess.run(["rsync", "-a", "--delete", "--include=.env.example", *ex, "-e", str(HERE / "lab/sudo-hblab"), f"{src}/", f"lab:{dest}/"],
                          capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if sync.returncode:
        print(f"lab: copying {src} failed:\n{sync.stderr.strip()[-400:]}", file=sys.stderr)
        return 1
    lab_patch_abs(src, dest)
    for dep, real in deps:                     # uv path dependencies (../dep, or absolute under ROOT) sit next to the project's copy
        if real == src or dep == name:
            continue
        subprocess.run(lab_sudo("mkdir", "-p", "-m750", f"{LAB_HOME}/projects/{dep}"), stdin=subprocess.DEVNULL)
        r = subprocess.run(["rsync", "-a", "--delete", "--include=.env.example", *ex, "-e", str(HERE / "lab/sudo-hblab"), f"{real}/", f"lab:{LAB_HOME}/projects/{dep}/"],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL)
        if r.returncode:
            print(f"lab: copying the path dependency {real} failed:\n{r.stderr.strip()[-400:]}", file=sys.stderr)
            return 1
        lab_patch_abs(real, f"{LAB_HOME}/projects/{dep}")
    lab_ensure_shims()
    if (TOOLS_SRC).is_dir():                   # tools/ goes in with every run: `hyperbeam tool NAME` (or $HB_TOOLS/NAME/NAME) works in the lab
        subprocess.run(["rsync", "-a", "--delete", "-e", str(HERE / "lab/sudo-hblab"), f"{TOOLS_SRC}/", f"lab:{LAB_HOME}/tools/"], capture_output=True, stdin=subprocess.DEVNULL)
    lab_reap(lambda m: print(m, file=sys.stderr))
    lab_auto_prune(name)
    cache = f"{LAB_HOME}/cache"
    rid = uuid.uuid4().hex[:8]
    env = {"HOME": str(LAB_HOME), "USER": LAB_USER, "LOGNAME": LAB_USER, "PATH": f"{LAB_TOOLS}/node_modules/.bin:{LAB_HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin",
           "TERM": os.environ.get("TERM", "xterm-256color"), "LANG": "C.UTF-8", "TMUX_TMPDIR": f"{LAB_HOME}/tmux/{rid}", "XDG_RUNTIME_DIR": f"{LAB_HOME}/rt/{rid}",
           "TMPDIR": f"{LAB_HOME}/tmp/{rid}",
           "HB_RUN_ID": rid, "HB_RUN_PROJECT": name, "HB_RUN_WHY": a.why or "", "HB_RUN_CWD": str(src), "HB_RUN_CMD": cmd[0] if len(cmd) == 1 else shlex.join(cmd),
           "HB_LAB": "1", "HB_TOOLS": f"{LAB_HOME}/tools", "XDG_CACHE_HOME": cache, "npm_config_cache": f"{cache}/npm", "npm_config_store_dir": f"{cache}/pnpm-store",
           "PNPM_HOME": f"{cache}/pnpm", "COREPACK_HOME": f"{cache}/corepack", "UV_CACHE_DIR": f"{cache}/uv", "PIP_CACHE_DIR": f"{cache}/pip",
           "PLAYWRIGHT_BROWSERS_PATH": f"{cache}/playwright", "LAB_PORT_MIN": str(LAB_PORTS[0]), "LAB_PORT_MAX": str(LAB_PORTS[1]), "HB_LAB_PROJECT": name}
    if (TOOLS_SRC / "labbrowsers").is_dir():     # the Chromium build each Playwright in the project wants: installed into the shared cache, or the newest one stands in (one warning line)
        b = subprocess.run(lab_sudo("env", "-i", f"HOME={LAB_HOME}", "PATH=/usr/local/bin:/usr/bin:/bin", f"PLAYWRIGHT_BROWSERS_PATH={cache}/playwright",
                                    f"npm_config_cache={cache}/npm", "python3", f"{LAB_HOME}/tools/labbrowsers/labbrowsers", dest),
                           capture_output=True, text=True, stdin=subprocess.DEVNULL)
        for line in b.stderr.splitlines():
            (a.say(line) if getattr(a, "say", None) else print(line, file=sys.stderr))
    if getattr(a, "keep", False):
        env["HB_RUN_KEEP"] = "1"
    if lab_xvfb():
        env["DISPLAY"] = LAB_DISPLAY
    else:
        print("(lab: no virtual display: install xvfb; GUI tests will fail to open)", file=sys.stderr)
    # Its own session (setsid): the process group is recorded in /srv/hblab/runs/<id>.json while the run is alive. Everything it starts keeps HB_RUN_ID
    # in its environment, which is how `lab stop` finds grandchildren (browsers, dev servers) even if they leave the group.
    script = ('mkdir -p -m700 "$XDG_RUNTIME_DIR" "$TMUX_TMPDIR" "$TMPDIR" "' + str(LAB_HOME) + '/runs"; '
              'python3 -c \'import json,os,time;i=os.environ["HB_RUN_ID"];json.dump(dict(id=i,project=os.environ["HB_RUN_PROJECT"],why=os.environ["HB_RUN_WHY"],'
              'command=os.environ["HB_RUN_CMD"],cwd=os.environ["HB_RUN_CWD"],pgid=os.getpgrp(),start=time.time(),keep=bool(os.environ.get("HB_RUN_KEEP"))),open("' + str(LAB_HOME) + '/runs/"+i+".json","w"))\'; '
              'cd "$1" || exit 97; shift; t="$1"; shift; '
              'if [ $# -eq 1 ]; then exec timeout -k 5 "$t" bash -c "$1"; else exec timeout -k 5 "$t" "$@"; fi')
    t0, tail = time.time(), []
    p = subprocess.Popen(lab_sudo("env", "-i", *[f"{k}={v}" for k, v in env.items()], "setsid", "-w", "bash", "-c", script, "_", dest, str(a.timeout), *cmd),
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        for line in p.stdout:
            if getattr(a, "say", None):                      # the menu: its stdout is Textual's, so the lines go to a callback
                a.say(line.decode(errors="replace").rstrip("\n"))
            elif not getattr(a, "quiet", False):
                sys.stdout.buffer.write(line)
                sys.stdout.buffer.flush()
            tail = (tail + [line.decode(errors="replace").rstrip("\n")])[-20:]
        rc = p.wait()
    finally:                                      # also when you press Ctrl-C: what this run left behind is stopped, its record and dirs removed
        lab_py("done", rid)
    lab_log_run(name, src, cmd, a.why or "", time.time() - t0, rc, tail)
    if getattr(a, "collect", None):                       # --collect PATH: bring what the run made back to ~/.cache/hyperbeam-shots/<time>/
        path = a.collect if a.collect.startswith("/") else f"{dest}/{a.collect}"
        got = cmd_lab_collect(name, path, getattr(a, "collect_to", None))
        if got:
            print(f"(lab: collected {got[1]} files from {path} to {home_rel(got[0])})", file=sys.stderr)
    note = lab_stop_note(rc, a.timeout)
    if note:
        print(note, file=sys.stderr)
    return rc
