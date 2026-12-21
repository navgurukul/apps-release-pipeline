"""Unpacks built release files so a secret scanner can read what ships to people.

  python -I tools/scan_build.py OUT_DIR PATH [PATH ...]

Each PATH is a file or a folder: an Android bundle or APK (.aab, .apk), a zip, a tarball (.tar.gz, .tgz,
.tar), a Windows installer (.exe, .msi), a macOS disk image (.dmg), or a folder such as a web build. Archives
are opened recursively (an APK inside a zip, a .app inside a tarball) up to a few levels deep. Binaries
(native libraries, executables, dex and Hermes bytecode) are kept as their printable strings in a
`.strings.txt` beside them, since a key compiled into a binary is still a plain string there. Then
gitleaks scans OUT_DIR (actions/scan-build).

What can't be opened is listed and fails the run, so a release never ships unscanned because its format
was new. 7z opens .exe, .msi and .dmg (p7zip, on GitHub's Ubuntu runners).
"""
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

MAX_DEPTH = 4
MIN_STRING = 8
ASCII = re.compile(rb"[\x20-\x7e]{%d,}" % MIN_STRING)
WIDE = re.compile(rb"(?:[\x20-\x7e]\x00){%d,}" % MIN_STRING)
ZIPS = {".aab", ".apk", ".zip", ".jar", ".aar", ".ipa", ".appx", ".msix", ".nupkg", ".whl"}
TARS = {".tar", ".tgz", ".gz", ".bz2", ".xz"}
SEVEN = {".exe", ".msi", ".dmg", ".7z", ".cab"}
# Files whose bytes are mostly code or data, kept as printable strings. Text files are scanned as they are.
BINARY_MAGIC = [b"\x7fELF", b"MZ", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xfe\xed\xfa\xcf", b"dex\n",
                b"\xc6\x1f\xbc\x03"]  # ELF, PE, Mach-O 64, fat Mach-O, Mach-O BE, dex, Hermes bytecode


def kind(path, depth=0):
    name = path.name.lower()
    if name.endswith((".tar.gz", ".tar.bz2", ".tar.xz")):
        return "tar"
    suffix = path.suffix.lower()
    if suffix in ZIPS:
        return "zip"
    if suffix in TARS:
        return "tar"
    if suffix in SEVEN and not (depth > 0 and suffix == ".exe"):  # an installer opens; a program inside it doesn't
        return "7z"
    return None


def is_binary(path):
    try:
        with open(path, "rb") as f:
            head = f.read(8)
            rest = f.read(4096)
    except OSError:
        return False
    if any(head.startswith(m) for m in BINARY_MAGIC):
        return True
    sample = head + rest
    return b"\x00" in sample and path.suffix.lower() not in {".txt", ".json", ".js", ".html", ".css", ".xml"}


def strings_of(path, dest):
    """Writes the printable ASCII and UTF-16LE strings of a binary, like `strings -n 8` with `-e S` and `-e l`."""
    data = path.read_bytes()
    found = [m.decode("ascii") for m in ASCII.findall(data)]
    found += [m.decode("utf-16-le") for m in WIDE.findall(data)]  # Windows binaries keep many strings so
    dest.write_text("\n".join(found), encoding="utf-8")


def safe_members(names, root):
    root = root.resolve()
    for n in names:
        target = (root / n).resolve()
        if root not in target.parents and target != root:
            raise ValueError(f"an archive member would land outside its folder: {n}")


def unpack(path, dest, problems, depth=0):
    k = kind(path, depth)
    dest.mkdir(parents=True, exist_ok=True)
    try:
        if k == "zip":
            with zipfile.ZipFile(path) as z:
                safe_members(z.namelist(), dest)
                z.extractall(dest)
        elif k == "tar":
            with tarfile.open(path) as t:
                safe_members(t.getnames(), dest)
                t.extractall(dest, filter="data")
        elif k == "7z":
            if not shutil.which("7z"):
                problems.append(f"{path.name}: 7z is not installed, so it can't be opened")
                return False
            r = subprocess.run(["7z", "x", "-y", "-bd", f"-o{dest}", str(path)], capture_output=True, text=True)
            # 7z exits 2 on a dmg's harmless "headers error" yet extracts it; judge by what came out.
            if r.returncode not in (0, 1, 2) or not any(dest.iterdir()):
                problems.append(f"{path.name}: 7z couldn't open it ({r.returncode}): {r.stderr.strip()[:300]}")
                return False
        else:
            return False
    except (zipfile.BadZipFile, tarfile.TarError, ValueError, OSError) as e:
        problems.append(f"{path.name}: {e}")
        return False
    return True


def walk(root, depth, problems):
    for path in sorted(p for p in root.rglob("*") if p.is_file() and not p.is_symlink()):
        if path.name.endswith(".strings.txt"):
            continue
        if kind(path, depth) and depth < MAX_DEPTH:
            inner = path.with_name(path.name + ".unpacked")
            # Top level: a release file that can't be opened is an error. Deeper: a file that only looks like
            # an archive (a .gz font, a resource named .exe) is scanned as its strings instead.
            tried = problems if depth == 0 else []
            if unpack(path, inner, tried, depth):
                walk(inner, depth + 1, problems)
                path.unlink()
                continue
            shutil.rmtree(inner, ignore_errors=True)
        if is_binary(path):
            strings_of(path, path.with_name(path.name + ".strings.txt"))
            path.unlink()


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    problems = []
    count = 0
    for i, arg in enumerate(sys.argv[2:]):
        src = Path(arg)
        if not src.exists():
            problems.append(f"{arg}: not found")
            continue
        dest = out / f"{i}-{src.name}"
        if src.is_dir():
            shutil.copytree(src, dest, symlinks=False, ignore_dangling_symlinks=True)
        else:
            dest.mkdir(parents=True)
            shutil.copy2(src, dest / src.name)
        count += 1
        walk(dest, 0, problems)
    files = sum(1 for p in out.rglob("*") if p.is_file())
    print(f"Unpacked {count} input(s) into {files} files to scan.")
    if problems:
        for p in problems:
            print(f"::error::Couldn't open {p}")
        sys.exit("Some release files couldn't be opened, so they weren't scanned. Nothing is published.")


if __name__ == "__main__":
    main()
