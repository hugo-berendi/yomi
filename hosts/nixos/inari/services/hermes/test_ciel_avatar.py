"""Self-test for ciel_avatar.py on a synthetic spritesheet; touches only a temporary directory."""

import base64
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

spec = importlib.util.spec_from_file_location(
    "ciel_avatar", Path(__file__).with_name("ciel_avatar.py")
)
ca = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ca)


def synthetic_sheet(blink_at=3, idle_frames=6):
    sheet = Image.new("RGBA", (8 * ca.FRAME_W, 9 * ca.FRAME_H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(sheet)
    for i in range(idle_frames):
        x, y = i * ca.FRAME_W, (0, 4, 8, 12, 8, 4)[i % 6]  # the idle bob
        draw.ellipse((x + 46, 28 + y, x + 146, 188 + y), fill=(90, 120, 200, 255))
        if i == blink_at:
            draw.line((x + 70, 78 + y, x + 88, 78 + y), fill=(20, 20, 20, 255), width=3)
            draw.line(
                (x + 104, 78 + y, x + 122, 78 + y), fill=(20, 20, 20, 255), width=3
            )
        else:
            draw.rectangle((x + 72, 68 + y, x + 86, 88 + y), fill=(250, 250, 250, 255))
            draw.rectangle(
                (x + 106, 68 + y, x + 120, 88 + y), fill=(250, 250, 250, 255)
            )
    # Another state on row 1 must not leak into the idle animation.
    draw.rectangle((0, ca.FRAME_H, ca.FRAME_W, 2 * ca.FRAME_H), fill=(255, 0, 0, 255))
    return sheet


class CielAvatarTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        pet = self.home / "pets" / "ciel"
        pet.mkdir(parents=True)
        synthetic_sheet().save(pet / "spritesheet.png")
        # The schema agent/pet/store.py writes: {id, displayName, description, spritesheetPath}.
        (pet / "pet.json").write_text(
            json.dumps(
                {
                    "id": "ciel",
                    "displayName": "Ciel",
                    "description": "",
                    "spritesheetPath": "spritesheet.png",
                }
            )
        )
        self.assets = self.home / "assets"
        self.assets.mkdir()
        (self.assets / "avatar.jpg").write_bytes(b"\xff\xd8\xff old picture")
        self.old_png = self.assets / "avatar.png"
        Image.new("RGBA", (160, 160), (10, 20, 30, 255)).save(self.old_png)
        self.old_png_bytes = self.old_png.read_bytes()

    def tearDown(self):
        self.tmp.cleanup()

    def test_writes_animated_png_with_backup(self):
        result = ca.run(self.home, "default", "ciel", 112, dry_run=False)
        target = self.assets / "avatar.png"
        self.assertEqual(result["idle_frames"], 6)
        self.assertGreater(result["verified_frames"], 1)
        self.assertEqual(
            (self.assets / "avatar.jpg").read_bytes(),
            b"\xff\xd8\xff old picture",
            "jpg was touched",
        )
        backups = list(self.assets.glob("avatar.png.bak-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), self.old_png_bytes)
        self.assertEqual(
            sorted(
                p.name
                for p in self.assets.iterdir()
                if not p.name.startswith("avatar.png")
            ),
            ["avatar.jpg"],
        )
        self.assertLess(target.stat().st_size, ca.MAX_BYTES)
        self.assertEqual(
            list(self.assets.glob(".avatar.*")), [], "temporary file left behind"
        )
        with Image.open(target) as im:
            self.assertTrue(im.is_animated)
            self.assertEqual(im.size, (112, 112))
            first = im.convert("RGBA")
            self.assertEqual(im.info.get("loop"), 0)
            red = sum(
                1
                for p in first.get_flattened_data()
                if p[0] > 200 and p[1] < 50 and p[2] < 50 and p[3] > 0
            )
            self.assertEqual(red, 0, "a frame from another row leaked in")
            # The first frame shows open eyes: white pixels in the upper half.
            upper = first.crop((0, 0, 112, 56))
            self.assertTrue(
                any(
                    p[0] > 240 and p[1] > 240 and p[2] > 240 and p[3] > 0
                    for p in upper.get_flattened_data()
                )
            )

    def test_pet_thumb_becomes_the_animation(self):
        # Regression: Desktop's pet picker re-sent the cached still thumb over the APNG.
        thumbs = self.home / "pets" / ".thumbs"
        thumbs.mkdir()
        Image.new("RGBA", (96, 104), (1, 2, 3, 255)).save(thumbs / "ciel.png")
        old_thumb = (thumbs / "ciel.png").read_bytes()
        result = ca.run(self.home, "default", "ciel", 112, dry_run=False)
        self.assertEqual(
            (thumbs / "ciel.png").read_bytes(),
            (self.assets / "avatar.png").read_bytes(),
        )
        backups = list(thumbs.glob("ciel.png.bak-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), old_thumb)
        self.assertIn(str(backups[0]), result["backups"])
        self.assertEqual(list(thumbs.glob(".ciel.*")), [], "temporary file left behind")

    def test_dry_run_leaves_thumb_alone(self):
        ca.run(self.home, "default", "ciel", 112, dry_run=True)
        self.assertFalse((self.home / "pets" / ".thumbs").exists())

    def test_get_asset_passthrough_keeps_frames(self):
        ca.run(self.home, "default", "ciel", 112, dry_run=False)
        blob = (self.assets / "avatar.png").read_bytes()
        # profiles.get_asset: f"data:{mime};base64,{b64encode(blob)}" for the first existing ext.
        data_url = f"data:image/png;base64,{base64.b64encode(blob).decode('ascii')}"
        decoded = base64.b64decode(data_url.split(",", 1)[1])
        self.assertEqual(decoded, blob)
        with tempfile.NamedTemporaryFile(suffix=".png") as fh:
            fh.write(decoded)
            fh.flush()
            with Image.open(fh.name) as im:
                self.assertGreater(im.n_frames, 1)

    def test_rerun_with_same_picture_changes_nothing(self):
        ca.run(self.home, "default", "ciel", 112, dry_run=False)
        first = (self.assets / "avatar.png").read_bytes()
        self.assertTrue(
            ca.run(self.home, "default", "ciel", 112, dry_run=False)["unchanged"]
        )
        self.assertEqual((self.assets / "avatar.png").read_bytes(), first)
        self.assertEqual(len(list(self.assets.glob("avatar.png.bak-*"))), 1)

    def test_rerun_replaces_an_older_animation(self):
        ca.run(self.home, "default", "ciel", 96, dry_run=False)
        older = (self.assets / "avatar.png").read_bytes()
        ca.run(self.home, "default", "ciel", 112, dry_run=False)
        self.assertNotEqual((self.assets / "avatar.png").read_bytes(), older)
        self.assertIn(
            older, [b.read_bytes() for b in self.assets.glob("avatar.png.bak-*")]
        )

    def test_output_is_deterministic(self):
        a = ca.encode_apng(
            *ca.build_animation(
                ca.idle_frames(synthetic_sheet(), ca.FRAME_W, ca.FRAME_H, 0, 6), 112
            )
        )
        b = ca.encode_apng(
            *ca.build_animation(
                ca.idle_frames(synthetic_sheet(), ca.FRAME_W, ca.FRAME_H, 0, 6), 112
            )
        )
        self.assertEqual(a, b)

    def test_motion_visible_at_avatar_size(self):
        # Regression: a breathing loop changed at most 15 of 1024 pixels at 32 px
        # outside a 120 ms blink, and both clients showed it as a still picture.
        ca.run(self.home, "default", "ciel", 112, dry_run=False)
        with Image.open(self.assets / "avatar.png") as im:
            frames, durations = [], []
            for i in range(im.n_frames):
                im.seek(i)
                durations.append(im.info["duration"])
                frames.append(im.convert("RGBA").resize((32, 32), Image.LANCZOS))
        self.assertEqual(im.n_frames, 6)
        self.assertEqual(sum(durations), 6 * round(ca.LOOP_MS / 6))
        changed = []
        for a, b in zip(frames, frames[1:] + frames[:1], strict=True):
            diff = ImageChops.difference(a, b).convert("L")
            changed.append(sum(1 for v in diff.get_flattened_data() if v > 32))
        self.assertGreaterEqual(min(changed), 10, changed)

    def test_dry_run_writes_nothing(self):
        ca.run(self.home, "default", "ciel", 112, dry_run=True)
        self.assertEqual(
            sorted(p.name for p in self.assets.iterdir()), ["avatar.jpg", "avatar.png"]
        )
        self.assertEqual(self.old_png.read_bytes(), self.old_png_bytes)

    def test_refuses_size_desktop_discards(self):
        with self.assertRaises(ValueError):
            ca.run(self.home, "default", "ciel", 160, dry_run=True)

    def test_named_profile_path(self):
        self.assertEqual(
            ca.profile_dir(self.home, "work"), self.home / "profiles" / "work"
        )

    def test_empty_idle_row_is_refused(self):
        blank = Image.new("RGBA", (8 * ca.FRAME_W, 9 * ca.FRAME_H), (0, 0, 0, 0))
        with self.assertRaises(ValueError):
            ca.idle_frames(blank, ca.FRAME_W, ca.FRAME_H, 0, 6)

    def test_failed_write_keeps_old_picture(self):
        orig = ca.os.replace

        def boom(*_a, **_k):
            raise OSError("disk full")

        ca.os.replace = boom
        try:
            with self.assertRaises(OSError):
                ca.run(self.home, "default", "ciel", 112, dry_run=False)
        finally:
            ca.os.replace = orig
        self.assertEqual(
            (self.assets / "avatar.jpg").read_bytes(), b"\xff\xd8\xff old picture"
        )
        self.assertEqual(self.old_png.read_bytes(), self.old_png_bytes)
        self.assertEqual(list(self.assets.glob(".avatar.*")), [])


if __name__ == "__main__":
    unittest.main()
