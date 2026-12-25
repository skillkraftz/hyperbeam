# hyperbeam, part 'shots': `hyperbeam shots PROJECT`: phone and desktop pictures of a web project's pages with layout checks (the browser work is tools/shots/shots, run in the lab). Runs in the namespace of the `hyperbeam` script (see its loader): no imports of its own.
SHOTS_DIR = DATA_DIR / "shots"


def shots_spec(name, manifest, mode="live", readme=False, widths=None):
    """The JSON the tool gets, from a manifest's [shots] section: {project, base, pages, phone_widths?, demo?, readme_images}. Raises ValueError with what to fix."""
    sh = (manifest or {}).get("shots")
    if not sh:
        raise ValueError(f"{name}: no [shots] section in projects/{name}.toml (pages = [[shots.pages]] with name and path, live_url and/or demo)")
    if mode == "auto":
        mode = "live" if sh.get("live_url") else "demo"
    pages = []
    for p in sh.get("pages", []):
        if not isinstance(p, dict) or not p.get("name") or not str(p.get("path", "")).startswith("/"):
            raise ValueError(f"{name}: every [[shots.pages]] needs a name and a path starting with /, got {p!r}")
        if (p.get("demo_only") and mode == "live") or (p.get("live_only") and mode == "demo"):      # demo_only: needs the made-up data; live_only: a page of the real data
            continue
        pages.append({"name": str(p["name"]), "path": p["path"], "actions": [str(x) for x in p.get("actions", [])], "expect_errors": bool(p.get("expect_errors"))})
    if not pages:
        raise ValueError(f"{name}: [shots] has no [[shots.pages]] for {mode} mode")
    if mode == "live" and not sh.get("live_url"):
        raise ValueError(f"{name}: [shots] has no live_url (use --demo, or add live_url)")
    if mode == "demo" and not sh.get("demo"):
        raise ValueError(f"{name}: [shots] has no demo command (a command that starts the app with made-up data on $PORT); use --live")
    spec = {"project": name, "base": sh["live_url"] if mode == "live" else "demo", "mode": mode, "pages": pages,
            "readme_images": {k: v for k, v in sh.get("readme_images", {}).items() if v in {p["name"] for p in pages}}}      # a README picture whose page is not shot in this mode is left out
    waits = {k: int(sh[f"{k}_wait"]) for k in ("load", "step", "end") if f"{k}_wait" in sh}      # manifest: load_wait, step_wait, end_wait (ms)
    if waits:
        spec["waits"] = waits
    ws = widths or sh.get("phone_widths")           # --widths beats the manifest; neither: the tool's default (390, 360)
    if ws:
        if not isinstance(ws, list) or not ws or not all(isinstance(w, int) and 280 <= w <= 1000 for w in ws):
            raise ValueError(f"{name}: phone_widths must be a list of widths in px, like [390, 360], got {ws!r}")
        spec["phone_widths"] = ws
    if mode == "demo":
        spec["demo"] = sh["demo"]
        spec["demo_timeout"] = int(sh.get("demo_timeout", 60))
    return spec


def shots_dest(name, now=None):
    """A folder of its own per run (the pid keeps two runs in the same minute apart)."""
    return SHOTS_DIR / name / (time.strftime("%Y-%m-%d-%H%M", now or time.localtime()) + f"-{os.getpid()}")


def worktree_of(proj, path):
    """PATH resolved if it is a git checkout sharing the repository of PROJ (a worktree of it), else None."""
    def common(d):
        r = subprocess.run(["git", "-C", str(d), "rev-parse", "--path-format=absolute", "--git-common-dir"], capture_output=True, text=True)
        return Path(r.stdout.strip()).resolve() if r.returncode == 0 and r.stdout.strip() else None
    a, b = common(path), common(proj)
    return Path(path).resolve() if a and a == b else None


