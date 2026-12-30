# hyperbeam, part 'new': hyperbeam new. Runs in the namespace of the `hyperbeam` script (see its loader): no imports of its own.
# ---------- `hyperbeam new NAME [--cli|--web]`: a project that conforms from the first commit ----------
GITIGNORE = "node_modules/\n.venv/\n__pycache__/\n*.pyc\n.env\n.env.*\n!.env.example\nsteno-*.txt\n.hyperbeam\n"


def free_port():
    used = {m.get("port") for m in load_manifests().values() if m.get("port")}
    port = 3100
    while port in used or port_open(port):
        port += 1
    return port


def tailscale_serve_ports():
    """{https port: [backend urls]} from `tailscale serve status` (text). {} when tailscale is missing or fails."""
    try:
        r = subprocess.run(["tailscale", "serve", "status"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return {}
    return parse_serve_status(r.stdout) if r.returncode == 0 else {}


def parse_serve_status(text):
    out, port = {}, None
    for line in text.splitlines():
        m = re.match(r"https://[^\s/:]+(?::(\d+))?(?:\s|$)", line)
        if m:
            port = int(m.group(1) or 443)
            out.setdefault(port, [])
        elif port and (m := re.search(r"\bproxy\s+(\S+)", line)):
            out[port].append(m.group(1))
    return out


def listening_ports():
    """TCP ports something listens on (`ss -ltn`, any address). Empty set when ss is missing."""
    try:
        r = subprocess.run(["ss", "-ltnH"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return set()
    return parse_ss(r.stdout)


def parse_ss(text):
    out = set()
    for line in text.splitlines():
        cols = line.split()
        if len(cols) >= 4 and (m := re.search(r":(\d+)$", cols[3])):
            out.add(int(m.group(1)))
    return out


def free_share_port():
    """The next tailnet HTTPS port from 8444 up that no manifest has as share_port, that `tailscale serve` does not serve and nothing listens on."""
    used = {m.get("share_port") for m in load_manifests().values() if m.get("share_port")}
    used |= set(tailscale_serve_ports()) | listening_ports()
    port = 8444
    while port in used:
        port += 1
    return port


def share_port_notes(man):
    """One-line warnings when the manifest's share_port is served by `tailscale serve` for another backend than this project's port."""
    share, port = (man or {}).get("share_port"), (man or {}).get("port")
    backends = tailscale_serve_ports().get(share) if share else None
    if not backends:
        return []
    ports = {int(m.group(1)) for b in backends if (m := re.search(r":(\d+)(?:/|$)", b))}
    if port in ports:
        return []
    return [f"share_port {share} is served by `tailscale serve` for {', '.join(backends)}, not this project's port {port}: the phone link opens another app (pick a free share_port; `hyperbeam new` now skips used ones)"]


PYWEB_ARGS = '    r = sub.add_parser("run", help="serve the page on 127.0.0.1 (hyperbeam starts this as the service)")\n    r.add_argument("--http-port", type=int, default=PORT)\n'
PYWEB_RUN = '    elif a.cmd == "run":\n        from .web import serve\n        serve(a.http_port)\n'
PYWEB_WEB = ('"""The page and /version (stdlib http.server). Binds 127.0.0.1; share it with the phone through `tailscale serve`."""\nimport json\nfrom http.server import BaseHTTPRequestHandler, ThreadingHTTPServer\n\n'
             'from . import __version__\n\n\nclass Handler(BaseHTTPRequestHandler):\n    def do_GET(self):\n        if self.path == "/version":\n            body, kind = json.dumps({"name": "NAME", "version": __version__}).encode(), "application/json"\n'
             '        else:\n            body, kind = f"<!doctype html><meta name=viewport content=\'width=device-width\'><title>NAME</title><h1>NAME</h1><p>v{__version__}</p>".encode(), "text/html"\n'
             '        self.send_response(200)\n        self.send_header("content-type", kind)\n        self.send_header("content-length", str(len(body)))\n        self.end_headers()\n        self.wfile.write(body)\n\n    def log_message(self, *a):\n        pass\n\n\n'
             'def serve(port, host="127.0.0.1"):\n    httpd = ThreadingHTTPServer((host, port), Handler)\n    print(f"NAME {__version__}: http://{host}:{httpd.server_address[1]}", flush=True)\n    try:\n        httpd.serve_forever()\n    except KeyboardInterrupt:\n        pass\n')
PYWEB_TEST = ('import json, threading, urllib.request\nfrom http.server import ThreadingHTTPServer\n\nfrom PKG import __version__\nfrom PKG.web import Handler\n\n\n'
              'def test_version_endpoint():\n    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)\n    threading.Thread(target=httpd.serve_forever, daemon=True).start()\n'
              '    body = urllib.request.urlopen(f"http://127.0.0.1:{httpd.server_address[1]}/version").read()\n    httpd.shutdown()\n    assert json.loads(body)["version"] == __version__\n')


def new_manifest(name, kind, path, port, share_port=None):
    """The whole manifest of a new project: web kinds get the port, the service and the verbs, so dashbeam lists them and Open starts them."""
    man = f'path = "{path}"\n'
    verbs = f'\n[commands]\ntest = "uv run pytest -q"\nversion = "uv run {name} version"\nhelp = "uv run {name} help"\n'
    if kind == "cli":
        return man + verbs
    man += f'port = {port}\nshare_port = {share_port}     # tailnet HTTPS port of the phone page; dashbeam adds the tailscale serve share on first tap\n\n[[service]]\nname = "dev"\n'
    if kind == "web":
        return man + 'cmd = "npm run dev"     # server.js reads $PORT\n'
    return man + f'cmd = "uv run {name} run --http-port $HB_PORT"     # binds 127.0.0.1; the phone link is share_port, shared by dashbeam\n' + verbs


def new_github(name, path, visibility, run=subprocess.run):
    """--github private|public: create skillkraftz/NAME and push main. Without the flag (or gh not logged in) only the command is printed."""
    repo = f"skillkraftz/{name}"
    if not visibility:
        print(f"not on GitHub yet: `hyperbeam new` does it with --github private|public, or by hand: `gh repo create {repo} --private --source ~/projects/{name} --remote origin --push`")
        return False
    if run(["gh", "auth", "status"], capture_output=True).returncode != 0:
        print(f"gh is not logged in: run `gh auth login`, then `gh repo create {repo} --{visibility} --source ~/projects/{name} --remote origin --push`")
        return False
    r = run(["gh", "repo", "create", repo, f"--{visibility}"], capture_output=True, text=True)
    if r.returncode != 0:
        print(f"gh repo create failed: {(r.stderr or r.stdout).strip()[:200]}")
        return False
    run(["git", "remote", "add", "origin", f"git@github-skillkraftz:{repo}.git"], cwd=path, capture_output=True)       # the ssh alias the other projects use
    p = run(["git", "push", "-q", "-u", "origin", "main"], cwd=path, capture_output=True, text=True)
    print(f"github.com/{repo} ({visibility}) created" + (", main pushed" if p.returncode == 0 else f"; push failed: {p.stderr.strip()[:120]}"))
    return p.returncode == 0


def new_files(name, kind, about, port, share_port=None):
    pkg = re.sub(r"[^A-Za-z0-9]", "_", name).lower()
    today = time.strftime("%Y-%m-%d")
    f = {".gitignore": GITIGNORE}
    py = kind in ("cli", "pyweb")
    cmds = {"cli": ("uv sync", f"uv run {name} ...", "uv run pytest -q"), "pyweb": ("uv sync", f"uv run {name} run --http-port {port}", "uv run pytest -q"),
            "web": ("npm install", "npm run dev", "npm test")}[kind]
    f["README.md"] = (f"# {name}\n\n{about}\n\n## Why\n(What problem does this solve, for whom? Two sentences.)\n\n## Using it\n"
                      f"- `hyperbeam {name} install` ({cmds[0]}), `hyperbeam {name} update`, `hyperbeam {name} version`, `hyperbeam {name} help`, `hyperbeam {name} test` (runs in the lab).\n"
                      + (f"- `{name} help` lists what it can do (after `hyperbeam {name} install`).\n" if py else f"- `npm run dev` serves it on port {port}; `/version` answers its version.\n")
                      + (f"- `uv run {name} run --http-port {port}` serves the page on 127.0.0.1 (hyperbeam starts it as the project's service); `/version` answers its version.\n" if kind == "pyweb" else "")
                      + (f"- Phone: dashbeam's Projects tab links to https://<this machine>.ts.net:{share_port}; on the first tap dashbeam runs `tailscale serve --bg --https={share_port} http://127.0.0.1:{port}` (the manifest's `share_port`).\n" if share_port else "")
                      + "\n## Status\nPrototype. Decisions are in docs/decisions/ (docs/DECISIONS.md is the index).\n")
    f["CLAUDE.md"] = (f"# {name}\n\n@.hyperbeam/RULES.md\n\n{about}\n\n## How it works now\n- Setup: `hyperbeam {name} install`. Run: {cmds[1]}. Test: `hyperbeam {name} test` (in the lab).\n"
                      f"- Version, update and help are built in from the first commit: `hyperbeam {name} version|update|help`"
                      + (f" and `{name} version|update|install|help` itself.\n" if py else "; the app answers `/version`.\n") + "\n## Exceptions to hyperbeam rules\n(none)\n")
    f["docs/DECISIONS.md"] = "# Design decisions\n\nGenerated by `hyperbeam tool decisions index` from the records in `docs/decisions/`; never edit this file by hand.\n"
    f[f"docs/decisions/{today}-created.md"] = (f"---\nid: {today}-created\nstatus: implemented\nprs: []\ntopic: setup\n---\n# Created with `hyperbeam new --{kind}`\n\n- **Decision:** start from the standard skeleton: version, help, update and install are built in from the first commit.\n"
                              "- **Why:** prototypes that become projects need them, and adding them later never happens.\n- **Rejected:** a blank folder.\n")
    if py:
        f["pyproject.toml"] = (f'[project]\nname = "{name}"\nversion = "0.1.0"\ndescription = "{about}"\nrequires-python = ">=3.11"\ndependencies = []\n\n[project.scripts]\n{name} = "{pkg}.cli:main"\n\n'
                               f'[build-system]\nrequires = ["hatchling"]\nbuild-backend = "hatchling.build"\n\n[tool.hatch.build.targets.wheel]\npackages = ["src/{pkg}"]\n\n[dependency-groups]\ndev = ["pytest"]\n')
        f[f"src/{pkg}/__init__.py"] = f'try:\n    from importlib.metadata import version as _v\n    __version__ = _v("{name}")\nexcept Exception:\n    __version__ = "0.1.0"\n'
        f[f"src/{pkg}/cli.py"] = (f'"""{name}: {about}"""\nimport argparse, subprocess, sys\nfrom pathlib import Path\n\nfrom . import __version__\n\nREPO = Path(__file__).resolve().parents[2]\n\n\n'
                                  'def install():\n    return subprocess.call(["uv", "tool", "install", "--editable", str(REPO), "--force"])\n\n\n'
                                  'def update():\n    rc = subprocess.call(["git", "-C", str(REPO), "pull", "--ff-only"])\n    return rc or install()\n\n\n'
                                  'def main(argv=None):\n    ap = argparse.ArgumentParser(prog="' + name + '", description=__doc__)\n    ap.add_argument("--version", action="version", version=__version__)\n'
                                  '    sub = ap.add_subparsers(dest="cmd")\n    sub.add_parser("version", help="print the version")\n    sub.add_parser("update", help="pull the latest and reinstall")\n    sub.add_parser("install", help="install the command")\n'
                                  '    sub.add_parser("help", help="this list")\n' + (PYWEB_ARGS.replace("PORT", str(port)) if kind == "pyweb" else "") + '    a = ap.parse_args(argv)\n    if a.cmd == "version":\n        print(__version__)\n    elif a.cmd == "update":\n        return update()\n'
                                  '    elif a.cmd == "install":\n        return install()\n' + (PYWEB_RUN if kind == "pyweb" else "") + '    else:\n        ap.print_help()\n    return 0\n\n\nif __name__ == "__main__":\n    sys.exit(main())\n')
        f["tests/test_cli.py"] = f'from {pkg}.cli import main\nfrom {pkg} import __version__\n\n\ndef test_version(capsys):\n    assert main(["version"]) == 0\n    assert __version__ in capsys.readouterr().out\n\n\ndef test_help(capsys):\n    assert main(["help"]) == 0\n    assert "update" in capsys.readouterr().out\n'
    if kind == "pyweb":
        f[f"src/{pkg}/web.py"] = PYWEB_WEB.replace("NAME", name)
        f["tests/test_web.py"] = PYWEB_TEST.replace("PKG", pkg)
    if kind == "web":
        f["package.json"] = json.dumps({"name": name, "version": "0.1.0", "description": about, "main": "server.js", "scripts": {
            "dev": "node server.js", "test": "node --test", "version": "node -p \"require('./package.json').version\"", "update": "git pull --ff-only && npm install",
            "install-deps": "npm install", "help": "node server.js --help"}}, indent=2) + "\n"
        f["server.js"] = ('const http = require("http");\nconst { version } = require("./package.json");\n\nfunction handler(req, res) {\n  if (req.url === "/version") {\n    res.setHeader("content-type", "application/json");\n'
                          '    return res.end(JSON.stringify({ name: "' + name + '", version }));\n  }\n  res.setHeader("content-type", "text/html");\n  res.end("<h1>' + name + '</h1><p>v" + version + "</p>");\n}\n\n'
                          'const server = http.createServer(handler);\nmodule.exports = { server };\n\nif (require.main === module) {\n  if (process.argv.includes("--version")) { console.log(version); process.exit(0); }\n'
                          '  if (process.argv.includes("--help")) {\n    console.log("' + name + ': ' + about.replace('"', "'") + '\\nnpm run dev      serve on $PORT (default ' + str(port) + ')\\nnpm test         run the tests\\nnpm run version  print the version\\nnpm run update   pull and install\\n/version         the running version as JSON");\n    process.exit(0);\n  }\n'
                          '  const port = Number(process.env.PORT || ' + str(port) + ');\n  server.listen(port, process.env.HOST || "0.0.0.0", () => console.log("' + name + ' on " + port));\n}\n')
        f["test/server.test.js"] = ('const test = require("node:test");\nconst assert = require("node:assert");\nconst { server } = require("../server.js");\nconst { version } = require("../package.json");\n\n'
                                    'test("/version answers the package version", async () => {\n  await new Promise((r) => server.listen(0, "127.0.0.1", r));\n  const res = await fetch("http://127.0.0.1:" + server.address().port + "/version");\n'
                                    '  const body = await res.json();\n  server.close();\n  assert.strictEqual(body.version, version);\n});\n')
    return f


def cmd_new(a):
    """`hyperbeam new`; with --json the progress text goes to stderr and stdout gets one JSON object (name, path, port, share_port, repo_url or gh_command)."""
    if not getattr(a, "json", False):
        return _cmd_new(a)
    import contextlib
    with contextlib.redirect_stdout(sys.stderr):
        rc = _cmd_new(a)
    man = load_manifests().get(a.name, {})
    path = ROOT / a.name
    slug = github_slug(path)
    print(json.dumps({"name": a.name, "path": str(path), "port": man.get("port"), "share_port": man.get("share_port"),
                      "repo_url": f"https://github.com/{slug}" if slug else None,
                      "gh_command": None if slug else f"gh repo create skillkraftz/{a.name} --private --source ~/projects/{a.name} --remote origin --push"}))
    return rc


def _cmd_new(a):
    name = a.name
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", name):
        sys.exit("hyperbeam new: the name is lowercase letters, digits, - and _")
    path = ROOT / name
    if path.exists() or (MANIFESTS / f"{name}.toml").exists():
        sys.exit(f"hyperbeam new: {name} already exists ({home_rel(path)})")
    kind = "web" if a.web else "pyweb" if getattr(a, "py_web", False) else "cli"
    about = a.about or "(one line: what it is)"
    port = free_port() if kind != "cli" else None
    share_port = free_share_port() if kind != "cli" else None
    for rel, text in new_files(name, kind, about, port, share_port).items():
        f = path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    for cmd in (["git", "init", "-q", "-b", "main"], ["git", "add", "-A"]):
        subprocess.run(cmd, cwd=path, check=True, capture_output=True)
    ensure_link(name, path)
    trust_folder(path)
    subprocess.run(["git", "-c", "user.name=" + (git_out(path, "config", "user.name") or "hyperbeam"), "-c", "user.email=" + (git_out(path, "config", "user.email") or "noreply@hyperbeam.invalid"),
                    "commit", "-q", "-m", f"Initial commit (hyperbeam new --{kind}): version, help, update and install built in"], cwd=path, check=True, capture_output=True)
    MANIFESTS.mkdir(parents=True, exist_ok=True)
    (MANIFESTS / f"{name}.toml").write_text(new_manifest(name, kind, home_rel(path), port, share_port))
    print(f"created {home_rel(path)} ({kind}): README, CLAUDE.md, docs/decisions/, manifest, a first commit; `hyperbeam {name} version|help|update|install|test` all work")
    if port:
        print(f"port {port}: dashbeam lists it under Projects as soon as it runs; phone link: share_port {share_port} (dashbeam adds `tailscale serve --bg --https={share_port} http://127.0.0.1:{port}` on first tap)")
    new_github(name, path, getattr(a, "github", None))
    if MANIFESTS == HERE / "projects" and (HERE / ".git").exists():      # manifests are committed straight to hyperbeam's main
        subprocess.run(["git", "-C", str(HERE), "add", str(MANIFESTS / f"{name}.toml")], capture_output=True)
        c = subprocess.run(["git", "-C", str(HERE), "commit", "-q", "-m", f"Add {name} manifest", "--", str(MANIFESTS / f"{name}.toml")], capture_output=True, text=True)
        if c.returncode == 0:
            push = subprocess.run(["git", "-C", str(HERE), "push", "-q", "origin", "main"], capture_output=True, text=True, timeout=60)
            print("manifest committed to hyperbeam's main" + ("" if push.returncode == 0 else f" (push failed: {push.stderr.strip()[:80]}: push it yourself)"))
    install_shims()
    if not a.no_open:
        try:
            open_project(name, path, load_manifests().get(name), ask_tty, print)
            touch_opened(name)
            print(f"opened: select {name} in the sidebar, or `hyperbeam {name}`")
        except Exception as e:
            print(f"(not opened: {e})")
    return 0


def cmd_right(_):
    """The right side of the sidebar: record this terminal's tty, so the menu can switch-client exactly this client, then become `tmux attach`."""
    ensure_menu()
    source_conf()
    sidebar_update(tty=os.ttyname(0), right_pid=os.getpid())
    tmux("select-window", "-t", f"={MENU}:home", check=False)
    os.execvp("tmux", ["tmux", "attach", "-t", f"={MENU}"])


def cmd_home(a):
    """M-h: this client goes to the hyperbeam session (the sidebar's right side to `home`, anything else to the menu window)."""
    tmux("switch-client", "-c", a.client, "-t", home_target(a.client))


def show_session(sess):
    """Show a session. Sidebar menu: switch the sidebar's right client. Otherwise switch the client that is looking at the menu session
    (switch mode, and over SSH), or in window mode at the laptop open a new kitty window. Returns what it did."""
    if os.environ.get("HB_SIDEBAR"):
        c = sidebar_client()
        if not c:                                           # the right split was closed: open it again in this window
            kitten_sidebar("launch", "--location=vsplit", "--title", "main", "hyperbeam", "_right", check=False)
            for _ in range(20):
                time.sleep(0.25)
                c = sidebar_client()
                if c:
                    break
        if not c:
            raise RuntimeError("the sidebar's main area is not attached (close this window and press the hotkey again)")
        tmux("switch-client", "-c", c, "-t", home_target(c) if sess == MENU else f"={sess}")
        return "switched the main area"
    pid = menu_client("client_pid")
    if not pid:
        raise RuntimeError("no client is attached to the menu session")
    if open_mode() == "window" and not client_is_remote(pid):
        spawn_kitty(sess)
        return "new kitty window"
    c = menu_client()
    tmux("switch-client", "-c", c, "-t", home_target(c) if sess == MENU else f"={sess}")
    return "switched"


def source_conf():
    """Load hyperbeam.conf into the running tmux server (tmux.conf also sources it at server start)."""
    tmux("source-file", "-q", str(HERE / "hyperbeam.conf"), check=False)


def stack():
    """The session stack: the menu, then hyperbeam's project sessions in the order they were created."""
    fmt = "#{session_created}\t#{session_name}\t#{@hb}"
    rows = sorted(l.split("\t") for l in tmux("list-sessions", "-F", fmt, check=False).stdout.splitlines())
    names = [r[1] for r in rows if len(r) == 3 and r[2] == "1" and r[1] != MENU]
    return ([MENU] if session_exists(MENU) else []) + names


def client_is_remote(pid):
    """Is the tmux client with this pid on an SSH/mosh connection? Looks at its environment and its ancestors."""
    try:
        env = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
        if any(e.startswith((b"SSH_CONNECTION=", b"SSH_TTY=")) for e in env):
            return True
    except OSError:
        pass
    p = int(pid)
    for _ in range(40):
        try:
            stat = Path(f"/proc/{p}/stat").read_text()
        except OSError:
            break
        comm = stat[stat.index("(") + 1:stat.rindex(")")]
        if comm.startswith(("sshd", "mosh-server", "tailscaled")):
            return True
        p = int(stat[stat.rindex(")") + 2:].split()[1])
        if p <= 1:
            break
    return False


def wl_copy(text):
    """Put text on the Wayland clipboard. A tmux server that was started over SSH has no WAYLAND_DISPLAY: use the socket."""
    env = dict(os.environ)
    rt = env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    if not env.get("WAYLAND_DISPLAY"):
        socks = sorted(Path(rt).glob("wayland-[0-9]*"))
        socks = [x for x in socks if not x.name.endswith(".lock")]
        if not socks:
            raise RuntimeError("no Wayland display")
        env["WAYLAND_DISPLAY"] = socks[0].name
    subprocess.run(["wl-copy"], input=text.encode(), env=env, stdin=None, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, timeout=5, check=True)


def tmux_msg(client, msg):
    tmux("display-message", "-c", client, msg, check=False)


def cmd_stack(a):
    names = stack()
    if len(names) < 2:
        return tmux_msg(a.client, "stack: only one session")
    step = 1 if a.direction == "next" else -1
    i = (names.index(a.session) + step) % len(names) if a.session in names else (0 if step > 0 else -1)
    tmux("switch-client", "-c", a.client, "-t", home_target(a.client) if names[i] == MENU else f"={names[i]}")
    tmux_msg(a.client, f"stack {names.index(names[i]) + 1}/{len(names)}: {names[i]}")


CLAUDE_DIR = Path(os.environ.get("HB_CLAUDE_DIR") or Path.home() / ".claude")      # HB_CLAUDE_DIR: tests


def claude_session_file(pane):
    """The conversation file (~/.claude/projects/<cwd>/<session id>.jsonl) of the Claude running in tmux pane `pane`, or None if the pane is not
    running claude. Claude Code writes ~/.claude/sessions/<pid>.json (pid, sessionId, cwd, and `tmux: <session>:<window>.<pane id>`) for every
    interactive session: that names the exact session. Fallback: the newest .jsonl of the pane's cwd."""
    cmd, cwd = (tmux("display-message", "-p", "-t", pane, "#{pane_current_command}\t#{pane_current_path}", check=False).stdout.strip("\n").split("\t") + ["", ""])[:2]
    if cmd != "claude":
        return None
    best = None
    for f in (CLAUDE_DIR / "sessions").glob("*.json"):
        try:
            d = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if str(d.get("tmux", "")).endswith(f".{pane}") and Path(f"/proc/{d.get('pid')}").exists() and (best is None or int(d.get("startedAt", 0)) > int(best.get("startedAt", 0))):
            best = d
    if best and best.get("sessionId"):
        proj = CLAUDE_DIR / "projects" / re.sub(r"[^A-Za-z0-9]", "-", best.get("cwd") or cwd)
        if (proj / f"{best['sessionId']}.jsonl").is_file():
            return proj / f"{best['sessionId']}.jsonl"
    files = sorted((CLAUDE_DIR / "projects" / re.sub(r"[^A-Za-z0-9]", "-", cwd)).glob("*.jsonl"), key=lambda x: x.stat().st_mtime)
    return files[-1] if files else None


def tool_summary(b):
    """One line for a tool call: the tool and its main argument."""
    i = b.get("input") or {}
    arg = next((str(i[k]) for k in ("command", "file_path", "path", "pattern", "url", "query", "description", "prompt", "skill") if i.get(k)), "")
    return f"  [{b.get('name', 'tool')}] " + clip(" ".join(arg.split()), 110)


def transcript_text(f):
    """A Claude Code conversation file as plain text: your messages and Claude's replies; tool calls as one-line summaries; no thinking, no tool
    output, no system reminders. Returns (text, number of lines)."""
    out = []
    for line in Path(f).read_text(errors="replace").splitlines():
        try:
            o = json.loads(line)
        except ValueError:
            continue
        if o.get("type") not in ("user", "assistant") or o.get("isSidechain") or o.get("isMeta"):
            continue
        c = (o.get("message") or {}).get("content")
        blocks = [{"type": "text", "text": c}] if isinstance(c, str) else (c or [])
        who = "You" if o["type"] == "user" else "Claude"
        parts = []
        for b in blocks:
            if b.get("type") == "text":
                t = re.sub(r"<system-reminder>.*?</system-reminder>", "", b.get("text", ""), flags=re.S).strip()
                if t and not t.startswith(("<command-", "<local-command", "Caveat:")):
                    parts.append(t)
            elif b.get("type") == "tool_use":
                parts.append(tool_summary(b))
        if parts:
            out += [f"### {who}", *parts, ""]
    text = "\n".join(out).rstrip() + "\n" if out else ""
    return text, len(text.splitlines())


def cmd_copy_pane(a):
    """M-y: a Claude pane: the whole conversation from Claude's session file (Claude redraws its screen, so tmux's scrollback doesn't hold it);
    any other pane: the whole scrollback, trailing blank lines trimmed. Local client: clipboard. Remote: a file in the outbox."""
    text = ""
    f = claude_session_file(a.pane)
    if f:
        try:
            text, n = transcript_text(f)
        except OSError:
            text = ""
    if not text:
        out = tmux("capture-pane", "-p", "-J", "-S", "-", "-E", "-", "-t", a.pane, check=False).stdout
        lines = [l.rstrip() for l in out.splitlines()]
        while lines and not lines[-1]:
            lines.pop()
        text = "\n".join(lines) + "\n"
        n = len(lines)
    if not client_is_remote(a.client_pid):
        try:
            wl_copy(text)
            return tmux_msg(a.client, f"copied {n} lines")
        except (RuntimeError, OSError, subprocess.SubprocessError) as e:
            why = f"clipboard failed ({e}); "
    else:
        why = ""
    d = STATE_DIR / "outbox"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{a.session}-{time.strftime('%Y%m%d-%H%M%S')}.txt"
    f.write_text(text)
    f.chmod(0o600)
    tmux_msg(a.client, f"{why}saved {n} lines: {home_rel(f)}")


