import importlib.machinery, importlib.util, json, tempfile, threading, unittest, zipfile
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
loader = importlib.machinery.SourceFileLoader("shots", str(HERE / "shots"))
spec = importlib.util.spec_from_loader("shots", loader)
shots = importlib.util.module_from_spec(spec)
loader.exec_module(shots)

PAGES = [{"name": "overflow", "path": "/overflow.html"}, {"name": "tiny", "path": "/tiny.html"}, {"name": "clean", "path": "/clean.html"}, {"name": "noviewport", "path": "/noviewport.html"},
         {"name": "badaction", "path": "/clean.html", "actions": ["click:#nope"]},
         {"name": "modal", "path": "/modal.html"}, {"name": "clamped", "path": "/clamped.html"}, {"name": "unclamped", "path": "/unclamped.html"},
         {"name": "sticky", "path": "/sticky.html"}, {"name": "quiet", "path": "/quiet.html"}, {"name": "quiet-expected", "path": "/quiet.html", "expect_errors": True}, {"name": "fixedcover", "path": "/fixedcover.html"}]


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


class Browser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(HERE / "fixtures")))
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.out = Path(tempfile.mkdtemp())
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            cls.findings, cls.shots = shots.shoot(pw, f"http://127.0.0.1:{cls.srv.server_address[1]}/", PAGES, cls.out)

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def kinds(self, page, size):
        return {f["kind"] for f in self.findings if f["page"] == page and f["size"] == size}

    def test_overflowing_page_is_flagged_on_the_phone_only(self):
        self.assertIn("h-overflow", self.kinds("overflow", "phone-390"))
        self.assertIn("off-screen", self.kinds("overflow", "phone-390"))
        self.assertNotIn("h-overflow", self.kinds("overflow", "desktop"))

    def test_overlapping_text_images_and_console_errors(self):
        k = self.kinds("overflow", "desktop")
        self.assertIn("overlap", k)
        self.assertIn("image", k)
        self.assertIn("console-error", k)

    def test_links_in_text_and_images_sized_by_css_are_not_findings(self):
        for size in ("phone-390", "desktop"):
            self.assertNotIn("tap-target", self.kinds("quiet", size))
            self.assertNotIn("image", self.kinds("quiet", size))

    def test_expect_errors_hides_console_errors_of_that_page_only(self):
        self.assertIn("console-error", self.kinds("quiet", "desktop"))        # the 404 of the fetch
        self.assertNotIn("console-error", self.kinds("quiet-expected", "desktop"))

    def test_text_behind_a_modal_dialog_and_screen_reader_text_is_not_an_overlap(self):
        self.assertNotIn("overlap", self.kinds("modal", "phone-390"))
        self.assertNotIn("overlap", self.kinds("modal", "desktop"))
        self.assertNotIn("small-text", self.kinds("modal", "phone-390"))

    def test_text_clipped_by_line_clamp_or_overflow_is_not_an_overlap(self):
        self.assertNotIn("overlap", self.kinds("clamped", "phone-390"))
        self.assertNotIn("overlap", self.kinds("clamped", "desktop"))
        self.assertIn("overlap", self.kinds("unclamped", "desktop"))   # the same page without the clipping still overlaps

    def test_fixed_and_sticky_layers_over_text_are_not_an_overlap_but_covering_a_button_is(self):
        self.assertNotIn("overlap", self.kinds("sticky", "desktop"))
        self.assertNotIn("overlap", self.kinds("sticky", "phone-390"))
        self.assertIn("overlap", self.kinds("fixedcover", "desktop"))
        self.assertIn("overlap", self.kinds("fixedcover", "phone-390"))
        whys = [f["why"] for f in self.findings if f["page"] == "fixedcover"]
        self.assertTrue(any("bubble" in w for w in whys))
        self.assertFalse(any("reachable" in w for w in whys))     # covered at first, but scrolling it to the middle of the screen frees it
        self.assertFalse(any("undermenu" in w for w in whys))     # an open menu (role=menu) over a button is not reported

    def test_tiny_button_and_small_text(self):
        f = [x for x in self.findings if x["page"] == "tiny"]
        self.assertTrue(any(x["kind"] == "tap-target" and x["size"] == "phone-390" and "#tiny" in x["selector"] for x in f), f)
        self.assertFalse(any(x["kind"] == "tap-target" and x["size"] == "desktop" for x in f))
        self.assertTrue(any(x["kind"] == "small-text" and "#small" in x["selector"] for x in f), f)

    def test_missing_viewport_meta_is_flagged_on_the_phone(self):
        self.assertIn("viewport-meta", self.kinds("noviewport", "phone-390"))
        self.assertNotIn("viewport-meta", self.kinds("clean", "phone-390"))

    def test_failed_action_is_a_finding_and_still_shot(self):
        self.assertIn("action-failed", self.kinds("badaction", "phone-390"))
        self.assertIn(("badaction", "phone-390"), self.shots)

    def test_clean_page_has_no_findings(self):
        self.assertEqual([x for x in self.findings if x["page"] == "clean"], [])

    def test_pictures_have_the_right_size(self):
        from PIL import Image
        self.assertEqual(Image.open(self.shots[("clean", "phone-390")]).width, 390 * 3)
        self.assertEqual(Image.open(self.shots[("clean", "phone-360")]).width, 360 * 3)
        self.assertEqual(Image.open(self.shots[("clean", "desktop")]).width, 1280)

    def test_sheets_checks_md_and_zip(self):
        from PIL import Image
        made = shots.make_sheets(self.shots, self.findings, PAGES, self.out)
        self.assertEqual({p.name for p in made}, {"sheet-phone-390.png", "sheet-phone-360.png", "sheet-desktop.png"})
        for p in made:
            self.assertLessEqual(max(Image.open(p).size), 2000)
        (self.out / "checks.md").write_text(shots.checks_md("fx", self.findings, PAGES))
        names = zipfile.ZipFile(shots.make_zip(self.out)).namelist()
        self.assertIn("checks.md", names)
        self.assertIn("clean-phone-390.png", names)
        self.assertIn("clean-phone-360.png", names)
        self.assertNotIn("checks.json", names)
        md = (self.out / "checks.md").read_text()
        self.assertIn("overflow", md)
        self.assertIn("### phone-390:", md)           # findings grouped per width
        self.assertIn("### phone-360:", md)

    def test_widths_can_be_one(self):
        self.assertEqual(list(shots.sizes((360,))), ["phone-360", "desktop"])
        self.assertEqual(list(shots.sizes()), ["phone-390", "phone-360", "desktop"])