def cmd_shots(a):
    """hyperbeam shots PROJECT [--live|--demo] [--zip] [--readme] [--full] [--dir WORKTREE]: see CLAUDE.md / docs/REFERENCE.md. Output: ~/.local/share/hyperbeam/shots/PROJECT/DATE-TIME/ (+ `latest`)."""
    name = a.project
    man = load_manifests().get(name)
    if man is None:
        print(f"hyperbeam shots: no project {name} (hyperbeam scan lists them)", file=sys.stderr)
        return 2
    try:
        widths = [int(w) for w in a.widths.split(",")] if getattr(a, "widths", None) else None
        spec = shots_spec(name, man, "demo" if a.demo else "live" if a.live else "auto", a.readme, widths)
    except ValueError as e:
        print(f"hyperbeam shots: {e}", file=sys.stderr)
        return 2
    proj = Path(os.path.expanduser(man.get("path", f"{ROOT}/{name}")))
    if not proj.is_dir():
        print(f"hyperbeam shots: {proj} is not a folder", file=sys.stderr)
        return 2
    if getattr(a, "dir", None):
        if not a.demo:
            print("hyperbeam shots: --dir needs --demo (the running app is main's, not the branch's)", file=sys.stderr)
            return 2
        wt = worktree_of(proj, Path(os.path.expanduser(a.dir)))
        if wt is None:
            print(f"hyperbeam shots: {a.dir} is not a git worktree of {name}'s repository ({proj})", file=sys.stderr)
            return 2
        proj = wt
    dest = shots_dest(name)
    out_in_lab = f"{LAB_HOME}/shots-out/{name}/{dest.name}"
    cmd = ["--", f"{LAB_HOME}/tools/shots/shots", "--spec", json.dumps(spec), "--out", out_in_lab]
    only = [n.strip() for n in (getattr(a, "only", None) or "").split(",") if n.strip()]
    known = [p["name"] for p in spec["pages"]]
    if [n for n in only if n not in known]:
        print(f"hyperbeam shots: no page {', '.join(n for n in only if n not in known)} in {spec['mode']} mode (pages: {', '.join(known)})", file=sys.stderr)
        return 2
    cmd += ["--only", ",".join(only)] * bool(only) + ["--jobs", str(getattr(a, "jobs", 0))] * bool(getattr(a, "jobs", None))
    cmd += ["--deadline", str(max(30, a.timeout - max(30, a.timeout // 10)))]      # the tool stops itself before the lab kills it, so it can keep what it has
    cmd += ["--zip"] * bool(a.zip) + ["--readme"] * bool(a.readme) + ["--full"] * bool(getattr(a, "full", False))
    ns = types.SimpleNamespace(action="run", dir=str(proj), name=name, why=f"shots {name} {spec['mode']}", fresh=False, timeout=a.timeout, cmd=cmd,
                               collect=out_in_lab, collect_to=dest, quiet=False)
    rc = cmd_lab(ns)
    if not dest.is_dir() or not any(dest.glob("*.png")):
        shutil.rmtree(dest, ignore_errors=True)  # nothing was taken: no empty folder left behind, `latest` stays where it was
        print(f"hyperbeam shots: the lab run failed (exit {rc}); nothing saved", file=sys.stderr)
        return rc or 1
    dest.chmod(0o700)
    if rc or not (dest / "checks.md").is_file():       # a timeout or crash: the finished pictures stay, and the missing ones are listed
        miss = (dest / "missing.txt").read_text().split() if (dest / "missing.txt").is_file() else []
        n = len([f for f in dest.glob("*.png") if not f.name.startswith(("sheet-", "readme-"))])
        print(f"\nhyperbeam shots: INCOMPLETE (exit {rc}): {n} pictures kept in {dest}" + (f"; {len(miss)} missing: {', '.join(miss)}" if miss else "; the tool did not finish, so the list of missing pages was not written"), file=sys.stderr)
        return rc or 1
    latest = dest.parent / "latest"
    try:
        if latest.is_symlink() or latest.exists():
            latest.unlink()
        latest.symlink_to(dest.name)
    except OSError:
        pass
    n = len(json.loads((dest / "checks.json").read_text())) if (dest / "checks.json").is_file() else 0
    print(f"\n{name}: {n} findings ({spec['mode']}). Folder: {dest}")
    for p in sorted(dest.glob("sheet-*.png")) + sorted(dest.glob("readme-compare*.png")):
        print(f"  {p}")
    print(f"  {dest / 'checks.md'}")
    if a.zip:
        print(f"  {dest / 'screenshots.zip'}")
    if spec["mode"] == "live":
        print("(live data: these pictures stay in that folder, never in git or the project)")
    return 0
