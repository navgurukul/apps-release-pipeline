"""Every Play app has its place in the install counter and the link maker. Run: python -I -m unittest discover -s tests"""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from kit import RegistryError, load_registry  # noqa: E402
from registry import check_counter, check_installs  # noqa: E402


class Installs(unittest.TestCase):
    def setUp(self):
        self.apps = load_registry()["apps"]

    def test_a_play_app_must_say(self):
        self.apps["crumbs"].pop("installs")
        with self.assertRaisesRegex(RegistryError, "apps.crumbs: say whether"):
            check_installs(self.apps)

    def test_an_app_with_its_own_gate_too(self):
        self.apps["ella"].pop("installs")
        with self.assertRaisesRegex(RegistryError, "apps.ella: say whether"):
            check_installs(self.apps)

    def test_the_counter_must_take_the_app(self):
        self.apps["crumbs"]["package"] = "org.navgurukul.other"
        with self.assertRaisesRegex(RegistryError, "isn't in APPS"):
            check_installs(self.apps)

    def test_desktop_apps_have_no_play_link(self):
        self.assertNotIn("installs", self.apps["ella-desktop"])
        self.apps["ella-desktop"]["installs"] = False
        with self.assertRaisesRegex(RegistryError, "for Play apps"):
            check_installs(self.apps)

    def test_says_who_is_left(self):
        for row in self.apps.values():
            if row["platform"] == "play":
                row["installs"] = row["name"] != "Tidbit"
                row["package"] = "org.navgurukul.ccc"
        self.assertEqual(check_installs(self.apps), ["Tidbit"])

    def test_the_link_maker_has_the_registrys_play_apps(self):
        page = (ROOT / "installs" / "links.html").read_text(encoding="utf-8")
        listed = json.loads(re.search(r'id="apps">(.*?)</script>', page, re.S)[1])
        rows = [{"tag": key.replace("-", "_"), "name": row["name"], "package": row["package"], "counts": row["installs"]}
                for key, row in self.apps.items() if row["platform"] == "play"]
        self.assertEqual(listed, sorted(rows, key=lambda r: r["name"]))

    def test_the_counter_that_runs_must_take_every_app_that_counts(self):
        taken = [row["package"] for row in self.apps.values() if row.get("installs")]
        check_counter(self.apps, "\n".join(["ok", *taken]))
        with self.assertRaisesRegex(RegistryError, "refuses Crumbs.*deploy"):
            check_counter(self.apps, "\n".join(["ok", *(p for p in taken if p != "org.navgurukul.crumbs")]))
        for broken in ("no table", "", "<html>"):
            with self.assertRaisesRegex(RegistryError, "doesn't work"):
                check_counter(self.apps, broken)


if __name__ == "__main__":
    unittest.main()
