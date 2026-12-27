"""awg-bot.sh: запись связи шлюза (`prev_link_put`) после возврата базы — ключи линка не в аргументах процессов.

В записи шлюза — тексты конфигов смены ключей линка (PrivateKey, PresharedKey) и закрытый ключ сопряжения.
Аргументы процессов видит в ps любой локальный пользователь шлюза, пока идёт запись (до 30 с); окружение
процесса — только его владелец. Функции — настоящие (`prev_link_put`, `prev_code_py_agent`, `part_run`,
`part_owner`); `getent` — подставной; `runuser`, `timeout` и Python окружения — тоже: пишут свои аргументы в журнал
и передают ход дальше; Python — настоящий интерпретатор над подставным модулем состояния прежнего кода.
"""
from __future__ import annotations

import base64
import getpass
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from tests5.kit.shell import flat, sh_func
from tests5.scripts.update.test_update_guard import _exe

pytestmark = pytest.mark.unit

SRC = flat()
KEY = base64.b64encode(b"\xab" * 32).decode()
PSK = base64.b64encode(b"\xcd" * 32).decode()
STATE = {"st_gw_rekey": {"next": f"[Interface]\nPrivateKey = {KEY}\n[Peer]\nPresharedKey = {PSK}\n", "prev": ""},
         "st_gw_join": {"join": {"key": KEY}}}
RECORD = json.dumps({"form": 1, "state": STATE, "unit": {"LINK_IF": "awglink"}})

STATE_PY = '''"""DUMMY state module of the previous code."""
import json


def keep_put(con, kept):
    con.execute("CREATE TABLE IF NOT EXISTS kept (k TEXT PRIMARY KEY, v TEXT)")
    for k, v in kept.items():
        con.execute("INSERT OR REPLACE INTO kept VALUES (?, ?)", (k, json.dumps(v)))
'''


class _Gw:
    def __init__(self, tmp: Path) -> None:
        self.inst, self.data, self.etc = tmp / "opt", tmp / "data", tmp / "etc"
        for d in (self.data, self.etc):
            d.mkdir()
        mod = self.inst / "awgbot" / "agent" / "kernel"
        mod.mkdir(parents=True)
        for d in (self.inst / "awgbot", self.inst / "awgbot" / "agent", mod):
            (d / "__init__.py").write_text("", encoding="utf-8")
        (mod / "state.py").write_text(STATE_PY, encoding="utf-8")
        sqlite3.connect(self.data / "bot.db").close()
        self.calls = tmp / "calls.log"
        self.bin = tmp / "bin"; self.bin.mkdir()
        # у каждого процесса — строка «== имя аргументы» (аргумент кода Python — в несколько строк)
        log = 'printf "== %s %s\\n" "${0##*/}" "$*" >> "$CALLS"\n'
        _exe(self.bin / "getent", "#!/bin/sh\nexit 0\n")       # пользователь части есть (на macOS getent нет)
        _exe(self.bin / "runuser", f"#!/bin/sh\n{log}shift 3\nexec \"$@\"\n")
        _exe(self.bin / "timeout", f"#!/bin/sh\n{log}shift 1\nexec \"$@\"\n")
        (self.inst / "venv" / "bin").mkdir(parents=True)
        _exe(self.inst / "venv" / "bin" / "python", f"#!/bin/sh\n{log}exec \"{sys.executable}\" \"$@\"\n")

    def run(self, record: str = RECORD) -> subprocess.CompletedProcess:
        prog = "\n".join([
            "set -euo pipefail",
            f'INSTALL_DIR="{self.inst}"; DATA_DIR="{self.data}"; ETC_DIR="{self.etc}"',
            f'AGENT_CONF="{self.etc}/agent"; BOT_CONF="{self.etc}/bot"; BOT_DATA_DIR="{self.data}/bot"',
            f'AGENT_USER="{getpass.getuser()}"; BOT_USER=""',
            "PD_LINK=\"$(cat)\"", 'warn() { echo "WARN $*" >&2; }', "log() { :; }", "is_gateway_role() { return 0; }",
            *(sh_func(SRC, n) for n in ("part_owner", "part_run", "prev_code_py_agent", "prev_link_put")),
            "prev_link_put"])
        return subprocess.run(["bash", "-c", prog], input=record, capture_output=True, text=True, timeout=60,
                              env={"PATH": f"{self.bin}:/usr/bin:/bin:/usr/sbin:/sbin", "CALLS": str(self.calls)})

    def log(self) -> str:
        return self.calls.read_text(encoding="utf-8") if self.calls.exists() else ""

    def chain(self) -> list[str]:
        return [ln.split()[1] for ln in self.log().splitlines() if ln.startswith("== ")]

    def kept(self) -> dict:
        con = sqlite3.connect(self.data / "bot.db")
        try:
            return {k: json.loads(v) for k, v in con.execute("SELECT k, v FROM kept")}
        finally:
            con.close()


def test_the_link_keys_are_in_no_process_arguments_and_the_record_lies_down(tmp_path):
    """Запись легла в возвращённую базу, а ни `runuser`, ни `timeout`, ни Python не получили ключей
    аргументом: в ps их прочёл бы любой пользователь шлюза."""
    gw = _Gw(tmp_path)
    r = gw.run()
    assert r.returncode == 0 and "WARN" not in r.stderr, r.stdout + r.stderr
    log = gw.log()
    assert gw.chain() == ["runuser", "timeout", "python"], f"цепочка процессов записи не та: {log}"
    leaked = [w for w in (KEY, PSK, "PrivateKey") if w in log]
    assert not leaked, f"ключи линка в аргументах процесса: {log}"
    assert gw.kept() == STATE, "запись связи не легла в возвращённую базу"


def test_a_record_that_does_not_lie_down_is_refused_without_keys_in_the_words(tmp_path):
    """Запись не по форме (код прежней версии отказал) — отказ: связь вернётся из снимка целиком; ключей
    в словах нет."""
    gw = _Gw(tmp_path)
    r = gw.run("{not json " + KEY)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "связь со шлюзами не перенесена в возвращённую базу" in r.stderr, r.stderr
    assert KEY not in r.stdout + r.stderr and KEY not in gw.log()