class Actions(unittest.TestCase):
    """Each manifest action changes the state that is captured; pictures are the viewport unless full."""
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(HERE / "fixtures")))
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}/"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def run_pages(self, pages, full=False):
        from playwright.sync_api import sync_playwright
        out = Path(tempfile.mkdtemp())
        with sync_playwright() as pw:
            return shots.shoot(pw, self.base, pages, out, (390,), full)

    def px(self, path, y):
        from PIL import Image
        return Image.open(path).convert("RGB").getpixel((5, y))

    def test_actions_run_in_order_and_change_the_picture(self):
        pg = lambda n, acts: {"name": n, "path": "/actions.html", "actions": acts}
        pages = [pg("plain", []), pg("clicked", ["click:#b"]), pg("js", ["js:document.body.style.background='rgb(255,0,0)'"]),
                 pg("scrolled", ["js:document.body.style.background='linear-gradient(#fff 0 1000px, rgb(0,0,255) 1000px)'", "scroll:1000"]),
                 pg("mocked", ["mock:voice", "js:fetch('/api/voice').then(r=>r.json()).then(j=>{document.getElementById('s').textContent=JSON.stringify(j)})", "wait:300"]),
                 pg("order", ["js:window.x=1", "js:document.getElementById('s').textContent='x'+window.x"])]
        findings, sh = self.run_pages(pages)
        self.assertEqual([f for f in findings if f["kind"] in ("action-failed", "page-failed")], [])
        from PIL import Image, ImageChops
        def differs(a, b):
            return ImageChops.difference(Image.open(sh[(a, "phone-390")]).convert("RGB"), Image.open(sh[(b, "phone-390")]).convert("RGB")).getbbox() is not None
        self.assertTrue(differs("plain", "clicked"))
        self.assertEqual(self.px(sh[("js", "phone-390")], 2000), (255, 0, 0))
        self.assertEqual(self.px(sh[("scrolled", "phone-390")], 30), (0, 0, 255))        # scrolled 1000px: the blue part is at the top
        self.assertEqual(self.px(sh[("plain", "phone-390")], 30), (255, 255, 255))
        self.assertTrue(differs("plain", "mocked"))
        self.assertTrue(differs("plain", "order"))

    def test_waitfor_and_software_webgl(self):
        """`waitfor:SEL` waits for an element; the browser has software WebGL, so a canvas page is drawn (blue), not blank."""
        findings, sh = self.run_pages([{"name": "gl", "path": "/webgl.html", "actions": ["waitfor:#c"]},
                                       {"name": "glwait", "path": "/webgl.html", "actions": ["waitfor:#nothere"]}])
        self.assertEqual({f["page"] for f in findings if f["kind"] == "action-failed"}, {"glwait"})
        from PIL import Image
        im = Image.open(sh[("gl", "phone-390")]).convert("RGB")
        self.assertEqual(im.getpixel((200, 150 * 3)), (0, 0, 255))

    def test_pictures_are_the_viewport_unless_full(self):
        from PIL import Image
        _, sh = self.run_pages([{"name": "p", "path": "/actions.html"}])
        self.assertEqual(Image.open(sh[("p", "phone-390")]).size, (390 * 3, 844 * 3))
        self.assertEqual(Image.open(sh[("p", "desktop")]).size, (1280, 800))
        _, sh = self.run_pages([{"name": "p", "path": "/actions.html"}], full=True)
        self.assertGreater(Image.open(sh[("p", "phone-390")]).height, 844 * 3)

    def test_unknown_action_names_the_page(self):
        for bad in ("zoom:3", "mock:nope"):
            with self.assertRaises(ValueError) as c:
                shots.check_actions([{"name": "okpage", "path": "/"}, {"name": "badpage", "path": "/", "actions": ["wait:1", bad]}])
            self.assertIn("badpage", str(c.exception))
            self.assertIn(bad, str(c.exception))
        import subprocess, sys
        r = subprocess.run([sys.executable, str(HERE / "shots"), "--spec", json.dumps({"project": "x", "base": self.base, "pages": [{"name": "badpage", "path": "/", "actions": ["zoom:3"]}]}),
                            "--out", tempfile.mkdtemp()], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("badpage", r.stderr)


class Layout(unittest.TestCase):
    def test_many_tall_tiles_split_into_sheets_under_the_limit(self):
        from PIL import Image
        tiles = [Image.new("RGB", (280, 926), "white") for _ in range(30)]
        sheets = shots.pack(tiles)
        self.assertGreater(len(sheets), 1)
        for s in sheets:
            self.assertLessEqual(max(s.size), 2000)
        self.assertEqual(sum(1 for _ in tiles), 30)

    def test_tile_is_cut_and_labelled(self):
        from PIL import Image
        d = Path(tempfile.mkdtemp())
        Image.new("RGB", (384, 5000), "red").save(d / "tall.png")
        t = shots.tile(d / "tall.png", "x", 280, 900)
        self.assertEqual(t.size, (280, 900 + shots.LABEL_H))

    def test_readme_images_listing_and_matching(self):
        from PIL import Image
        d = Path(tempfile.mkdtemp())
        (d / "docs/img").mkdir(parents=True)
        for n in ("proj-inbox-390.png", "calendar.png", "gone.png"):
            if n != "gone.png":
                Image.new("RGB", (390, 800), "blue").save(d / "docs/img" / n)
        (d / "README.md").write_text("# x\n![a](docs/img/proj-inbox-390.png) ![b](./docs/img/calendar.png)\n<img src=\"docs/img/proj-inbox-390.png\">\n"
                                     "![c](docs/img/gone.png) ![web](https://example.com/x.png)\n")
        imgs = shots.readme_images(d)
        self.assertEqual(imgs, ["docs/img/proj-inbox-390.png", "docs/img/calendar.png"])
        pages = [{"name": "inbox", "path": "/"}, {"name": "month", "path": "/m"}]
        self.assertEqual(shots.match_page(imgs[0], pages, {}), "inbox")
        self.assertIsNone(shots.match_page(imgs[1], pages, {}))
        self.assertEqual(shots.match_page(imgs[1], pages, {"docs/img/calendar.png": "month"}), "month")

    def test_compare_sheet(self):
        from PIL import Image
        d = Path(tempfile.mkdtemp())
        (d / "docs").mkdir()
        Image.new("RGB", (390, 800), "blue").save(d / "docs/inbox.png")
        (d / "README.md").write_text("![a](docs/inbox.png)\n")
        fresh = d / "inbox-phone.png"
        Image.new("RGB", (1152, 2400), "green").save(fresh)
        made, listing = shots.make_compare(d, [{"name": "inbox", "path": "/"}], {}, {("inbox", "phone-390"): fresh}, d)
        self.assertEqual(listing, [("docs/inbox.png", "inbox")])
        _, l2 = shots.make_compare(d, [{"name": "inbox", "path": "/"}], {"docs/old.png": "inbox"}, {("inbox", "phone-390"): fresh}, d)
        self.assertIn("MISSING", l2[-1][1])
        self.assertLessEqual(max(Image.open(made[0]).size), 2000)


class Cleanup(unittest.TestCase):
    """The tool clears only sibling folders it made itself (they hold shots.MARKER), and refuses an --out that is somebody else's non-empty folder."""
    def run_main(self, out):
        spec = json.dumps({"project": "t", "base": "http://127.0.0.1:9", "pages": []})
        return shots.main(["--spec", spec, "--out", str(out)])

    def test_only_old_marked_unlocked_siblings_are_removed(self):
        import os, time, fcntl
        parent = Path(tempfile.mkdtemp())
        old = time.time() - 3 * 3600
        for n in ("old-run", "recent-run", "busy-run"):
            (parent / n).mkdir(); (parent / n / shots.MARKER).write_text("x"); (parent / n / "a.png").write_bytes(b"x")
        os.utime(parent / "old-run", (old, old)); os.utime(parent / "busy-run", (old, old))
        busy = open(parent / "busy-run" / shots.LOCK, "w"); fcntl.flock(busy, fcntl.LOCK_EX)
        (parent / "projects").mkdir(); (parent / "projects" / "keep.txt").write_text("mine")
        self.run_main(parent / "new-run")
        self.assertFalse((parent / "old-run").exists())
        self.assertTrue((parent / "recent-run" / "a.png").exists())      # too young
        self.assertTrue((parent / "busy-run" / "a.png").exists())        # in use
        busy.close()
        self.assertEqual((parent / "projects" / "keep.txt").read_text(), "mine")
        self.assertTrue((parent / "new-run" / shots.MARKER).is_file())

    def test_two_runs_at_once_both_succeed(self):
        parent = Path(tempfile.mkdtemp())
        import concurrent.futures as cf
        with cf.ThreadPoolExecutor(2) as ex:
            rcs = [f.result() for f in [ex.submit(self.run_main, parent / n) for n in ("a", "b")]]
        self.assertEqual(rcs, [0, 0])
        for n in ("a", "b"):
            self.assertTrue((parent / n / "checks.md").is_file())

    def test_a_shared_parent_as_out_is_refused_and_untouched(self):
        parent = Path(tempfile.mkdtemp())
        (parent / "projects").mkdir(); (parent / "projects" / "keep.txt").write_text("mine")
        with self.assertRaises(SystemExit):
            self.run_main(parent)
        self.assertEqual((parent / "projects" / "keep.txt").read_text(), "mine")
        self.assertFalse((parent / shots.MARKER).exists())


class Demo(unittest.TestCase):
    def test_demo_command_gets_a_free_port(self):
        p, base = shots.start_demo("exec python3 -m http.server $PORT --bind 127.0.0.1", 20)
        try:
            self.assertTrue(base.startswith("http://127.0.0.1:"))
        finally:
            shots.stop_demo(p)

    def test_demo_that_never_listens_times_out(self):
        with self.assertRaises(RuntimeError):
            shots.start_demo("sleep 30", 1)


class Partial(unittest.TestCase):
    """--only, parallel processes, and a run that stops early keeps what it took."""
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(HERE / "fixtures")))
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}/"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def run_main(self, pages, *extra):
        out = Path(tempfile.mkdtemp()) / "run"
        spec = json.dumps({"project": "t", "base": self.base, "pages": pages, "phone_widths": [390]})
        rc = shots.main(["--spec", spec, "--out", str(out), *extra])
        return rc, out

    def names(self, out):
        return sorted(p.name for p in out.glob("*.png") if not p.name.startswith("sheet-"))

    def test_only_takes_the_named_pages(self):
        rc, out = self.run_main(PAGES[:4], "--only", "tiny,clean")
        self.assertEqual(rc, 0)
        self.assertEqual(self.names(out), ["clean-desktop.png", "clean-phone-390.png", "tiny-desktop.png", "tiny-phone-390.png"])
        self.assertNotIn("overflow", (out / "checks.md").read_text())

    def test_only_with_an_unknown_page_names_it_and_the_known_ones(self):
        with self.assertRaises(SystemExit) as c:
            self.run_main(PAGES[:2], "--only", "tiny,nope")
        self.assertIn("no page nope", str(c.exception))
        self.assertIn("overflow", str(c.exception))

    def test_parallel_processes_give_every_picture_and_the_same_findings_as_one(self):
        old = shots.CHUNK
        shots.CHUNK = 1
        try:
            rc4, out4 = self.run_main(PAGES[:6], "--jobs", "4")
            rc1, out1 = self.run_main(PAGES[:6], "--jobs", "1")
        finally:
            shots.CHUNK = old
        self.assertEqual((rc4, rc1), (0, 0))
        self.assertEqual(self.names(out4), self.names(out1))
        self.assertEqual(len(self.names(out4)), 12)
        self.assertEqual(json.loads((out4 / "checks.json").read_text()), json.loads((out1 / "checks.json").read_text()))
        self.assertFalse(list(out4.glob(".part-*")))

    def test_stopping_early_keeps_finished_pictures_and_lists_the_missing_ones(self):
        slow = [{"name": "slow1", "path": "/clean.html", "actions": ["wait:60000"]}, {"name": "slow2", "path": "/clean.html", "actions": ["wait:60000"]}]
        pages = [{"name": "tiny", "path": "/tiny.html"}, {"name": "clean", "path": "/clean.html"}] + slow
        old = shots.CHUNK
        shots.CHUNK = 1
        try:
            rc, out = self.run_main(pages, "--jobs", "4", "--deadline", "15")
        finally:
            shots.CHUNK = old
        self.assertEqual(rc, 1)
        self.assertEqual(self.names(out)[:4], ["clean-desktop.png", "clean-phone-390.png", "tiny-desktop.png", "tiny-phone-390.png"])
        self.assertEqual((out / "missing.txt").read_text().split(), ["slow1-phone-390", "slow1-desktop", "slow2-phone-390", "slow2-desktop"])
        self.assertIn("INCOMPLETE", (out / "checks.md").read_text())
        self.assertTrue((out / "sheet-desktop.png").is_file())


if __name__ == "__main__":
    unittest.main()
