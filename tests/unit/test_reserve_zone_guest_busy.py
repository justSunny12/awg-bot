"""Скрипт зоны (`install/reserve-zone-setup.sh`) считает гостевой экземпляр работающим тем же
правилом, что служба хоста (`core/zone/ops._IDLE`).

- простой — только `inactive` и `failed`; «запускается» (ждёт перезапуска),
  «останавливается» (процесс гостя ещё жив), `reloading`, `active`, неизвестное слово и
  молчание systemd — работает: `--take` и `--store-fresh` отказывают, ничего не тронув;
- перечень простоя у скрипта и у службы хоста — один.

Скрипт гоняется bash'ем: функции — из самого скрипта, `systemctl` подменён в PATH.

Цена ошибки: ручной `awg-bot reserve zone --take` во время остановки гостя раздаёт ему
каталоги, пока его процесс жив, — гость подменяет звенья путей между обходом и сменой
владельца.
"""
from __future__ import annotations

import pytest

from awgbot.core.zone import ops as Z
from tests.conftest import fake_cmd
from tests.unit.test_guest_nonroot_script import CONF, _Zone

pytestmark = pytest.mark.unit

IDLE = ("inactive", "failed")
BUSY = ("active", "activating", "deactivating", "reloading", "maintenance", "")


def _systemctl(zone: _Zone, state: str, code: int) -> None:
    fake_cmd(zone.bin / "systemctl", f'echo "systemctl $*" >> {zone.log}\n'
                                     f'if [ "$1" = is-active ]; then printf "%s\\n" "{state}"; exit {code}; fi\n'
                                     'exit 0\n')


@pytest.mark.parametrize("state", IDLE + BUSY, ids=lambda s: s or "silent")
def test_the_script_takes_the_guest_as_idle_only_when_the_host_service_does(tmp_path, state):
    zone = _Zone(tmp_path)
    _systemctl(zone, state, 0 if state in ("active", "reloading") else 3)
    r = zone.run('if guest_busy; then echo BUSY; else echo IDLE; fi')
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == ("IDLE" if state in Z._IDLE else "BUSY"), (state, r.stdout)


def test_systemd_not_answering_is_not_idle(tmp_path):
    zone = _Zone(tmp_path)
    fake_cmd(zone.bin / "systemctl", 'echo "Failed to connect to bus" >&2\nexit 1\n')
    r = zone.run('if guest_busy; then echo BUSY; else echo IDLE; fi')
    assert r.stdout.strip() == "BUSY", r.stdout


@pytest.mark.parametrize("state", ["activating", "deactivating"])
def test_take_and_a_fresh_store_refuse_while_the_guest_starts_or_stops(tmp_path, state):
    zone = _Zone(tmp_path)
    zone.mounted(True)
    _systemctl(zone, state, 3)
    take = zone.run("cmd_take", stdin=CONF, GUEST_IF="awg0", GUEST_ADDR="10.8.1.1/24")
    fresh = zone.run("cmd_store_fresh")
    assert take.returncode != 0 and fresh.returncode != 0
    assert not zone.var.exists() and not [c for c in zone.calls() if c.startswith(("umount", "mount"))]


def test_the_idle_states_are_one_list_for_the_script_and_the_host_service():
    from tests.unit.test_guest_nonroot_script import SRC
    body = SRC[SRC.index("guest_busy() {"):]
    body = body[:body.index("\n}\n")]
    head = 'case "$st" in '
    idle = body[body.index(head) + len(head):].split(")", 1)[0]
    assert set(idle.split("|")) == set(Z._IDLE), body
