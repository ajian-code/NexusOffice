"""Reuse the portable output of ONLYOFFICE's font, theme and static-gzip tools."""

import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

ROOT = Path("/var/www/onlyoffice/documentserver")
BIN = Path("server/FileConverter/bin")
IMAGES = Path("sdkjs/common/Images")
THEMES = Path("sdkjs/slide/themes")
INDEX = Path("sdkjs/common/AllFonts.js")
CONVERTER_INDEX = BIN / "AllFonts.js"
INDICES = (INDEX, CONVERTER_INDEX, BIN / "font_selection.bin")
HEADERS = Path("fonts/headers.bin")
HEADER_SIZE = 32
STATIC = ("web-apps", "sdkjs", "sdkjs-plugins", "dictionaries")
CONFIG = Path("/etc/nginx/includes/ds-docservice.conf")
CACHE = Path("/opt/prebuilt/office.zip")
STAMP = Path("/tmp/office-start/assets.key")
CUSTOM = Path("/usr/share/fonts/truetype/custom")
API = Path("web-apps/apps/api/documents/api.js.gz")


def font_files(folder):
    return sorted(
        p for p in folder.rglob("*") if p.suffix.lower() in {".ttf", ".ttc", ".otf", ".otc"}
    )


def gzip_enabled():
    return any(line.strip() == "gzip_static on;" for line in CONFIG.read_text().splitlines())


def fingerprint():
    version = subprocess.check_output(["dpkg-query", "-W", "onlyoffice-documentserver"])
    result = hashlib.sha256(version)
    for folder in (Path("/usr/share/fonts"), ROOT / "core-fonts"):
        for path in font_files(folder):
            result.update(str(path).encode())
            with path.open("rb") as src:
                result.update(hashlib.file_digest(src, "sha256").digest())
    return result.hexdigest().encode()


def font_sources(converter, browser):
    def files(index):
        value = index.partition('window["__fonts_files"] = ')[2].lstrip()
        return json.JSONDecoder().raw_decode(value)[0]

    # Browser IDs are a permutation, not the position in the converter index.
    ids = files(browser)
    paths = [Path(name) for name in files(converter)]
    if sorted(ids) != [f"{i:03}" for i in range(len(paths))]:
        raise ValueError("Invalid web font IDs")
    allowed = set(font_files(Path("/usr/share/fonts")) + font_files(ROOT / "core-fonts"))
    if not paths or not set(paths) <= allowed:
        raise ValueError("Unknown font source")
    return [path for _, path in sorted(zip(ids, paths, strict=True))]


def font_headers():
    # Check the native output byte for byte before dropping any shared data.
    headers = bytearray()
    for i, path in enumerate(
        font_sources((ROOT / CONVERTER_INDEX).read_text(), (ROOT / INDEX).read_text())
    ):
        web = (ROOT / f"fonts/{i:03}").read_bytes()
        if len(web) < HEADER_SIZE or web[HEADER_SIZE:] != path.read_bytes()[HEADER_SIZE:]:
            raise ValueError(f"Unexpected web font format: {path.name}")
        headers.extend(web[:HEADER_SIZE])
    return headers


def restore_font(i, path, header):
    target = ROOT / f"fonts/{i:03}"
    data = header + path.read_bytes()[HEADER_SIZE:]
    target.write_bytes(data)
    target.with_suffix(".gz").write_bytes(gzip.compress(data, compresslevel=1, mtime=0))


def portable(path):
    if path in INDICES or path.parent == IMAGES and "thumbnail" in path.name:
        return True
    if THEMES in path.parents and path.relative_to(THEMES).parts[0].startswith("theme"):
        return True
    if path == HEADERS:
        return True
    # Uncached dictionaries and optional editors keep their original image files.
    if path.parts[0] == "dictionaries" and not str(path).startswith(
        ("dictionaries/en_US/", "dictionaries/en_GB/", "dictionaries/zh_")
    ):
        return False
    if path.parts[:2] in {("sdkjs", "pdf"), ("sdkjs", "visio")}:
        return False
    return path.parts[0] in STATIC and path.suffix == ".gz" and path != API


