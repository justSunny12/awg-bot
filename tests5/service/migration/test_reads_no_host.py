"""Пока переезд идёт, чтения устройств и проверка прав человека узнают окно без службы хоста: подсеть и порт окна
(`peers.ifaces`) им не нужны.

Цена ошибки: зависшая служба хоста в окне переезда стоит каждому чтению устройств, сверке ядра и каждому запросу
человека с профилем срок чтения на каждый интерфейс.
"""
from __future__ import annotations

from dataclasses import dataclass

from awgbot.agent.access import build as access_build
from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.dispatch import Session
from awgbot.proto.errors import HostRefusal

import pytest

from ._make import NEXT, Mig


@dataclass(frozen=True)
class _Op:
    name: str


def test_reads_and_rights_do_not_ask_the_host_while_moving(tmp_path):
    w = Mig(tmp_path)
    p = w.user(700)
    d = w.dev(p)
    w.started()
    assert w.reloc.state().open, "переезд не идёт"
    # служба хоста молчит: чтение параметров интерфейсов отказывает сроком
    w.peers.api.reset("ifaces").raises("ifaces", HostRefused(HostRefusal(op="iface.params", code="timeout")))
    asked, host = len(w.peers.api.calls_of("ifaces")), len(w.host.calls)
    w.devices.list(p)
    w.devices.get(d)
    w.devices.all()
    w.devices.of_profile(p)
    w.devices.held(p)
    w.devices.lent(p)
    w.devices.unassigned()
    w.devices.pair(d)
    g = access_build.guard(w.layers["access"].built)
    session = Session("bot")
    g.authorize(session, "telegram:700", _Op("devices.list"))
    g.authorize_args(session, "telegram:700", _Op("devices.list"), {"profile": p})
    assert len(w.peers.api.calls_of("ifaces")) == asked, "окно переезда узнано через параметры интерфейсов"
    assert len(w.host.calls) == host, "чтение устройств или прав спросило службу хоста"


def test_the_state_names_the_window_as_the_full_read_does(tmp_path):
    w = Mig(tmp_path)
    assert w.migration.state().window is None
    w.prepared()
    win = next(i.name for i in w.peers.api.ifaces() if i.role == "moving")
    st = w.migration.state()
    assert (st.stage, st.window) == ("prepared", win)
    with w.admin_as():
        w.migration.start()
    st = w.migration.state()
    assert (st.stage, st.window) == ("running", win)


def _silent(w) -> tuple[int, int]:
    """Служба хоста молчит, и чтения `peers`, которые её зовут, отказывают; счётчики вызовов до проверки."""
    w.host.refuse("host.awg_gen", "unavailable", why="connect")
    for op in ("ifaces", "params", "iface"):
        w.peers.api.reset(op).raises(op, HostRefused(HostRefusal(op="iface.params", code="timeout")))
    return len(w.host.calls), len(w.peers.api.calls_of("ifaces"))


def test_the_state_of_a_kernel_migration_never_asks_the_host(make):
    w = make(supply=(2, "DUMMY-PROTO-2"))
    w.dev(w.user(700))
    w.started()
    assert w.migration.generation().aim == 2, "переезд затеян не сменой ядра"
    host, ifaces = _silent(w)
    st = w.migration.state()
    assert (st.stage, st.window) == ("running", NEXT)
    assert (len(w.host.calls), len(w.peers.api.calls_of("ifaces"))) == (host, ifaces), "состояние спросило хост"


@pytest.mark.parametrize("stage", ["off", "prepared", "running"])
def test_the_reads_of_every_screen_never_ask_the_host(tmp_path, stage):
    w = Mig(tmp_path)
    w.admin()
    p = w.user(700)
    w.dev(p)
    if stage == "prepared":
        w.prepared()
    if stage == "running":
        w.started()
    host, ifaces = _silent(w)
    assert w.migration.state().stage == stage
    w.migration.progress()
    w.migration.progress(p)
    w.migration.members()
    w.migration.orphans()
    assert (len(w.host.calls), len(w.peers.api.calls_of("ifaces"))) == (host, ifaces), "чтение экрана спросило хост"
