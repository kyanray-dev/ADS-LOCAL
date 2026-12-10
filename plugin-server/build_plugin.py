"""Build the local Chromium extension."""

import argparse
import fcntl
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


HERE = Path(__file__).resolve().parent
PLUGIN = HERE.parent / "plugin"
PACKAGES = {"local": "plugin-local.zip"}
DIRECTORIES = {"local": "local-extension"}


def build(output: Path, variant: str):
    manifest = json.loads((PLUGIN / "manifest.json").read_bytes())
    if variant not in PACKAGES:
        raise ValueError(f"Unknown extension variant: {variant}")
    files = [p for p in PLUGIN.iterdir() if p.suffix in {".js", ".html", ".css", ".json"}]
    files.extend(p for p in (PLUGIN / "icons").iterdir() if p.suffix in {".svg", ".png"})
    output.parent.mkdir(parents=True, exist_ok=True)
    unpacked = output.parent / DIRECTORIES[variant]
    with TemporaryDirectory(dir=output.parent) as tmp:
        staging = Path(tmp)
        package = staging / "release.zip"
        fresh = staging / "extension"
        with ZipFile(package, "w") as archive:
            for path in sorted(files):
                if path.name == "manifest.json":
                    content = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode()
                else:
                    content = path.read_bytes()
                entry = ZipInfo(path.relative_to(PLUGIN).as_posix())
                entry.external_attr = 0o100644 << 16
                archive.writestr(entry, content, compress_type=ZIP_DEFLATED)
        with ZipFile(package) as archive:
            archive.extractall(fresh)
        # Keep the directory Chrome loaded and the ZIP in sync across overlapping builds.
        previous = staging / "previous"
        lock = os.open(output.parent, os.O_RDONLY)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if unpacked.exists():
                unpacked.rename(previous)
            try:
                fresh.rename(unpacked)
                package.replace(output)
            except OSError:
                if unpacked.exists():
                    unpacked.rename(fresh)
                if previous.exists():
                    previous.rename(unpacked)
                raise
        finally:
            os.close(lock)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=PACKAGES, help="仅构建指定版本")
    parser.add_argument("--output", type=Path, help="指定单个版本的 ZIP 路径，解压目录建在同级")
    args = parser.parse_args()
    if args.output and not args.variant:
        parser.error("--output 需要同时指定 --variant")
    for variant in ([args.variant] if args.variant else PACKAGES):
        build(args.output or HERE / "downloads" / PACKAGES[variant], variant)
