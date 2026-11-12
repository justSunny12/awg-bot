"""Класс клиента core и часть его привета — одно правило на обе стороны
(`core/callers.py`): core выдаёт класс по юниту процесса, клиент прежнего кода
(`infra/coreclient.py`) по тому же юниту выбирает часть привета.

Цена ошибки: процесс открытия резерва (юнит `awg-bot-rsvopen`) core относит к
классу `open`, а клиент здоровался частью `agent` — отказ `denied/part` на
первом же вызове, и переезд пользователей на второй сервер не проходил никогда
(хранилище гостя, клон, ожидание задания — всё через core). Тесты и стенд пары
этого не видели: core в процессе (`LocalCore`, узел стенда) собирали с классом
и частью, вписанными литералом «agent/agent», — класс процесса и часть его
клиента там не выводились из юнита, как на хосте. Теперь и там класс — по юниту
(`LocalCore.client`, `labcore.own_link` через `server.classify`), а часть —
`coreclient.own_part`.
"""
from __future__ import annotations

import asyncio
import os
import sys

import pytest

from awgbot.common import config
from awgbot.core import callers, server
from awgbot.core.os.host import Done
from awgbot.infra import coreclient, rsvzone
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.fds import Cred
from awgbot.proto.transport.inproc import InProc
from awgbot.proto.transport.local import UnixServer
from awgbot.proto.transport.sync import SyncClient
from tests.corekit import SCRIPTS, FakeHost, LocalCore, core_over
from tests.protokit import sock_dir

pytestmark = pytest.mark.unit

SCRIPT = SCRIPTS + "reserve-zone-setup.sh"
KEY = "A" * 43 + "="                                   # закрытый ключ клона — DUMMY по форме
# юниты, какие бывают у процессов на сокете core: свой, core, сеанс терминала, cron,
# процесс открытия (и его семья по имени), гость и его резолвер, «юнита не видно», «нет /proc»
UNITS = ("awg-bot.service", "awg-core.service", "session-3.scope", "cron.service", "awg-bot-rsvopen.service",
         "awg-bot-rsvopen-1.service", "awg-bot-guest.service", "awg-bot-guest-dns.service", "", None)


def _unit(name):
    return lambda pid: name


def _says(monkeypatch, name):
    """Клиент прежнего кода в процессе юнита `name`: какую часть он назовёт."""
    monkeypatch.setattr(callers, "unit_of", lambda pid, **kw: name)
    return coreclient.own_part()


# ── правило: класс по юниту ↔ часть привета ─────────────────────────────────
@pytest.mark.parametrize("name", UNITS, ids=[str(u) for u in UNITS])
def test_the_part_a_client_says_is_the_one_its_class_may_say(monkeypatch, name):
    """Какой бы юнит ни был у процесса, часть его привета — из тех, что core
    разрешает классу, который core ему выдаст; чужому юниту класса нет вовсе."""
    cls = server.classify(unit=_unit(name))(Cred(0, 0, 4242))
    part = _says(monkeypatch, name)
    if cls is None:
        assert name and name.startswith(server.FOREIGN_UNITS), name
        return
    assert part in server.PARTS[cls], f"юнит {name}: класс {cls}, а клиент назовётся {part}"


def test_the_opening_process_says_open_and_everyone_else_says_agent(monkeypatch):
    assert _says(monkeypatch, "awg-bot-rsvopen.service") == "open"
    assert _says(monkeypatch, "awg-bot-rsvopen-1.service") == "open"
    for name in ("awg-bot.service", "session-3.scope", "", None):
        assert _says(monkeypatch, name) == "agent", name


def test_the_terminal_run_of_the_opening_code_stays_the_agent(monkeypatch):
    """`awg-bot reserve open` из терминала (root вне юнита открытия) — тот же код,
    но класс core по uid — агент: и часть — агент, а не `open` (отказ привета)."""
    cls = server.classify(unit=_unit("session-3.scope"))(Cred(0, 0, 4242))
    assert (cls, _says(monkeypatch, "session-3.scope")) == ("agent", "agent")


def test_classes_whose_part_a_client_chooses_are_named_once():
    """Классы, которые core выдаёт по юниту, — те же, что клиент называет своей
    частью: правило в одном месте, другая часть привета — не по юниту."""
    by_unit = {callers.unit_class(n) for n in UNITS} - {"", callers.FOREIGN}
    assert by_unit == set(coreclient.OWN_PARTS) == {"open"}
    assert all(server.PARTS[c] == frozenset({c}) for c in by_unit)


def _ops(cls: str) -> set[str]:
    d = core_over(FakeHost(scripts=(SCRIPTS,))).dispatcher
    return {name for name, op in d.ops.items() if cls in op.clients}


# таблица «класс → часть → операции» — из кода: класс, часть клиента в нём и что ему открыто
@pytest.mark.parametrize("cls", sorted(server.CLASSES))
def test_each_class_greets_with_its_own_part_and_gets_its_operations(cls):
    d = core_over(FakeHost(scripts=(SCRIPTS,))).dispatcher
    (part,) = server.PARTS[cls]
    ip = InProc(d, client=cls, part=part, via="core")
    ip.hello()
    mine = _ops(cls)
    for name in sorted(d.ops):
        if name in mine:
            continue
        with pytest.raises(RemoteError) as ei:
            ip.call(name, {})
        assert ei.value.name == "unknown_op", (cls, name, ei.value)
    if cls == "open":
        assert mine == {"zone.store_mount", "zone.take", "zone.webhook_cert", "zone.guest_put", "job.wait"}, sorted(mine)
    elif cls == "agent":
        assert mine == set(d.ops), "агенту открыто не всё"
    else:
        assert mine == set(), (cls, sorted(mine))


