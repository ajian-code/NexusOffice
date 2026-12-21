"""Create the portable source bundle without credentials or user data."""

import argparse
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
CACHE = "prebuilt/office.zip"
FONTS = (ROOT / "fonts/bundled.txt").read_text(encoding="utf-8").splitlines()
if not FONTS or any(Path(n).name != n or Path(n).suffix not in {".ttf", ".ttc"} for n in FONTS):
    raise ValueError("Invalid bundled font list")
OPTIONAL_FILES = (CACHE, *(f"fonts/{name}" for name in FONTS))
FILES = (
    ".dockerignore",
    ".env.example",
    ".gitignore",
    "tools/package.py",
    "Dockerfile",
    "LICENSE",
    "README.md",
    "docs/guide.md",
    "docs/git.md",
    "fonts/README.md",
    "fonts/bundled.txt",
    "app.py",
    "compose.yaml",
    "deploy.cmd",
    "deploy.command",
    "deploy.sh",
    "office.py",
    "ops.sh",
    "requirements.txt",
    "package.json",
    "package-lock.json",
    "tools/office_browser.mjs",
    "tools/office_proof.py",
    "tools/prepare_editors.py",
    "tools/office_assets.py",
    "static/blank/empty.docx",
    "static/blank/empty.xlsx",
    "static/blank/empty.pptx",
    "originals/sample.docx",
    "originals/sample.xlsx",
    "originals/sample.pptx",
)


def refresh_assets():
    target = ROOT / CACHE
    target.parent.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as tmp:
        path = Path(tmp) / "office.zip"
        with path.open("wb") as output:
            subprocess.run(
                [
                    "docker",
                    "compose",
                    "exec",
                    "-T",
                    "editor",
                    "python3",
                    "-B",
                    "/opt/office-assets.py",
                    "--export",
                ],
                cwd=ROOT,
                stdout=output,
                check=True,
            )
        with ZipFile(path) as archive:
            if not archive.comment or archive.testzip():
                raise ValueError("Incomplete editor cache")
        path.replace(target)


def package(root=ROOT):
    target = root / "output/nexus_office.zip"
    target.parent.mkdir(exist_ok=True)
    files = [root / name for name in FILES]
    files.extend(root / name for name in OPTIONAL_FILES if (root / name).exists())
    for folder in ("static", "nexus", "templates", "onlyoffice"):
        files.extend(
            p
            for p in sorted((root / folder).rglob("*"))
            if p.is_file()
            and p.suffix in {".py", ".sql", ".js", ".mjs", ".css", ".svg", ".html", ".conf"}
        )
    for path in files:
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(root):
            raise ValueError(path)
    with ZipFile(target, "w", ZIP_DEFLATED) as archive:
        archive.mkdir("nexus_office/fonts/")
        for path in files:
            name = "nexus_office/" + path.relative_to(root).as_posix()
            archive.write(path, name, ZIP_STORED if path == root / CACHE else ZIP_DEFLATED)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--refresh-assets", action="store_true")
    if parser.parse_args().refresh_assets:
        refresh_assets()
    print(package())
