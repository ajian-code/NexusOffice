#!/usr/bin/env python3
"""Pin, test and switch the official ONLYOFFICE Docs image used by this workspace."""

import argparse
import fcntl
import os
import re
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

from tools.office_proof import verify_downloads

ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "compose.yaml"
UPSTREAM = "onlyoffice/documentserver"
REPO = f"docker.m.daocloud.io/{UPSTREAM}"
TAG = r"(?:latest|[0-9]+(?:\.[0-9]+){1,3}(?:-[0-9]+)?)"
REF = rf"{re.escape(REPO)}:{TAG}@sha256:[a-f0-9]{{64}}"
PIN = re.compile(rf"^    image: ({REF})(?:\n    # previous: ({REF}))?$", re.M)
COMPOSE = ["docker", "compose", "--project-directory", str(ROOT)]
LIVE = [*COMPOSE, "-p", "nexus_office", "-f", str(CONFIG)]
UP = ["up", "-d", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "300"]
IDLE = """
import sys
from pathlib import Path
from nexus.database import connect_database
from nexus.database_switch import check_idle
if not check_idle(connect_database(Path('/data'))):
    sys.exit("有编辑会话、文档锁或保存异常，请处理后再切换。")
"""


def run(*args, capture=False, env=None):
    return subprocess.run(
        args, cwd=ROOT, env=env, check=True, text=True, stdout=subprocess.PIPE if capture else None
    ).stdout


def resolve(tag):
    if not re.fullmatch(TAG, tag):
        raise ValueError("请指定 latest 或官方数字版本号")
    name = f"{UPSTREAM}:{tag}"
    manifest = run("docker", "buildx", "imagetools", "inspect", name, capture=True)
    digest = re.search(r"^Digest:\s+(sha256:[0-9a-f]{64})$", manifest, re.M)
    if not digest:
        raise ValueError("无法确定官方镜像摘要")
    return f"{REPO}:{tag}@{digest[1]}"


def pinned(source, candidate):
    if len(PIN.findall(source)) != 1 or not re.fullmatch(REF, candidate):
        raise ValueError("请检查 compose.yaml 中的 ONLYOFFICE 镜像配置")
    return PIN.sub(rf"    image: {candidate}\n    # previous: \g<1>", source)


def verify(source, image):
    run("node", "--input-type=module", "-e", 'await import("playwright")')
    if subprocess.run(
        ["docker", "image", "inspect", image], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    ).returncode:
        run("docker", "pull", image)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)
        config = path / "compose.yaml"
        config.write_text(
            source.replace('ports: ["${OFFICE_PORT', 'ports: ["127.0.0.1:${OFFICE_PORT')
        )
        env = dict(
            os.environ,
            OFFICE_PORT="19161",
            ADMIN_USERNAME="admin",
            ADMIN_PASSWORD=secrets.token_hex(20),
            ONLYOFFICE_JWT_SECRET=secrets.token_hex(32),
        )
        project = "nexus_office_test_" + secrets.token_hex(6)
        cmd = [*COMPOSE, "-p", project, "--env-file", os.devnull, "-f", str(config)]
        print("正在独立数据卷中验证", image, flush=True)
        try:
            run(*cmd, *UP, env=env)
            run(
                *cmd,
                "exec",
                "-T",
                "editor",
                "dpkg-query",
                "-W",
                "onlyoffice-documentserver",
                env=env,
            )
            run(
                *cmd,
                "exec",
                "-T",
                "editor",
                "python3",
                "-B",
                "/opt/prepare-editors.py",
                "--check",
                env=env,
            )
            run(
                "node",
                "tools/office_browser.mjs",
                tmp,
                env=dict(os.environ, OFFICE_TEST_PASSWORD=env["ADMIN_PASSWORD"]),
            )
            verify_downloads(path)
            print("三种文档的双人编辑和下载内容校验通过。", flush=True)
        finally:
            run(*cmd, "down", "--volumes", "--timeout", "12", env=env)


def write_config(source):
    with tempfile.NamedTemporaryFile("w", dir=ROOT, delete=False) as file:
        file.write(source)
        os.fchmod(file.fileno(), CONFIG.stat().st_mode & 0o777)
    os.replace(file.name, CONFIG)


def switch(old, new):
    if CONFIG.read_text() != old:
        raise ValueError("验证期间配置已修改，取消切换")
    # Check once while online, then close the gap in which someone could have joined.
    check = ["server", "python", "-Bc", IDLE]
    run(*LIVE, "exec", "-T", *check)
    try:
        run(*LIVE, "stop", "server")
        run(*LIVE, "run", "--rm", "--no-deps", "-T", *check)
    except (OSError, KeyboardInterrupt, subprocess.CalledProcessError):
        run(*LIVE, "start", "server")
        raise
    try:
        write_config(new)
        run(*LIVE, *UP)
    except (OSError, KeyboardInterrupt, subprocess.CalledProcessError):
        print("切换未完成，正在恢复原配置。", file=sys.stderr)
        write_config(old)
        run(*LIVE, *UP)
        raise


def main():
    parser = argparse.ArgumentParser(description="检查、隔离验证及更新 ONLYOFFICE Docs")
    parser.add_argument("action", choices=["check", "verify", "update", "rollback"])
    parser.add_argument("tag", nargs="?", help="默认跟踪 latest，verify 默认验证当前版本")
    args = parser.parse_args()
    source = CONFIG.read_text()
    if len(PIN.findall(source)) != 1:
        raise ValueError("未找到唯一的 ONLYOFFICE 镜像配置")
    current, previous = PIN.findall(source)[0]
    print("当前固定镜像", current, flush=True)
    if args.action == "verify" and not args.tag:
        verify(source, current)
        return
    if args.action == "rollback":
        if args.tag or not previous:
            raise ValueError("回退不接受版本参数，且需要有上一次成功切换的记录")
        target = previous
    else:
        target = resolve(args.tag or "latest")
    print("目标镜像", target, flush=True)
    same = current.split("@")[1] == target.split("@")[1]
    if args.action == "check" or (same and args.action != "verify"):
        print("摘要相同，无需切换。" if same else "发现不同版本，尚未切换。")
        return
    candidate = pinned(source, target)
    verify(candidate, target)
    if args.action != "verify":
        container = run(*LIVE, "ps", "-q", "editor", capture=True).strip()
        active = run("docker", "inspect", "--format", "{{.Config.Image}}", container, capture=True)
        if active.strip().split("@")[-1] != current.split("@")[1]:
            raise ValueError("运行中的镜像与配置不一致，取消切换")
        switch(source, candidate)
        print("切换完成", target)


if __name__ == "__main__":
    try:
        with open(__file__) as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            main()
    except BlockingIOError:
        sys.exit("已有升级或验证正在执行")
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
