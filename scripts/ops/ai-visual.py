"""Perceptual screenshot comparison and private image baselines for ai-verify.

A pixel counts as changed only when it is outside the range of the 3x3
neighbourhood at the same place in the other image, in either direction. That
absorbs antialiasing and 1px shifts, which a per-pixel difference reports on
every glyph edge. The limits below come from the controls in
evals/agent-visual/controls.py (see test_ai_visual.py for the synthetic ones).
"""

import base64
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath

# Per channel, as a share of full scale.
COLOUR_TOLERANCE = "6%"
# Changed share of the whole image.
MAX_SHARE = 0.005
# Changed share of the densest 24x24 window, so a small change on a long page
# still fails. One pixel is 0.17%: half-pixel offsets left at most one per
# window, a 9 redrawn as 8 left two.
MAX_DENSITY = 0.0025
SUFFIXES = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".webp": "webp"}
MANIFEST = "manifest.json"


def magick_binary():
    """Resolve ImageMagick: $AI_VISUAL_MAGICK, then PATH, then nixpkgs."""
    if configured := os.environ.get("AI_VISUAL_MAGICK"):
        if found := shutil.which(configured):
            return found
        raise ValueError(f"AI_VISUAL_MAGICK is not executable: {configured}")
    if found := shutil.which("magick"):
        return found
    try:
        built = subprocess.run(
            ["nix", "build", "--no-link", "--print-out-paths", "nixpkgs#imagemagick"],
            capture_output=True,
            text=True,
            check=False,
            timeout=600,
        )
        for output in built.stdout.split():
            if (binary := Path(output) / "bin/magick").is_file():
                return str(binary)
        detail = built.stderr.strip()[-500:]
    except (OSError, subprocess.TimeoutExpired) as error:
        detail = str(error)
    raise ValueError(
        "ImageMagick is required to compare screenshots and was not found "
        f"(set AI_VISUAL_MAGICK or install it): {detail}"
    )


