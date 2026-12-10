"""Install and run the local catalog model on an Apple Silicon Mac."""

import argparse
import fcntl
import hashlib
import json
import os
import platform
import plistlib
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory


STATE = Path.home() / "Library/Application Support/ADS/local-model"
RELEASE = "b13132"
ARCHIVE = f"llama-{RELEASE}-bin-macos-arm64.tar.gz"
ARCHIVE_URL = f"https://github.com/ggml-org/llama.cpp/releases/download/{RELEASE}/{ARCHIVE}"
# GitHub release asset digest and the original Qwen repository's Git LFS object ID.
ARCHIVE_SHA = "32af61fb235f2cced4a291977c425926884e6f2dc59bdd72017fa8285cabe7db"
WEIGHTS = "qwen2.5-0.5b-instruct-q4_k_m.gguf"
MODEL_REV = "9217f5db79a29953eb74d5343926648285ec7e67"
MODEL_URL = f"https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/{MODEL_REV}/{WEIGHTS}"
MODEL_SHA = "74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db"
ALIAS = "qwen2.5-0.5b-instruct"
HOST, PORT = "127.0.0.1", 8128
BASE_URL = f"http://{HOST}:{PORT}/v1"
LABEL = "uno.kyan.ads.local-model"
LAUNCHCTL = "/bin/launchctl"
LOCAL_HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def sha256_stream(source, target=None):
    digest = hashlib.sha256()
    for chunk in iter(lambda: source.read(1024 * 1024), b""):
        digest.update(chunk)
        if target:
            target.write(chunk)
    return digest.hexdigest()


def fetch_verified(filename, url, expected):
    destination = STATE / filename
    if destination.is_file():
        with destination.open("rb") as source:
            if sha256_stream(source) == expected:
                return destination
    print(f"正在下载并校验 {filename}", flush=True)
    request = urllib.request.Request(url, headers={"User-Agent": "ADS-local-model/1"})
    with NamedTemporaryFile(dir=STATE, delete=False) as staged:
        temporary = Path(staged.name)
    try:
        with urllib.request.urlopen(request, timeout=60) as source, temporary.open("wb") as target:
            actual = sha256_stream(source, target)
        if actual != expected:
            raise RuntimeError(f"{filename} 的 SHA-256 校验失败，请重新运行安装")
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return destination


def install():
    archive = fetch_verified(ARCHIVE, ARCHIVE_URL, ARCHIVE_SHA)
    root = STATE / f"llama-{RELEASE}"
    binary = root / "llama-server"
    if not binary.is_file():
        with TemporaryDirectory(dir=STATE) as staging:
            subprocess.run(["/usr/bin/tar", "-xzf", str(archive), "-C", staging], check=True)
            fresh = Path(staging) / root.name
            previous = Path(staging) / "previous"
            if root.exists():
                root.rename(previous)
            try:
                fresh.rename(root)
            except OSError:
                if previous.exists():
                    previous.rename(root)
                raise
    return binary, fetch_verified(WEIGHTS, MODEL_URL, MODEL_SHA)


def ready():
    try:
        with LOCAL_HTTP.open(f"{BASE_URL}/models", timeout=1) as response:
            return any(row.get("id") == ALIAS for row in json.load(response)["data"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def is_listening():
    with socket.socket() as sock:
        sock.settimeout(1)
        return sock.connect_ex((HOST, PORT)) == 0


def check_inference():
    messages = [
        {"role": "system", "content": "选一件符合需求的商品，只输出序号。1 烘焙咖啡豆，2 无线鼠标。没有合适商品输出0。"},
        {"role": "user", "content": "我想买一个连接笔记本电脑的鼠标。"},
    ]
    payload = {"model": ALIAS, "messages": messages, "max_tokens": 4, "temperature": 0}
    request = urllib.request.Request(f"{BASE_URL}/chat/completions", data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
    with LOCAL_HTTP.open(request, timeout=20) as response:
        answer = json.load(response)["choices"][0]["message"]["content"].strip()
    if answer != "2":
        raise RuntimeError("合成选品验证未选中无线鼠标")
    print("合成选品验证通过，模型选中了无线鼠标")


def job_loaded(target):
    return subprocess.run([LAUNCHCTL, "print", target], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL).returncode == 0


def start(domain, target):
    if ready():
        return
    loaded = job_loaded(target)
    if not loaded and is_listening():
        raise RuntimeError(f"{HOST}:{PORT} 已被其他服务占用")
    binary, weights = install()
    plist = STATE / f"{LABEL}.plist"
    launch = {
        "Label": LABEL,
        "ProgramArguments": [
            str(binary), "--model", str(weights), "--alias", ALIAS,
            "--host", HOST, "--port", str(PORT), "--offline", "--no-webui", "--log-disable",
            "--ctx-size", "4096", "--parallel", "1", "--threads", "4", "--cache-ram", "64",
            "--top-k", "1", "--n-predict", "32",
        ],
        "RunAtLoad": True,
    }
    settings = plistlib.dumps(launch)
    if not plist.is_file() or plist.read_bytes() != settings:
        if loaded:
            subprocess.run([LAUNCHCTL, "bootout", target], check=True)
            loaded = False
        plist.write_bytes(settings)
    if loaded:
        subprocess.run([LAUNCHCTL, "kickstart", target], check=True)
    else:
        subprocess.run([LAUNCHCTL, "bootstrap", domain, str(plist)], check=True)
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if ready():
            return
        time.sleep(0.25)
    raise RuntimeError(f"模型未在 60 秒内就绪，请通过 launchctl print {target} 查看运行状态")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["install", "start", "status", "test", "stop"])
    args = parser.parse_args()
    if sys.platform != "darwin" or platform.machine() != "arm64":
        parser.error("本机模型运行器需要 Apple Silicon Mac")
    if args.action == "status":
        if ready():
            print(f"{ALIAS} 已就绪  {BASE_URL}")
            return 0
        print(f"模型服务未就绪  {BASE_URL}")
        return 1
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    domain = f"gui/{os.getuid()}"
    target = f"{domain}/{LABEL}"
    with (STATE / ".install.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if args.action == "install":
            install()
            print(f"模型与运行时已校验  {STATE}")
        elif args.action in {"start", "test"}:
            start(domain, target)
            print(f"{ALIAS} 已就绪  {BASE_URL}")
            if args.action == "test":
                check_inference()
        elif job_loaded(target):
            subprocess.run([LAUNCHCTL, "bootout", target], check=True)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit(f"本机模型操作失败：{error}")
