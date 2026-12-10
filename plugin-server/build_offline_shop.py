"""Package the shop as browser files that can be opened without a web server."""

import argparse
import shutil
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from build_shop_bootstrap import build as build_data

HERE = Path(__file__).resolve().parent
SHOP = HERE / "public" / "shop"
FOLDER = "有点东西-离线版"
ASSETS = ("brand-mark.svg", "brand-wordmark.svg", "shop.css", "catalog.css", "detail.css", "shop.js", "shop-feedback.js", "shop-services.js")


def offline_html(name):
    def local_link(match):
        attribute, tail = match.groups()
        parsed = urlsplit(tail)
        if parsed.path:
            target = "./" + parsed.path
        else:
            target = "index.html"
            if parsed.query or parsed.fragment:
                target += "#/" + parsed.fragment
                if parsed.query:
                    target += "?" + parsed.query
        return f'{attribute}="{target}"'

    page = (SHOP / name).read_text(encoding="utf-8")
    page = re.sub(r'\b(href|src|action)="/shop/([^"]*)"', local_link, page)
    if name == "index.html":
        entry = '<script src="./shop.js" defer></script>'
        if page.count(entry) != 1:
            raise ValueError("Expected one storefront entry script")
        page = page.replace('<html lang="zh-CN">', '<html lang="zh-CN" data-offline-shop>')
        page = page.replace(entry, '<script src="./offline-shop-events.js" defer></script>\n  ' + entry)
    return page


REPORT_LINK = """<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><title>广告记录 · 有点东西</title>
<meta http-equiv="refresh" content="0;url=index.html#analytics">
<a href="index.html#analytics">查看广告记录</a></html>
"""

INSTRUCTIONS = """用浏览器打开此文件夹中的 index.html 即可选购。
请将图片、脚本和网页放在原来的目录结构中。需要移动时，请移动整个文件夹。

广告记录.html 可查看和导出当前浏览器在此文件位置记录的广告访问及后续选购行为。
要汇总不同设备的数据，请分别导出 CSV。移动文件夹或清理浏览器数据前也请先导出。
"""


def entries():
    data = build_data(SHOP)
    files = {name: SHOP / name for name in ASSETS}
    files["offline-shop-events.js"] = HERE / "offline-shop-events.js"
    fonts = SHOP / "fonts"
    files.update({p.relative_to(SHOP).as_posix(): p for p in fonts.iterdir() if p.is_file()})
    for base, pattern in ((SHOP / "images", "*.webp"), (data, "*.js")):
        files.update({p.relative_to(SHOP).as_posix(): p for p in base.rglob(pattern)})
    texts = {name: offline_html(name) for name in ("index.html", "image-credits.html")}
    texts.update({"广告记录.html": REPORT_LINK, "使用说明.txt": INSTRUCTIONS})
    return files, texts


def build_directory(output):
    files, texts = entries()
    for name, source in files.items():
        target = output / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and source.read_bytes() == target.read_bytes():
            continue
        shutil.copyfile(source, target)
    # Publish the shell last so it always points to available files.
    for name, value in sorted(texts.items(), key=lambda item: item[0] == "index.html"):
        (output / name).write_text(value, encoding="utf-8")


def default_directory(downloads):
    # File-based attribution uses the entry's original pathname as part of its storage key.
    previous = downloads / "岸集商城-离线版"
    return previous if (previous / "index.html").is_file() else downloads / FOLDER


def build(output):
    files, texts = entries()
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=output.parent, delete=False) as temporary:
        temp = Path(temporary.name)
    try:
        with ZipFile(temp, "w", compression=ZIP_DEFLATED) as archive:
            for name, content in texts.items():
                archive.writestr(f"{FOLDER}/{name}", content)
            for name, source in sorted(files.items()):
                mode = ZIP_STORED if name.endswith(".webp") else ZIP_DEFLATED
                archive.write(source, f"{FOLDER}/{name}", compress_type=mode)
        temp.replace(output)
    finally:
        temp.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("output", nargs="?", type=Path, help="Destination ZIP file")
    group.add_argument("--directory", type=Path, help="Exact folder to create or refresh in place")
    args = parser.parse_args()
    if args.output:
        build(args.output)
    else:
        directory = args.directory or default_directory(Path.home() / "Downloads")
        build_directory(directory)
        print(directory / "index.html")
