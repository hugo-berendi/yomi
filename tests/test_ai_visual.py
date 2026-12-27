"""Needs ImageMagick (PATH, $AI_VISUAL_MAGICK or nix); fails without it."""

import base64
import contextlib
import hashlib
import io
import json
import os
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

OPS = Path(__file__).parents[1] / "scripts/ops"
visual = runpy.run_path(str(OPS / "ai-visual.py"))
verify = runpy.run_path(str(OPS / "ai-verify.py"))


def draw(
    path, *, size="600x400", label=0, button="#245c78", icon=True, width=90, digit="3"
):
    """A page with a button, an icon, a clipped-able label and a small digit."""
    # Seven-segment strokes stand in for glyphs: no font is needed.
    segments = {
        "3": "abgcd",
        "8": "abcdefg",
    }[digit]
    strokes = {
        "a": "300,200 306,200",
        "b": "306,200 306,205",
        "c": "306,205 306,210",
        "d": "300,210 306,210",
        "e": "300,205 300,210",
        "f": "300,200 300,205",
        "g": "300,205 306,205",
    }
    commands = ["-size", size, "xc:#f5f6f7", "+antialias"]
    commands += ["-fill", button, "-draw", f"rectangle 40,40 {40 + width},72"]
    if icon:
        commands += ["-fill", "#586671", "-draw", "rectangle 200,200 213,213"]
    commands += ["-fill", "none", "-stroke", "#202b38"]
    for x in range(40 + label, 40 + label + 60, 8):
        commands += [
            "-draw",
            f"line {x},120 {x},132",
            "-draw",
            f"line {x},126 {x + 4},126",
        ]
    for segment in segments:
        commands += ["-draw", f"line {strokes[segment]}"]
    # Without timestamps, so that equal drawings are equal files.
    visual["run"](
        MAGICK, *commands, "-define", "png:exclude-chunks=date,time", f"png24:{path}"
    )


def setUpModule():
    global MAGICK
    MAGICK = visual["magick_binary"]()


def artifacts(directory, prefix=".ai-verify-artifacts/"):
    return [
        {
            "path": prefix + path.name,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "data": base64.b64encode(path.read_bytes()).decode(),
        }
        for path in sorted(directory.glob("*.png"))
    ]


class CompareTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        draw(self.root / "base.png")

    def metrics(self, name, **changes):
        draw(self.root / f"{name}.png", **changes)
        return visual["compare_images"](
            MAGICK,
            self.root / "base.png",
            self.root / f"{name}.png",
            self.root / "diff" / f"{name}.png",
        )

    def test_harmless_differences_pass(self):
        noisy = self.root / "noise.png"
        visual["run"](
            MAGICK,
            self.root / "base.png",
            *("-seed", "1", "-attenuate", "0.6", "+noise", "Uniform"),
            f"png24:{noisy}",
        )
        result = visual["compare_images"](
            MAGICK, self.root / "base.png", noisy, self.root / "d.png"
        )
        differing = visual["run"](
            MAGICK,
            *(self.root / "base.png", noisy, "-compose", "difference", "-composite"),
            *("-format", "%[fx:maxima]", "info:-"),
        )
        self.assertGreater(float(differing), 0)
        self.assertFalse(result["failed"], result)
        for name, changes in (
            ("shifted-label", {"label": 1}),
            ("rounded-colour", {"button": "#265e7a"}),
        ):
            with self.subTest(name):
                self.assertFalse(self.metrics(name, **changes)["failed"])

    def test_real_differences_fail_with_location(self):
        for name, changes, box in (
            ("clipped", {"width": 76}, (117, 40)),
            ("colour", {"button": "#2e7d4f"}, (40, 40)),
            ("missing-icon", {"icon": False}, (200, 200)),
            ("changed-digit", {"digit": "8"}, (300, 201)),
            ("moved-label", {"label": 5}, (40, 120)),
        ):
            with self.subTest(name):
                result = self.metrics(name, **changes)
                self.assertTrue(result["failed"], result)
                self.assertLess(result["share"], 0.02)
                self.assertTrue(Path(result["diff"]).is_file())
                for found, wanted in zip(result["bbox"][:2], box, strict=True):
                    self.assertLessEqual(abs(found - wanted), 6, result)

    def test_dense_change_survives_a_long_page(self):
        draw(self.root / "base.png", size="1280x6000")
        result = self.metrics("small", size="1280x6000", icon=False)
        self.assertLess(result["share"], visual["MAX_SHARE"])
        self.assertTrue(result["failed"])

    def test_size_change_is_reported(self):
        result = self.metrics("taller", size="600x420")
        self.assertTrue(result["failed"])
        self.assertEqual(
            (result["old_size"], result["new_size"]), ([600, 400], [600, 420])
        )

    def test_record_and_compare(self):
        shots, later = self.root / "shots", self.root / "later"
        shots.mkdir()
        later.mkdir()
        for name in ("same", "changed", "removed"):
            draw(shots / f"{name}.png")
        baseline = self.root / "baseline"
        self.assertEqual(visual["record"](artifacts(shots), baseline, "broxy", None), 3)
        self.assertEqual(baseline.stat().st_mode & 0o777, 0o700)
        self.assertEqual(
            (baseline / ".ai-verify-artifacts/same.png").stat().st_mode & 0o777, 0o600
        )
        draw(later / "same.png")
        draw(later / "changed.png", icon=False)
        draw(later / "added.png")
        result = visual["compare"](
            artifacts(later), baseline, self.root / "out", MAGICK
        )
        prefix = ".ai-verify-artifacts/"
        self.assertEqual(result["identical"], 1)
        self.assertEqual(
            [e["path"] for e in result["changed"]], [prefix + "changed.png"]
        )
        self.assertEqual(result["added"], [prefix + "added.png"])
        self.assertEqual(result["removed"], [prefix + "removed.png"])
        self.assertIn("densest window", visual["summary"](result))
        # A baseline image that no longer matches its manifest is no evidence.
        image = baseline / ".ai-verify-artifacts/same.png"
        original = image.read_bytes()
        draw(image, icon=False)
        with self.assertRaisesRegex(ValueError, "modified"):
            visual["compare"](artifacts(later), baseline, self.root / "out2", MAGICK)
        image.write_bytes(original)
        # A second record replaces the first.
        self.assertEqual(visual["record"](artifacts(later), baseline, "broxy", None), 3)

    def test_refuses_unsafe_input(self):
        draw(self.root / "a.png")
        good = artifacts(self.root)[0]
        for bad in (
            {**good, "path": "../a.png"},
            {**good, "path": "/a.png"},
            {**good, "sha256": "0"},
            {**good, "data": good["data"][:-8]},
        ):
            with self.subTest(bad["path"]), self.assertRaises(ValueError):
                visual["record"]([bad], self.root / "new", "broxy", None)
            self.assertFalse((self.root / "new").exists())
        (self.root / "mine").mkdir()
        (self.root / "mine/file").write_text("keep")
        with self.assertRaisesRegex(ValueError, "not replacing"):
            visual["record"]([good], self.root / "mine", "broxy", None)

    def test_missing_tool_is_an_error(self):
        with (
            patch.dict(os.environ, {"AI_VISUAL_MAGICK": "/nonexistent/magick"}),
            self.assertRaisesRegex(ValueError, "not executable"),
        ):
            visual["magick_binary"]()


class CommandTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.repo, self.shots = self.root / "repo", self.root / "shots"
        self.shots.mkdir()
        (source, marker), checks = verify["PROFILES"]["broxy"]
        for file, token in (
            (source, marker),
            *(entry for check in checks for entry in check.evidence),
        ):
            path = self.repo / file
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a") as out:
                out.write(token + "\n")

    def command(self, *options):
        def run_check(root, check, keep, images=False):
            found = artifacts(self.shots)
            if not images:
                for artifact in found:
                    del artifact["data"]
            return {"status": "passed", "artifacts": found}

        out = io.StringIO()
        with (
            patch.dict(verify["main"].__globals__, run_check=run_check),
            patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root / "state")}),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(out),
        ):
            try:
                code = verify["main"](
                    [str(self.repo), "--run", "--check", "visual", *options]
                )
            except SystemExit as exit_:
                code = exit_.code
        return code, out.getvalue()

    def test_record_then_compare(self):
        draw(self.shots / "page.png")
        code, text = self.command("--record-baseline")
        self.assertEqual(code, 0, text)
        self.assertNotIn('"data"', text)
        self.assertEqual(self.command("--baseline")[0], 0)
        draw(self.shots / "page.png", icon=False)
        code, text = self.command("--baseline", "--json")
        self.assertEqual(code, 1)
        report = json.loads(text)
        self.assertEqual(
            report["screenshot_changes"], [".ai-verify-artifacts/page.png"]
        )
        self.assertNotIn('"data"', text)

    def test_old_hash_report_compares_exactly(self):
        draw(self.shots / "page.png")
        old = self.root / "old.json"
        code, text = self.command("--json")
        old.write_text(text)
        code, text = self.command("--baseline", str(old))
        self.assertEqual(code, 0, text)
        self.assertIn("hash-only baseline", text)
        draw(self.shots / "page.png", button="#265e7a")
        code, text = self.command("--baseline", str(old))
        self.assertEqual(code, 1)
        self.assertIn("Review changed screenshots", text)

    def test_missing_baseline_is_an_error(self):
        code, text = self.command("--baseline")
        self.assertEqual(code, 2)
        self.assertIn("invalid baseline", text)


if __name__ == "__main__":
    unittest.main()
