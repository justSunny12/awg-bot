"""Замок установки (fd 9) не достаётся пользователю части и там, где root зовёт `runuser` мимо `part_run`:
правка настройки (`yaml_set`) и копирование шаблонов настроек (`seed_conf`). Процесс части, переживший команду,
держал бы замок за root.
"""
from __future__ import annotations

import subprocess

import pytest

from tests5.kit.shell import flat, sh_func

pytestmark = pytest.mark.unit


def test_yaml_set_and_seed_conf_do_not_pass_the_installer_lock(tmp_path):
    t = tmp_path
    agent, bot, install = t / "etc/agent", t / "etc/bot", t / "opt"
    for d in (agent, bot, install / "conf/agent", install / "conf/bot"):
        d.mkdir(parents=True)
    (agent / "network.yaml").write_text("key: old\n", encoding="utf-8")
    (install / "conf/agent/limits.yaml").write_text("DUMMY: seed\n", encoding="utf-8")
    (install / "conf/bot/display.yaml").write_text("DUMMY: seed\n", encoding="utf-8")
    text = flat()
    prog = "\n".join([
        "set -euo pipefail",
        f'T="{t}"; AGENT_CONF="{agent}"; BOT_CONF="{bot}"; DATA_DIR="{t}/data"; BOT_DATA_DIR="{t}/botdata"',
        f'INSTALL_DIR="{install}"; AGENT_USER=awg-agent; BOT_USER=awg-bot',
        'log() { :; }; die() { echo "DIE $*" >&2; exit 1; }; chown() { :; }; getent() { return 0; }',
        'runuser() { echo "runuser $2" >> "$T/seen"; [ -e /dev/fd/9 ] && echo "LEAK $2" >> "$T/seen"; shift 3; "$@"; }',
        sh_func(text, "part_owner"), sh_func(text, "yaml_set"), sh_func(text, "seed_conf"),
        'exec 9>"$T/lock"',
        f'yaml_set "{agent}/network.yaml" key new',
        "seed_conf",
        '[ -e /dev/fd/9 ] && echo MINE',
    ])
    r = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, timeout=30, env={"PATH": "/usr/bin:/bin"})
    assert r.returncode == 0 and r.stdout.split() == ["MINE"], r.stdout + r.stderr
    seen = (t / "seen").read_text().split("\n")
    assert seen.count("runuser awg-agent") >= 3 and "runuser awg-bot" in seen, seen
    assert not [s for s in seen if s.startswith("LEAK")], seen
    assert (agent / "network.yaml").read_text() == "key: new\n"
    assert (agent / "limits.yaml").exists() and (bot / "display.yaml").exists()
