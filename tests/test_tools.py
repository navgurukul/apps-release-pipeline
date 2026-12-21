"""The registry, the build scanner and the notes. Run: python -I -m unittest discover -s tests"""
import io
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from changes import cut, titles  # noqa: E402
from kit import RegistryError, app_for, load_registry  # noqa: E402

# Made-up keys of the right shape, built at run time so this file itself holds none.
DEEPSEEK = "sk-" + "0123456789abcdef" * 2
OPENAI = "sk-proj-" + "Ab3dE6gH9jK2mN5pQ8sT1vW4yZ7bC0eF3hJ6kM9nP2rS5uV8xA1cD4fG7iL0oR3tU6wY9zB2dE5gH8jK1mN4pQ7sT0vW3yZ6bC9eF2hJ5"


class Registry(unittest.TestCase):
    def test_every_row_checks(self):
        r = subprocess.run([sys.executable, "-I", str(ROOT / "tools/registry.py"), "check"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_defaults_fill_a_row(self):
        app = app_for(load_registry(), "navgurukul/tidbit-mobile")
        self.assertEqual(app["limits"]["stages"], [0.2, 0.5, 1.0])
        self.assertEqual(app["package"], "com.navgurukul.tidbit")

    def test_unknown_repo(self):
        with self.assertRaises(RegistryError):
            app_for(load_registry(), "navgurukul/nothing-here")

    def test_own_gate_is_not_the_kits(self):
        with self.assertRaises(RegistryError):
            app_for(load_registry(), "navgurukul/ella_mobile")

    def test_bad_stages(self):
        reg = load_registry()
        reg["apps"]["tidbit"] = dict(reg["apps"]["tidbit"], limits={"stages": [0.5, 0.2, 1.0]})
        with self.assertRaises(RegistryError):
            app_for(reg, "navgurukul/tidbit-mobile")

    def test_proxy_is_required(self):
        reg = load_registry()
        row = dict(reg["apps"]["crumbs"])
        row.pop("proxy")
        reg["apps"]["crumbs"] = row
        with self.assertRaises(RegistryError):
            app_for(reg, "navgurukul/crumbs")


def scan(*paths):
    """Unpacks like the kit does and returns every text it would hand gitleaks."""
    out = Path(tempfile.mkdtemp())
    r = subprocess.run([sys.executable, "-I", str(ROOT / "tools/scan_build.py"), str(out / "scan"), *map(str, paths)],
                       capture_output=True, text=True)
    texts = "\n".join(p.read_text(errors="ignore") for p in (out / "scan").rglob("*") if p.is_file())
    return r, texts


class ScanBuild(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def test_key_in_a_native_library_inside_an_apk_inside_a_bundle(self):
        lib = b"\x7fELF" + b"\x00" * 64 + DEEPSEEK.encode() + b"\x00" * 64
        apk = io.BytesIO()
        with zipfile.ZipFile(apk, "w") as z:
            z.writestr("lib/arm64-v8a/libapp.so", lib)
        with zipfile.ZipFile(self.dir / "app.aab", "w") as z:
            z.writestr("base/apk/app.apk", apk.getvalue())
        r, texts = scan(self.dir / "app.aab")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(DEEPSEEK, texts)

    def test_utf16_strings_in_a_windows_program(self):
        exe = b"MZ" + b"\x00" * 100 + OPENAI.encode("utf-16-le") + b"\x00" * 8
        with tarfile.open(self.dir / "app.tar.gz", "w:gz") as t:
            data = io.BytesIO(exe)
            info = tarfile.TarInfo("Ella.app/Contents/MacOS/helper.exe")
            info.size = len(exe)
            t.addfile(info, data)
        r, texts = scan(self.dir / "app.tar.gz")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(OPENAI, texts)

    def test_web_build_folder(self):
        (self.dir / "dist" / "assets").mkdir(parents=True)
        (self.dir / "dist" / "assets" / "index.js").write_text(f'const k="{DEEPSEEK}";')
        r, texts = scan(self.dir / "dist")
        self.assertEqual(r.returncode, 0)
        self.assertIn(DEEPSEEK, texts)

    def test_unopenable_release_file_fails(self):
        (self.dir / "broken.aab").write_bytes(b"not a zip")
        r, _ = scan(self.dir / "broken.aab")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Couldn't open", r.stdout)

    def test_archive_escaping_its_folder_fails(self):
        with zipfile.ZipFile(self.dir / "evil.zip", "w") as z:
            z.writestr("../../outside.txt", "x")
        r, _ = scan(self.dir / "evil.zip")
        self.assertNotEqual(r.returncode, 0)

    def test_missing_input_fails(self):
        r, _ = scan(self.dir / "nothing.aab")
        self.assertNotEqual(r.returncode, 0)


class Notes(unittest.TestCase):
    def test_pull_request_titles(self):
        log = ("Merge pull request #5 from x/y\x1fShow streaks on home\n\nbody\x1e"
               "Fix typo [skip ci]\x1f\x1e")
        self.assertEqual(titles(log), ["Show streaks on home", "Fix typo"])

    def test_cut_at_500(self):
        notes = cut([f"Change number {i} with a fairly long description of it" for i in range(40)])
        self.assertLessEqual(len(notes), 500)
        self.assertTrue(notes.endswith("more"))


if __name__ == "__main__":
    unittest.main()
