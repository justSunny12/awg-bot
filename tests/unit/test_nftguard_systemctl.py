"""
Файервол ВПС — закрепление таблицы службой nftables с потолком и без падения.

Стережём: без потолка зависший systemd держал команду core и поток бота
бесконечно (правило «наружу и в систему ≤ 10 с»); без systemctl (контейнер,
стенд) отказ закрепления ронял постановку уже принятой ядром таблицы.
Закрепляет core (`core/fw/host/guard.py`) — при первом появлении таблицы.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from awgbot.core.desired import Desired
from awgbot.core.fw.host.guard import Guard
from awgbot.core.fw.model import HostSpec
from awgbot.proto.errors import ApiError
from tests.corekit import GUARD_ENABLE, GUARD_FILE, FakeHost, GuardKernel

pytestmark = pytest.mark.unit


def _guard(tmp_path):
    host = FakeHost()
    kernel = GuardKernel(host)
    desired = Desired(Path(tmp_path / "desired"))
    desired.open()
    return host, kernel, Guard(host, desired, tmp_path, timers=False)


def test_every_systemctl_call_has_a_ceiling(tmp_path):
    host, _kernel, guard = _guard(tmp_path)
    guard.put(HostSpec(ssh_port=22))
    calls = [e for e in host.events if e.kind == "run" and e.argv[0] == "systemctl"]
    assert [e.argv for e in calls] == [GUARD_ENABLE], "закрепление — ровно одним enable"
    assert all(e.timeout is not None and e.timeout > 0 for e in calls), \
        "у вызова systemctl есть потолок — зависший systemd не держит команду"


@pytest.mark.parametrize("exc", [ApiError("unavailable", {"cmd": "systemctl"}),
                                 ApiError("failed", {"cmd": "systemctl", "why": "timeout", "tail": ""})])
def test_no_systemctl_or_a_hang_is_a_warning_not_a_crash(tmp_path, exc, caplog):
    host, kernel, guard = _guard(tmp_path)
    kernel.enable_fail = exc
    put = guard.put(HostSpec(ssh_port=22))
    assert put.changed, "таблица принята: закрепление — не повод отказать"
    assert kernel.text is not None and GUARD_FILE in host.files
    assert any("не закреплена" in r.getMessage() for r in caplog.records), "отказ закрепления — строкой журнала"
