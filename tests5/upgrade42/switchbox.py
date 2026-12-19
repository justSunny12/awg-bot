"""Части переключения над временным корнем: система и общие функции awg-bot.sh — подставные, вызовы — в журнале."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from tests5.kit.arch import ROOT
from tests5.kit.shell import brew_tool, fake_cmd
from tests5.kit.shkit import rewrite

U42, ENV = "/var/lib/awg-u42", "/opt/awg-bot/.venvs/new"
UNITS = "/etc/systemd/system"
HEAD = '''
set -euo pipefail
INSTALL_DIR="{root}/opt/awg-bot"; DATA_DIR="{root}/var/lib/awg-bot"; ETC_DIR="{root}/etc/awg-bot"; CORE_CONF="$ETC_DIR/core"
SELF_LINK="{root}/usr/local/bin/awg-bot"; AGENT_USER=awg-agent; UNIT_PATH="{root}/etc/systemd/system/awg-bot.service"
log() {{ echo "LOG $*"; }}; warn() {{ echo "WARN $*"; }}; die() {{ echo "DIE $*"; exit 1; }}
install_dir_open() {{ :; }}; venv_switch() {{ ln -sfn "$1" "$INSTALL_DIR/venv"; }}; venv_prune() {{ :; }}
. "{lib}/upgrade42-switch.sh"
'''


class Box:
    def __init__(self, tmp: Path) -> None:
        tmp = Path(os.path.realpath(tmp))
        self.root, self.bin, self.lib, self.log = tmp / "fs", tmp / "bin", tmp / "lib", tmp / "calls"
        for d in (self.bin, self.lib, self.at(U42) / "stage", self.at("/opt/awg-bot/install"), self.at(UNITS), self.at("/usr/local/bin")):
            d.mkdir(parents=True)
        (self.bin / "bash").symlink_to(brew_tool("bash") or "/usr/bin/bash")
        for name in ("systemctl", "nft", "ss", "sleep"):
            fake_cmd(self.bin / name, f'echo "{name} $*" >> "{self.log}"\n[ "{name}" != nft ] || [ "$1" != -f ] || cat >> "{self.log}"\n'
                                      f'[ "{name}" != ss ] || cat "{tmp}/ss"\n')
        (tmp / "ss").write_text("LISTEN 0 128 0.0.0.0:2222 0.0.0.0:*\n")
        self.ss = tmp / "ss"
        for part in ("", "-prev", "-back", "-old", "-net", "-switch"):
            text = (ROOT / "install/lib" / f"upgrade42{part}.sh").read_text(encoding="utf-8")
            (self.lib / f"upgrade42{part}.sh").write_text(rewrite(text, self.root), encoding="utf-8")

    def at(self, path: str) -> Path:
        return self.root / path.lstrip("/")

    def put(self, path: str, text: str) -> Path:
        self.at(path).parent.mkdir(parents=True, exist_ok=True)
        self.at(path).write_text(text, encoding="utf-8")
        return self.at(path)

    def script(self, name: str) -> None:
        self.put(f"/opt/awg-bot/install/{name}", f'echo "{name} $*" >> "{self.log}"\nenv | grep -E "^(CLIENT|ADMIN|AWG_IF|DNS_T|LINK|LAN|PEER|RES|GATEWAY|HOST_C)" | sort >> "{self.log}"\n')

    def calls(self) -> str:
        return self.log.read_text().replace(str(self.root), "") if self.log.exists() else ""

    def run(self, body: str) -> tuple[int, str]:
        env = {"PATH": f"{self.bin}:/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL": "en_US.UTF-8" if os.uname().sysname == "Darwin" else "C.UTF-8"}
        got = subprocess.run([str(self.bin / "bash"), "-c", HEAD.format(root=self.root, lib=self.lib) + body], env=env,
                             capture_output=True, text=True, timeout=60)
        assert "unbound" not in got.stderr and "syntax" not in got.stderr, got.stderr
        return got.returncode, got.stdout.replace(str(self.root), "")