# ── сквозь сокет: процесс открытия поднимает зону ───────────────────────────
@pytest.fixture()
def peer_pid(monkeypatch):
    """Номер процесса на том конце сокета называет ядро только в Linux; на другой
    машине набора он дописывается к тому, что ядро назвало."""
    from awgbot.proto.transport import fds, local
    if not sys.platform.startswith("linux"):
        real = fds.peer_cred
        monkeypatch.setattr(local, "peer_cred", lambda sock: (lambda c: c and Cred(c.uid, c.gid, os.getpid()))(
            real(sock)))
    return os.getpid()


def _serve(host, path, me, unit_name):
    return UnixServer(path, core_over(host, scripts=SCRIPTS).dispatcher, part="core",
                      classify=server.classify(agent_uid=os.getuid(),
                                               unit=lambda pid: unit_name if pid == me else ""),
                      shares=server.SHARES)


async def test_the_opening_process_raises_the_zone_through_the_real_socket(monkeypatch, peer_pid):
    """Процесс из юнита открытия: клиент прежнего кода (`coreclient`) сам называет
    часть `open`, core по юниту даёт класс `open` — фасад зоны доходит до хранилища,
    клона и итога задания; операций агента у него нет."""
    monkeypatch.setattr(config, "GUEST", False)
    monkeypatch.setattr(callers, "unit_of", lambda pid, **kw: "awg-bot-rsvopen.service")
    monkeypatch.setattr(rsvzone, "JOB_POLL_S", 1)
    host = FakeHost(scripts=(SCRIPTS,))
    host.on((SCRIPT,), Done(0, "ok\n", ""))
    with sock_dir() as dd:
        path = os.path.join(dd, "core.sock")
        s = _serve(host, path, peer_pid, "awg-bot-rsvopen.service")
        await s.start()
        monkeypatch.setenv(coreclient.SOCK_ENV, path)
        coreclient.use(None)
        try:
            await asyncio.to_thread(rsvzone.store, 64)
            iface = {"name": "awg0", "addr": "10.8.1.1/24", "port": 51820, "priv": KEY, "peers": []}
            out = await asyncio.to_thread(lambda: rsvzone.take(rsvzone.clone_of(iface), dns=[], upstreams=[], admin=[]))
            started, why = await asyncio.to_thread(rsvzone.guest_start)   # гостя запускает сам --take, не класс open
            assert not started and "unknown_op" in why, why
            with pytest.raises(RemoteError) as ei:
                await asyncio.to_thread(lambda: coreclient.iface().show("awg0"))
            assert ei.value.name == "unknown_op", ei.value
        finally:
            coreclient.use(None)
            await asyncio.wait_for(s.close(), 10)
    assert out == "ok"
    assert [c[:2] for c in host.commands()] == [(SCRIPT, "--store"), ("systemctl", "is-active"), (SCRIPT, "--take")], \
        host.commands()


async def test_a_client_naming_the_agent_part_from_the_opening_unit_is_refused(peer_pid):
    """Как было до правки: процесс открытия, назвавшийся `agent`, — отказ привета
    `denied/part`, до хоста ничего не доходит."""
    host = FakeHost(scripts=(SCRIPTS,))
    with sock_dir() as dd:
        path = os.path.join(dd, "core.sock")
        s = _serve(host, path, peer_pid, "awg-bot-rsvopen.service")
        await s.start()
        c = SyncClient(path, part="agent", via="core")
        try:
            with pytest.raises(RemoteError) as ei:
                await asyncio.to_thread(c.call, "zone.store_mount", {})
        finally:
            c.close()
            await asyncio.wait_for(s.close(), 10)
    assert (ei.value.name, ei.value.data.get("why")) == ("denied", "part"), ei.value
    assert host.events == []


# ── подставные core тестов и стенда: класс и часть — не литералом ──────────
def test_local_core_of_the_tests_takes_the_part_from_the_client_and_the_class_it_is_given(monkeypatch):
    """`LocalCore` (core прежнего кода в тестах): класс — тот, что назван (`client`),
    часть — та, что называет клиент. Процесс открытия под ним получает свои
    команды зоны, а не словарь агента; рассогласование — тот же отказ, что на хосте."""
    monkeypatch.setattr(callers, "unit_of", lambda pid, **kw: "awg-bot-rsvopen.service")
    local = LocalCore()
    local.client = "open"
    local.host.on((SCRIPT,), Done(0, "ok\n", ""))
    coreclient.use(local)
    assert rsvzone.store(64)
    with pytest.raises(RemoteError) as ei:
        coreclient.iface().show("awg0")
    assert ei.value.name == "unknown_op"
    other = LocalCore()                                     # класс агента, а клиент — процесс открытия
    coreclient.use(other)
    with pytest.raises(rsvzone.ZoneError) as zi:
        rsvzone.store(64)
    assert (zi.value.code, zi.value.why) == ("denied", "part"), zi.value


def test_the_lab_node_link_takes_the_class_and_the_part_from_the_unit(monkeypatch):
    """Узел стенда пары (`labcore.own_link`): процесс открытия в юните открытия —
    класс `open` и часть `open`, как на хосте; прочие — агент."""
    from tests.lab import labcore
    d = core_over(FakeHost(scripts=(SCRIPTS,))).dispatcher
    for name, want in (("awg-bot-rsvopen.service", "open"), ("awg-bot.service", "agent"), ("", "agent")):
        monkeypatch.setattr(callers, "unit_of", lambda pid, n=name, **kw: n)
        link = labcore.own_link(d)
        link.hello()
        assert link.session.client == link.session.part == want, (name, link.session.client, link.session.part)
    monkeypatch.setattr(callers, "unit_of", lambda pid, **kw: "awg-bot-guest.service")
    with pytest.raises(RuntimeError):
        labcore.own_link(d)
