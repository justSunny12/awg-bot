"""`awg-bot firewall status` на шлюзе (tools/firewall_gw.gw_status) — строка
юнита обвязки: по состоянию файла юнита у службы хоста (`unit.state`), без
своего запуска systemctl.

Цена ошибки: «включён» не по тому, что считает включённым `systemctl
is-enabled` (код 0), а по одному слову — static/indirect юнит обвязки
показывался бы «НЕ включён»; молчание службы хоста или systemd, названное
«НЕ включён», отправило бы администратора у консоли шлюза чинить автозапуск,
который в порядке; отказ службы хоста, уронивший команду трассировкой, —
администратор не видит ни таблицы, ни SSH.
"""
from __future__ import annotations

import subprocess

import pytest

from awgbot.common import config
from awgbot.core.os.host import Done
from awgbot.infra import coreclient, gwguard
from awgbot.proto.errors import ApiError, RemoteError
from tools import firewall_gw

pytestmark = pytest.mark.unit

SHOW = ("systemctl", "show", config.GW_UNIT)


@pytest.fixture()
def status(monkeypatch, capsys, core_inproc):
    """Всё, кроме юнита, — в памяти; своих программ команда не запускает."""
    monkeypatch.setattr(config, "GUEST", False)
    monkeypatch.setattr(gwguard, "table_info", lambda: None)
    monkeypatch.setattr(gwguard, "unit_admin_ips", lambda: [])
    monkeypatch.setattr(gwguard, "read_extra", lambda: [])
    monkeypatch.setattr(gwguard, "iptables_forward_policy", lambda: "accept")
    monkeypatch.setattr(gwguard, "read_env", lambda: {})
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail(f"команда запустила программу сама: {a}"))

    def run(answer=None):
        if answer is not None:
            core_inproc.host.on(SHOW, answer)
        assert firewall_gw.gw_status(None) == 0
        return [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith(f"юнит {config.GW_UNIT}:")]
    run.core = core_inproc
    return run


def _show(file_state, active="active"):
    return Done(0, f"ActiveState={active}\nUnitFileState={file_state}\nResult=success\n", "")


@pytest.mark.parametrize("file_state, word", [
    ("enabled", "включён"), ("enabled-runtime", "включён"), ("static", "включён"), ("indirect", "включён"),
    ("linked", "включён"), ("alias", "включён"), ("generated", "включён"),
    ("disabled", "НЕ включён"), ("masked", "НЕ включён"), ("bad", "НЕ включён"), ("transient", "НЕ включён"),
])
def test_the_unit_line_follows_what_is_enabled_counts_as_enabled(status, file_state, word):
    """Как у `systemctl is-enabled`: код 0 — включён в любом виде."""
    assert status(_show(file_state)) == [f"юнит {config.GW_UNIT}: {word}"]
    assert status.core.calls.count("unit.state") == 1


def test_a_unit_systemd_does_not_know_is_not_enabled(status):
    """Файла юнита нет: systemd ответил (юнит не активен), состояния файла нет."""
    assert status(_show("", active="inactive")) == [f"юнит {config.GW_UNIT}: НЕ включён"]


@pytest.mark.parametrize("answer", [ApiError("failed", {"cmd": "systemctl", "why": "timeout", "tail": ""}),
                                    ApiError("unavailable", {"cmd": "systemctl"}), Done(0, "", "")],
                         ids=["hung", "absent", "empty"])
def test_a_silent_systemctl_is_said_so_and_the_status_goes_on(status, answer):
    assert status(answer) == [f"юнит {config.GW_UNIT}: состояние не снято (systemctl не ответил)"]


@pytest.mark.parametrize("name, data, said", [
    ("unavailable", {"why": "absent"}, "состояние не снято: служба хоста отказала (unavailable, absent)"),
    ("timeout", {"op": "unit.state"}, "состояние не снято: служба хоста отказала (timeout)"),
    ("busy", {"why": "pool"}, "состояние не снято: служба хоста занята (pool)"),
])
def test_a_host_service_that_does_not_answer_is_said_so_and_the_status_goes_on(status, name, data, said):
    """Команда терминала идёт и при неработающей службе хоста: строка говорит
    «не снято» и почему — не «НЕ включён» и не трассировка."""
    class Refusing:
        def call(self, *a, **k):
            raise RemoteError(name, data, via="core")
    coreclient.use(Refusing())
    try:
        line, = status()
    finally:
        coreclient.use(status.core)
    assert line == f"юнит {config.GW_UNIT}: {said}"
    assert "core" not in line
