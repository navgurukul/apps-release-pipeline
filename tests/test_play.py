"""What an upload sends to Play, from the command line the workflow runs to the requests, with Play's side made
up. Run: python -I -m unittest discover -s tests"""
import contextlib
import copy
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import play  # noqa: E402

ENGLISH = "A new look.\n• Practise in rounds of 10"
HINDI = "नया रूप।\n• अभ्यास 10-10 प्रश्नों में"


class FakePlay(play.Play):
    """Records each request instead of sending it. draft_only: Play as it answers for a never-published app."""
    draft_only = False
    sent = []

    def __init__(self, package):
        super().__init__(package, s=object())

    def call(self, method, url, **kwargs):
        step = url.split(f"/{self.package}/", 1)[1]
        self.sent.append((method, step, copy.deepcopy(kwargs.get("json"))))
        if step.endswith("/bundles?uploadType=media"):
            return {"versionCode": 7}
        if step.endswith(":commit") and self.draft_only:
            type(self).draft_only = False
            raise play.PlayError(method, url, 400, "Only releases with status draft may be created on draft app.")
        return {"id": "e1"}


class Upload(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        (self.dir / "app.aab").write_bytes(b"bundle")
        self.english = self.write("en.txt", "# For learners.\n" + ENGLISH + "\n")
        self.hindi = self.write("hi.txt", "# Hindi.\n" + HINDI + "\n")
        FakePlay.sent, FakePlay.draft_only = [], False

    def write(self, name, text):
        (self.dir / name).write_text(text, encoding="utf-8")
        return self.dir / name

    def run_play(self, *args):
        said = io.StringIO()
        with mock.patch.object(play, "Play", FakePlay), mock.patch.object(sys, "argv", ["play.py", *map(str, args)]), \
                mock.patch.dict(os.environ, {"GITHUB_OUTPUT": ""}), \
                contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            play.main()
        return said.getvalue()

    def upload(self, *args):
        """Runs an upload and returns the releases it put on the track."""
        self.run_play("upload", self.dir / "app.aab", "--package", "org.example.app", "--name", "{code} a1b2c3d4", *args)
        return [body["releases"][0] for method, _, body in FakePlay.sent if method == "PUT"]

    def refused(self, *args):
        """The message an upload stops with, having asked Play for nothing."""
        with self.assertRaises(SystemExit) as stop:
            self.upload(*args)
        self.assertEqual(FakePlay.sent, [])
        return str(stop.exception)

    def both(self):
        return f"en-IN: {self.english}\nhi-IN: {self.hindi}\n"

    # An app that passes only `notes`: every request, exactly as before notes per language.
    def test_one_text_is_sent_as_it_always_was(self):
        release = {"versionCodes": ["7"], "status": "completed", "name": "7 a1b2c3d4",
                   "releaseNotes": [{"language": "en-US", "text": ENGLISH}]}
        for extra in ([], ["--notes-by-language", ""]):  # the workflow passes the empty input too
            FakePlay.sent = []
            self.upload("--notes-file", self.english, *extra)
            self.assertEqual(FakePlay.sent, [
                ("POST", "edits", None),
                ("POST", "edits/e1/bundles?uploadType=media", None),
                ("PUT", "edits/e1/tracks/internal", {"track": "internal", "releases": [release]}),
                ("POST", "edits/e1:commit", None)])

    def test_no_notes_send_no_notes(self):
        self.assertNotIn("releaseNotes", self.upload("--notes-file", self.write("empty.txt", "\n"))[0])

    def test_each_language_is_sent_as_its_own(self):
        releases = self.upload("--notes-file", self.write("one.txt", "Not sent"), "--notes-by-language", self.both())
        self.assertEqual([r["releaseNotes"] for r in releases], [[
            {"language": "en-IN", "text": ENGLISH}, {"language": "hi-IN", "text": HINDI}]])

    def test_a_draft_keeps_every_language(self):
        FakePlay.draft_only = True
        releases = self.upload("--notes-by-language", self.both())
        self.assertEqual([r["status"] for r in releases], ["completed", "draft"])
        self.assertEqual([n["language"] for n in releases[1]["releaseNotes"]], ["en-IN", "hi-IN"])

    def test_500_characters_in_each_language(self):
        self.write("hi.txt", "क" * 500)
        self.write("en.txt", "a" * 500)
        self.assertEqual([len(n["text"]) for n in self.upload("--notes-by-language", self.both())[0]["releaseNotes"]],
                         [500, 500])
        FakePlay.sent = []
        self.write("hi.txt", "क" * 501)
        said = self.refused("--notes-by-language", self.both())
        self.assertIn("501 characters", said)
        self.assertIn("hi.txt", said)

    def test_mistakes_stop_before_play(self):
        self.assertIn("aren't there", self.refused("--notes-by-language", f"hi-IN: {self.dir}/nothing.txt"))
        self.assertIn("hi-IN twice", self.refused("--notes-by-language", f"hi-IN: {self.hindi}\nhi-IN: {self.hindi}"))
        for line in (str(self.hindi), "hi-IN:", "Hindi (India): notes.txt", "hi_IN: notes.txt"):
            self.assertIn("not \"" + line, self.refused("--notes-by-language", line))

    def test_a_language_without_text_is_left_out(self):
        self.write("hi.txt", "# Nothing yet.\n")
        self.assertEqual([n["language"] for n in self.upload("--notes-by-language", self.both())[0]["releaseNotes"]],
                         ["en-IN"])

    def test_notes_are_checked_without_play(self):
        self.assertEqual(self.run_play("notes", self.both()), f"en-IN:\n{ENGLISH}\n\nhi-IN:\n{HINDI}\n")
        self.assertEqual(FakePlay.sent, [])


if __name__ == "__main__":
    unittest.main()
