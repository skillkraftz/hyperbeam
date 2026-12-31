"""projects/mycue.toml's [shots]: it parses, page names are unique, actions are known ones, and every screen a page opens is in mycue's router (page.html)."""
import re
import tomllib
import unittest
from pathlib import Path

from common import HERE

PAGE = Path("~/projects/mycue/src/mycue/page.html").expanduser()
KNOWN = ("click", "wait", "js", "scroll", "mock", "fakemic", "offline", "upload", "waitfor")


class MycueShots(unittest.TestCase):
    def setUp(self):
        self.man = tomllib.loads((HERE / "projects" / "mycue.toml").read_text())
        self.pages = self.man["shots"]["pages"]

    def test_parses_and_pages_are_unique_with_known_actions(self):
        names = [p["name"] for p in self.pages]
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue({"places", "place-kitchen", "sweep", "match", "listing", "wall", "kitchen-3d", "kitchen-3d-tour-step", "faq-chips",
                         "ticket-long", "settings-cutover", "talk-draft", "today-routine", "body-graph"} <= set(names))
        for p in self.pages:
            self.assertTrue(p["path"].startswith("/"), p["name"])
            for a in p.get("actions", []):
                self.assertIn(a.partition(":")[0], KNOWN, p["name"])

    def test_the_3d_pages_wait_for_the_canvas(self):
        for p in self.pages:
            if p["name"].startswith("kitchen-3d"):
                self.assertTrue(any(a.startswith("waitfor:#v3d-stage canvas") for a in p["actions"]), p["name"])

    def test_every_route_exists_in_the_router(self):
        if not PAGE.is_file():
            self.skipTest("~/projects/mycue is not here")
        html = PAGE.read_text()
        m = re.search(r"const fn = \{([^}]*)\}\[screen\]", html)
        self.assertIsNotNone(m, "the router's table moved")
        routes = {x.strip() for x in m.group(1).split(",")} | set(re.findall(r'<section data-s="([a-z0-9]+)"', html))   # screens with a function, and the plain sections (more)
        for p in self.pages:
            seen = [p["path"].split("#", 1)[1].split("/")[0]] if "#" in p["path"] else []
            for a in p.get("actions", []):
                seen += re.findall(r"location\.hash\s*=\s*'#([a-z0-9]+)", a)
            self.assertTrue(seen, p["name"])
            for s in seen:
                self.assertIn(s, routes | {"inventory", "usage"}, f"{p['name']}: #{s}")


if __name__ == "__main__":
    unittest.main()
