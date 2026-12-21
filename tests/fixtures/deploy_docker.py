#!/usr/bin/env python3
"""Docker fixture for deployment orchestration; never connects to a daemon."""

import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
log_path = Path(os.environ["DEPLOY_TEST_LOG"])
with log_path.open("a") as log:
    log.write(json.dumps(args) + "\n")
failure = os.environ.get("DEPLOY_TEST_FAIL", "")
if args[:1] == ["exec"] and failure == "busy":
    sys.exit(1)
if args[:1] == ["info"]:
    if failure == "daemon":
        sys.exit(23)
    if "--format" in args:
        print("linux/x86_64" if failure == "architecture" else "linux/aarch64")
elif args == ["compose", "version"]:
    if failure == "plugin":
        sys.exit(23)
elif args == ["compose", "up", "--help"]:
    print("" if failure == "unsupported" else "--wait --wait-timeout")
elif args[:1] == ["compose"]:
    stage = next((s for s in ("config", "build", "up", "exec", "ps") if s in args), "")
    if stage == "up" and "--wait" in args:
        stage = "wait"
    if stage and stage == failure:
        sys.exit(23)
    if stage == "ps" and "--format" in args:
        print(os.environ.get("DEPLOY_TEST_CONTAINERS", ""))
    if stage == "exec":
        sys.stdin.read()
