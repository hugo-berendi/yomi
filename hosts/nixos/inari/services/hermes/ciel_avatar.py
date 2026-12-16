"""Write Ciel's profile picture as an animated PNG built from her pet's idle row.

Hermes Desktop flattens every uploaded picture to one PNG frame: the picker draws
it on a canvas and sends ``canvas.toDataURL("image/png")``. The gateway itself
passes the stored file through untouched (``profiles.get_asset`` in
``tui_gateway/methods_profiles.py`` returns the raw bytes as a data URL), and an
``<img>`` plays an APNG. So this script writes ``assets/avatar.png`` directly.

Desktop ignores a fetched PNG of exactly 160x160 unless the profile's picture
kind is "photo" (data-*.js treats that size as its own rasterised shape), so the
output must not be 160 px.

Run it as the hermes user on inari with a Python that has Pillow, such as the
hermes-agent-env interpreter; ``--dry-run`` reports without writing:

    python3 ciel_avatar.py --hermes-home /var/lib/hermes/.hermes

The same APNG replaces the pet's cached thumbnail ``pets/.thumbs/<pet>.png``,
which Desktop's pet avatar picker would otherwise send back as a still frame.
A running Desktop keeps its locally cached picture until it restarts, so restart
it after installing. Each replaced file is kept next to it as
``<name>.bak-<UTC time>``; a file that already holds this animation is left alone.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

from PIL import Image, ImageChops

# agent/pet/constants.py: FRAME_W, FRAME_H, FRAMES_PER_STATE; atlas.py: ("idle", 0, 6).
FRAME_W, FRAME_H, IDLE_ROW, IDLE_FRAMES = 192, 208, 0, 6
ASSET_EXTS = ("png", "jpg", "webp")  # methods_profiles._ASSET_EXTS, in lookup order
LOOP_MS = 1100  # agent/pet/constants.py: one full loop of a state
# profiles.set_asset allows 2 MB, but every client keeps the picture as a data URL
# in its local profile cache; a compact loop keeps that cheap.
MAX_BYTES = 100_000


def profile_dir(hermes_home: Path, profile: str) -> Path:
    return hermes_home if profile == "default" else hermes_home / "profiles" / profile


def idle_frames(
    sheet: Image.Image, frame_w: int, frame_h: int, row: int, count: int
) -> list[Image.Image]:
    """The idle row's cells, stopping at the first empty one."""
    frames = []
    top = row * frame_h
    for i in range(min(count, sheet.width // frame_w)):
        cell = sheet.crop((i * frame_w, top, (i + 1) * frame_w, top + frame_h))
        if cell.getchannel("A").getbbox() is None:
            break
        frames.append(cell)
    if not frames:
        raise ValueError("the idle row of the spritesheet is empty")
    return frames


def fit(frames: list[Image.Image], size: int) -> list[Image.Image]:
    """Crop all frames to their joint content box and centre them on a square canvas."""
    box = None
    for f in frames:
        b = f.getchannel("A").getbbox()
        if b:
            box = (
                b
                if box is None
                else (
                    min(box[0], b[0]),
                    min(box[1], b[1]),
                    max(box[2], b[2]),
                    max(box[3], b[3]),
                )
            )
    out = []
    for f in frames:
        c = f.crop(box)
        scale = min(size * 0.92 / c.width, size * 0.92 / c.height)
        c = c.resize(
            (max(1, round(c.width * scale)), max(1, round(c.height * scale))),
            Image.LANCZOS,
        )
        canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        canvas.alpha_composite(c, ((size - c.width) // 2, (size - c.height) // 2))
        out.append(canvas)
    return out


def build_animation(
    frames: list[Image.Image], size: int
) -> tuple[list[Image.Image], list[int]]:
    """The pet's own idle loop at its own pace (constants.LOOP_MS over the row).

    A breathing stretch with one 120 ms blink, the first version, changed at most
    15 of 1024 pixels at 32 px outside the blink and read as a still picture."""
    step = round(LOOP_MS / len(frames))
    return fit(frames, size), [step] * len(frames)


def encode_apng(images: list[Image.Image], durations: list[int]) -> bytes:
    with tempfile.SpooledTemporaryFile() as buf:
        images[0].save(
            buf,
            format="PNG",
            save_all=True,
            append_images=images[1:],
            duration=durations,
            loop=0,
            disposal=1,
            blend=0,
            optimize=True,
        )
        buf.seek(0)
        return buf.read()


def install(target: Path, blob: bytes, stamp: str) -> list[Path]:
    """Back up ``target``, then replace it atomically. For avatar.png, other avatar
    files stay: profiles.get_asset reads png first, so they are shadowed, not lost."""
    target.parent.mkdir(parents=True, exist_ok=True)
    backups = []
    if target.is_file():
        backup = target.with_name(f"{target.name}.bak-{stamp}")
        shutil.copy2(target, backup)
        backups.append(backup)
    fd, tmp = tempfile.mkstemp(
        prefix=f".{target.stem}.", suffix=".png.tmp", dir=target.parent
    )
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(blob)
            fh.flush()
            os.fsync(fh.fileno())
        if target.exists():
            shutil.copymode(target, tmp)
        else:
            os.chmod(tmp, 0o640)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    dir_fd = os.open(target.parent, os.O_RDONLY)
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)
    return backups


def verify(path: Path, expected_first: Image.Image) -> int:
    with Image.open(path) as im:
        if im.format != "PNG" or not getattr(im, "is_animated", False):
            raise RuntimeError(f"{path} is not an animated PNG")
        n = im.n_frames
        im.seek(0)
        if (
            ImageChops.difference(im.convert("RGBA"), expected_first).getbbox()
            is not None
        ):
            raise RuntimeError("the first frame differs from the idle frame")
    return n


def run(hermes_home: Path, profile: str, pet: str, size: int, dry_run: bool) -> dict:
    if size == 160:
        raise ValueError(
            "Desktop discards 160x160 PNG avatars as generated shapes; pick another size"
        )
    pet_dir = hermes_home / "pets" / pet
    meta = (
        json.loads((pet_dir / "pet.json").read_text())
        if (pet_dir / "pet.json").is_file()
        else {}
    )
    # agent/pet/store.py _resolve_spritesheet: spritesheetPath, then the conventional names.
    declared = str(meta.get("spritesheetPath") or "").strip()
    names = ([declared] if declared else []) + [
        "spritesheet.webp",
        "spritesheet.png",
        "sprite.webp",
        "sprite.png",
    ]
    sheet_path = next((pet_dir / n for n in names if (pet_dir / n).is_file()), None)
    if sheet_path is None:
        raise FileNotFoundError(f"no spritesheet in {pet_dir}")
    with Image.open(sheet_path) as sheet:
        frames = idle_frames(
            sheet.convert("RGBA"), FRAME_W, FRAME_H, IDLE_ROW, IDLE_FRAMES
        )
    images, durations = build_animation(frames, size)
    blob = encode_apng(images, durations)
    if len(blob) > MAX_BYTES:
        raise RuntimeError(
            f"animation is {len(blob)} bytes, over {MAX_BYTES}; lower --size"
        )
    assets = profile_dir(hermes_home, profile) / "assets"
    # Desktop's pet avatar picker sends pet.thumb's output through profiles.set_asset,
    # and pet.thumb serves pets/.thumbs/<slug>.png as is when it exists
    # (agent/pet/store.py thumbnail_png). On 2026-12-16 a still 96x104 thumb, byte
    # for byte that file, replaced the APNG 53 s after install. Make the thumb the APNG too.
    thumb = hermes_home / "pets" / ".thumbs" / f"{pet}.png"
    stale = [
        t
        for t in (assets / "avatar.png", thumb)
        if not t.is_file() or t.read_bytes() != blob
    ]
    result = {
        "target": str(assets / "avatar.png"),
        "frames": len(images),
        "bytes": len(blob),
        "idle_frames": len(frames),
        "thumb": str(thumb),
        "unchanged": not stale,
        "backups": [],
    }
    if dry_run or not stale:
        return result
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    result["backups"] = [str(b) for t in stale for b in install(t, blob, stamp)]
    result["verified_frames"] = verify(assets / "avatar.png", images[0])
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--hermes-home",
        type=Path,
        default=Path(os.environ.get("HERMES_HOME", "/var/lib/hermes/.hermes")),
    )
    ap.add_argument("--profile", default="default")
    ap.add_argument("--pet", default="ciel")
    ap.add_argument("--size", type=int, default=112)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    print(
        json.dumps(
            run(args.hermes_home, args.profile, args.pet, args.size, args.dry_run),
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
