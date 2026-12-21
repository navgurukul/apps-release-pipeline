"""Checks on a built Android bundle before it goes to Play, from Ella's (ella_mobile app/tool/page_size_check.py
and app_size.py). Each runs when the app's row turns it on (`bundle` in registry/apps.toml):

  page_16k         every 64-bit native library loads on phones with 16 KB memory pages. From 1 Feb 2027 Play
                   refuses an update with one that doesn't, and such a library can crash the app at start.
  download_mb_max  what Play sends an arm64 phone (the bundle's base with that phone's libraries, each file
                   deflated as a download is: an estimate) stays within the limit. Without a limit it is reported.
  required         files that must be in the bundle (glob patterns), such as a voice model fetched at build
                   time: a bundle without them would build and install, and not work.

  python -I tools/bundle_check.py app.aab --repo navgurukul/crumbs [--summary summary.md]

Exits 1 when a check fails, so nothing is uploaded.
"""
import argparse
import fnmatch
import re
import struct
import sys
import zipfile
import zlib
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kit import app_for, load_registry  # noqa: E402

PAGE = 16 * 1024
WIDE_ABIS = ("arm64-v8a", "x86_64")
PT_LOAD = 1
MB = 1_000_000
ABI = "arm64-v8a"
NOT_SENT = ("BUNDLE-METADATA/", "META-INF/", "BundleConfig.pb")


def load_alignments(data):
    """Each loadable segment's alignment in an ELF file (raises ValueError for anything else)."""
    if data[:4] != b"\x7fELF":
        raise ValueError("not a native library (no ELF header)")
    wide = {1: False, 2: True}.get(data[4]) if len(data) > 5 else None
    order = {1: "<", 2: ">"}.get(data[5]) if len(data) > 5 else None
    if wide is None or order is None:
        raise ValueError("an ELF header this check can't read")
    # 64-bit and 32-bit headers differ in where the segment table's offset and its entries' size and count
    # are, the smallest entry, where an entry keeps its alignment, and the size of an offset or alignment.
    at, sizes_at, smallest, align_at, word = (0x20, 0x36, 56, 48, "Q") if wide else (0x1C, 0x2A, 32, 28, "I")
    try:
        offset, = struct.unpack_from(order + word, data, at)
        entry_size, count = struct.unpack_from(order + "HH", data, sizes_at)
        if entry_size < smallest:
            raise ValueError("a damaged ELF header")
        found = []
        for n in range(count):
            entry = offset + n * entry_size
            if entry + entry_size > len(data):
                raise ValueError("a damaged ELF header (its segment table runs past the end)")
            kind, = struct.unpack_from(order + "I", data, entry)
            if kind == PT_LOAD:
                found.append(struct.unpack_from(order + word, data, entry + align_at)[0])
    except struct.error:
        raise ValueError("a damaged ELF header") from None
    if not found:
        raise ValueError("no loadable segments")
    return found


def page_problems(z):
    """Problems with 64-bit libraries for 16 KB pages, and how many passed."""
    problems, passed = [], 0
    for info in z.infolist():
        parts = PurePosixPath(info.filename).parts
        if not (info.filename.endswith(".so") and len(parts) >= 3 and parts[-3] == "lib" and parts[-2] in WIDE_ABIS):
            continue
        try:
            least = min(load_alignments(z.read(info)))
        except ValueError as e:
            problems.append(f"{info.filename}: {e}")
            continue
        if least < PAGE:
            problems.append(f"{info.filename}: a segment is aligned to {least} bytes, so it was built for 4 KB pages. "
                            "Build it with NDK r28 or later, or use a version of its package built that way.")
        else:
            passed += 1
    return problems, passed


def sent_to(name, abi):
    if name.endswith("/") or name.startswith(NOT_SENT) or not name.startswith("base/"):
        return False
    lib = re.match(r"base/lib/([^/]+)/", name)
    return lib is None or lib.group(1) == abi


def download_bytes(z, abi=ABI):
    """What Play sends a phone of the ABI, each file deflated as a download is (an estimate)."""
    total = 0
    for info in z.infolist():
        if sent_to(info.filename, abi):
            total += len(zlib.compress(z.read(info), 6))
    return total


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("bundle")
    p.add_argument("--repo", required=True)
    p.add_argument("--registry", default="")
    p.add_argument("--summary", default="")
    a = p.parse_args(argv)
    cfg = app_for(load_registry(a.registry or None), a.repo).get("bundle") or {}
    lines, problems = [], []
    try:
        z = zipfile.ZipFile(a.bundle)
    except (OSError, zipfile.BadZipFile) as e:
        print(f"::error::{a.bundle} can't be read as an app bundle ({e}). Nothing was uploaded.")
        return 1
    with z:
        names = z.namelist()
        if cfg.get("page_16k"):
            bad, passed = page_problems(z)
            problems += bad
            lines.append(f"16 KB pages: {passed} libraries for 64-bit phones ready" + (", some not" if bad else ""))
        for pattern in cfg.get("required", []):
            if not any(fnmatch.fnmatch(n, pattern) for n in names):
                problems.append(f"nothing in the bundle matches {pattern}")
        if cfg.get("required"):
            lines.append(f"required files: {len(cfg['required'])} pattern(s) checked")
        size = download_bytes(z) / MB
        limit = cfg.get("download_mb_max")
        lines.append(f"download for an {ABI} phone: about {size:.1f} MB" + (f" (limit {limit} MB)" if limit else ""))
        if limit and size > limit:
            problems.append(f"the download is about {size:.1f} MB, over the {limit} MB limit. Make it smaller, or raise "
                            "download_mb_max in the app's row in the same change, saying why.")
    for line in lines:
        print(line)
    if a.summary:
        with open(a.summary, "a", encoding="utf-8") as f:
            f.write("### The bundle\n\n" + "\n".join(f"- {l}" for l in lines + [f"**{x}**" for x in problems]) + "\n")
    if problems:
        for x in problems:
            print(f"::error::{x}")
        print("The bundle failed its checks, so nothing was uploaded.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
