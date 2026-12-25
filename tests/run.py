#!/usr/bin/env python3
"""Runs tests/test_*.py, one `unittest` process per file, several at once (default: one per core, `-j N`). `--serial` = the old single `unittest discover`.
Prints each failing file's output, then one summary line. Other arguments (file names without the path, e.g. test_done.py) pick files."""
import argparse, concurrent.futures as cf, os, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def run_file(f):
    t = time.time()
    env = {**os.environ, "HB_TMUX_SOCKET": f"hbt-{os.getpid()}-{f[5:-3]}"}       # several tests kill-server: each file gets its own tmux server
    r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", str(HERE), "-p", f], capture_output=True, text=True, cwd=HERE.parent, env=env)
    return f, r.returncode, r.stdout + r.stderr, time.time() - t


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-j", type=int, default=os.cpu_count() or 4)
    ap.add_argument("--serial", action="store_true")
    ap.add_argument("files", nargs="*")
    a = ap.parse_args()
    if a.serial:
        return subprocess.call([sys.executable, "-m", "unittest", "discover", "-s", str(HERE)], cwd=HERE.parent)
    files = a.files or sorted(p.name for p in HERE.glob("test_*.py"))
    t0, bad, ran = time.time(), 0, 0
    with cf.ThreadPoolExecutor(a.j) as ex:
        for f, rc, out, secs in ex.map(run_file, files):
            ran += 1
            if rc:
                bad += 1
                print(f"=== {f} FAILED ({secs:.0f}s)\n{out}")
    print(f"{ran} files, {bad} failed, {time.time() - t0:.0f}s ({'' if bad else 'all '}ok)" if not bad else f"{ran} files, {bad} failed, {time.time() - t0:.0f}s")
    return 1 if bad else 0


sys.exit(main())