def run(magick, *arguments):
    done = subprocess.run(
        [magick, "-quiet", *map(str, arguments)],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    if done.returncode:
        raise ValueError(f"ImageMagick failed: {done.stderr.strip()[-500:]}")
    return done.stdout


def coded(path):
    # Name the decoder, so file content cannot pick another one.
    return f"{SUFFIXES[Path(path).suffix.lower()]}:{path}"


def compare_images(magick, old, new, diff):
    """Metrics and verdict for two differing files; writes diff when it fails."""
    sizes = [
        tuple(map(int, run(magick, coded(path), "-format", "%w %h", "info:-").split()))
        for path in (old, new)
    ]
    width, height = (max(size[axis] for size in sizes) for axis in (0, 1))
    with tempfile.TemporaryDirectory() as directory:
        a, b, mask = (Path(directory) / f"{name}.png" for name in ("a", "b", "mask"))
        for source, target in ((old, a), (new, b)):
            run(
                magick,
                coded(source),
                *("-alpha", "off", "-background", "#ff00ff", "-extent"),
                f"{width}x{height}",
                f"png24:{target}",
            )
        outside = []
        for image, other in ((a, b), (b, a)):
            # minus_src is "first minus second", clamped at zero.
            outside += [
                *("(", image, "(", other, "-morphology", "Dilate", "Square:1", ")"),
                *("-compose", "minus_src", "-composite", ")"),
                *("(", "(", other, "-morphology", "Erode", "Square:1", ")", image),
                *("-compose", "minus_src", "-composite", ")"),
            ]
        report = run(
            magick,
            *outside,
            *("-evaluate-sequence", "max", "-separate", "-evaluate-sequence", "max"),
            *("-threshold", COLOUR_TOLERANCE, "-write", mask),
            *("-format", "%[fx:round(mean*w*h)] %@\n", "-write", "info:-"),
            *("-scale", "12.5%", "-define", "convolve:scale=!"),
            *("-morphology", "Convolve", "Square:1"),
            *("-format", "%[fx:maxima]", "info:-"),
        ).split()
        changed, box, density = int(report[0]), report[1], float(report[2])
        result = {
            "old_size": list(sizes[0]),
            "new_size": list(sizes[1]),
            "changed_pixels": changed,
            "share": changed / (width * height),
            "density": density,
            "bbox": None,
            "diff": None,
        }
        if changed:
            size, x, y = box.split("+")
            result["bbox"] = [int(x), int(y), *map(int, size.split("x"))]
        result["failed"] = (
            sizes[0] != sizes[1]
            or result["share"] >= MAX_SHARE
            or density >= MAX_DENSITY
        )
        if result["failed"]:
            diff.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            run(
                magick,
                b,
                *("(", "-size", f"{width}x{height}", "xc:red", ")", mask),
                *("-composite", f"png24:{diff}"),
            )
            result["diff"] = str(diff)
    return result


def safe_name(name):
    path = PurePosixPath(name)
    if (
        path.is_absolute()
        or ".." in path.parts
        or path.suffix.lower() not in SUFFIXES
        or name == MANIFEST
    ):
        raise ValueError(f"unsafe screenshot path: {name}")
    return path


def write_images(artifacts, directory):
    """Store the screenshots embedded in a guest receipt; return name -> sha256."""
    images = {}
    for artifact in artifacts:
        name = artifact["path"]
        if PurePosixPath(name).suffix.lower() not in SUFFIXES:
            continue
        target = directory / safe_name(name)
        if "data" not in artifact:
            raise ValueError(f"the run did not return the image: {name}")
        data = base64.b64decode(artifact["data"], validate=True)
        if hashlib.sha256(data).hexdigest() != artifact["sha256"]:
            raise ValueError(f"image differs from its recorded hash: {name}")
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        target.write_bytes(data)
        target.chmod(0o600)
        images[name] = artifact["sha256"]
    if not images:
        raise ValueError("no screenshots recorded")
    return images


def read_manifest(directory):
    manifest = json.loads((directory / MANIFEST).read_text(encoding="utf-8"))
    if manifest["version"] != 1 or not manifest["images"]:
        raise ValueError("unsupported or empty baseline manifest")
    for name, digest in manifest["images"].items():
        image = directory / safe_name(name)
        if not image.is_file():
            raise ValueError(f"baseline image is missing: {name}")
        # compare() trusts these hashes to skip identical images.
        if hashlib.sha256(image.read_bytes()).hexdigest() != digest:
            raise ValueError(f"baseline image was modified: {name}")
    return manifest


def record(artifacts, directory, profile, source):
    """Write a private baseline, replacing only an earlier baseline."""
    directory = Path(directory).expanduser().absolute()
    if (
        directory.exists()
        and not (directory / MANIFEST).is_file()
        and (not directory.is_dir() or any(directory.iterdir()))
    ):
        raise ValueError(f"not a baseline directory, not replacing: {directory}")
    directory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".baseline-", dir=directory.parent))
    try:
        images = write_images(artifacts, staging)
        manifest = staging / MANIFEST
        manifest.write_text(
            json.dumps(
                {
                    "version": 1,
                    "profile": profile,
                    "source": source,
                    "images": images,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        manifest.chmod(0o600)
        if directory.exists():
            shutil.rmtree(directory)
        staging.rename(directory)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return len(images)


def compare(artifacts, baseline, output, magick):
    """Compare a run's screenshots with a baseline directory."""
    expected = read_manifest(baseline)["images"]
    actual_directory = output / "actual"
    actual = write_images(artifacts, actual_directory)
    shared = expected.keys() & actual.keys()
    differing = sorted(name for name in shared if expected[name] != actual[name])

    def one(name):
        diff = output / "diff" / Path(name).with_suffix(".png")
        metrics = compare_images(magick, baseline / name, actual_directory / name, diff)
        return {"path": name, **metrics}

    with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 1)) as pool:
        results = list(pool.map(one, differing))
    return {
        "output": str(output),
        "identical": len(shared) - len(differing),
        "tolerated": [entry for entry in results if not entry["failed"]],
        "changed": [entry for entry in results if entry["failed"]],
        "added": sorted(actual.keys() - expected.keys()),
        "removed": sorted(expected.keys() - actual.keys()),
    }


def summary(result):
    lines = [
        f"{result['identical']} identical, {len(result['tolerated'])} within tolerance, "
        f"{len(result['changed'])} changed, {len(result['added'])} added, "
        f"{len(result['removed'])} removed"
    ]
    for entry in result["changed"]:
        size = (
            f"size {'x'.join(map(str, entry['old_size']))} -> "
            f"{'x'.join(map(str, entry['new_size']))}, "
            if entry["old_size"] != entry["new_size"]
            else ""
        )
        lines.append(
            f"changed {entry['path']}: {size}{entry['share']:.3%} of pixels, "
            f"densest window {entry['density']:.1%}, box x,y,w,h={entry['bbox']}, "
            f"diff {entry['diff']}"
        )
    lines += [
        f"{kind} {name}" for kind in ("added", "removed") for name in result[kind]
    ]
    return "\n".join(lines)