def export():
    key = fingerprint()
    if STAMP.read_bytes() != key or not gzip_enabled():
        raise SystemExit("Restart the editor and wait for health before exporting")
    bundled = set((CUSTOM / "bundled.txt").read_text().splitlines())
    if any(p.relative_to(CUSTOM).as_posix() not in bundled for p in font_files(CUSTOM)):
        raise SystemExit("Only bundled fonts may be included in the portable cache")
    if not (ROOT / INDEX.with_suffix(".js.gz")).exists() or not (ROOT / "fonts/000.gz").exists():
        raise SystemExit("Wait for editor health before exporting")
    paths = [CONVERTER_INDEX, BIN / "font_selection.bin"]
    for folder in STATIC:
        for path in (ROOT / folder).rglob("*"):
            name = path.relative_to(ROOT)
            if portable(name) and path.is_file() and not path.is_symlink():
                paths.append(name)
    with ZipFile(sys.stdout.buffer, "w") as out:
        out.comment = key
        out.writestr(str(HEADERS), font_headers())
        for name in sorted(paths):
            method = ZIP_STORED if name.suffix == ".gz" else ZIP_DEFLATED
            out.write(ROOT / name, str(name), method)


def restore(key):
    with ZipFile(CACHE) as archive:
        if key != archive.comment:
            return False
        paths = [Path(name) for name in archive.namelist()]
        if not all(p in paths for p in (*INDICES, HEADERS, THEMES / "themes.js")):
            return False
        for p in paths:
            if not p.parts or ".." in p.parts or p.is_absolute() or not portable(p):
                return False
        headers = archive.read(str(HEADERS))
        fonts = font_sources(
            archive.read(str(CONVERTER_INDEX)).decode("utf-8"),
            archive.read(str(INDEX)).decode("utf-8"),
        )
        if len(headers) != HEADER_SIZE * len(fonts):
            return False
        (ROOT / "fonts").mkdir(exist_ok=True)
        with ThreadPoolExecutor(max_workers=4) as pool:
            tasks = [
                pool.submit(restore_font, i, font, headers[i * HEADER_SIZE : (i + 1) * HEADER_SIZE])
                for i, font in enumerate(fonts)
            ]
            for p in paths:
                if p == HEADERS:
                    continue
                target = ROOT / p
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(str(p)) as src, target.open("wb") as dest:
                    shutil.copyfileobj(src, dest, 1024 * 1024)
            for task in tasks:
                task.result()
    # V8 bytecode is host-specific. Always build it against the current renderer.
    env = dict(os.environ, LD_LIBRARY_PATH=str(ROOT / BIN))
    subprocess.run([ROOT / BIN / "x2t", "-create-js-cache"], env=env, check=True)
    config = CONFIG.read_text().replace("# gzip_static on;", "gzip_static on;")
    CONFIG.write_text(config)
    return gzip_enabled()


def start():
    try:
        key = fingerprint()
        STAMP.write_bytes(key)
        ready = restore(key)
    except (OSError, BadZipFile, EOFError, ValueError, subprocess.CalledProcessError) as exc:
        print("Prebuilt assets unavailable:", type(exc).__name__, flush=True)
        ready = False
    if not ready and gzip_enabled():
        # A restarted container can retain a previous successful health marker.
        CONFIG.write_text(CONFIG.read_text().replace("gzip_static on;", "# gzip_static on;"))
    print("Prebuilt assets loaded" if ready else "Generating native assets", flush=True)
    os.environ["GENERATE_FONTS"] = "false" if ready else "true"
    command = "/app/ds/run-document-server.sh"
    os.execv(command, [command])


if __name__ == "__main__":
    if "--export" in sys.argv:
        export()
    else:
        start()
