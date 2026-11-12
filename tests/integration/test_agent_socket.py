"""Сокет агента (awgbot/agent/serve.py, awgbot/runtime/agentsock.py): договоры модулей
для команд терминала — над тем же агентом, которым пользуется прежний слой.

- сборка: все собранные модули агента регистрируются по своим договорам (исполнитель с
  другой подписью — отказ сборки, а не вызова);
- кто вправе: класс `cli` — только uid 0, актор — только `cli:root`; права на операцию —
  политика модуля прав: чтение «кто я» проходит, операция «модуль — модулю» и операция не
  своей роли закрыты;
- хуки ядра: действие (и отказ) — в журнале действий с актором `cli:root`; повтор действия
  под тем же ключом отдаёт прежний исход и новой сборкой над той же базой (перезапуск
  службы), второй раз не исполняется;
- живой сокет: каталог 0700, файл 0600, вызов по проводу; гостевой экземпляр и процесс,
  которому каталог не создать, сокета не поднимают, служба при этом работает.

Цена ошибки: сокет, открытый не root, — любой пользователь хоста выпускает код
администратора; действие мимо журнала — смену доступа из терминала потом не найти;
повтор команды после обрыва, исполненный дважды, — два кода администратора, прежний
погашен, человек вводит мёртвый.
"""
from __future__ import annotations

import asyncio
import os
import stat

import pytest

from awgbot.agent import serve
from awgbot.common import config
from awgbot.proto.dispatch import Session
from awgbot.proto.frame import Meta, Request
from awgbot.proto.transport.fds import Cred
from awgbot.proto.transport.local import connect_unix
from awgbot.runtime import agentsock
from tests.protokit import sock_dir

pytestmark = pytest.mark.integration

ROOT = "cli:root"


def _session() -> Session:
    s = Session("cli")
    s.part, s.greeted = "cli", True
    return s


def _ask(d, method: str, params: dict | None = None, *, actor: str | None = ROOT, idem: str | None = None, n: int = 1):
    return d.handle(_session(), Request(method, params or {}, Meta(actor, idem=idem), n))[0]


def _journal(services) -> list[tuple[str, str, str]]:
    with services.agent.kernel.tx() as cur:
        return [tuple(r) for r in cur.execute("SELECT actor, op, outcome FROM action_log ORDER BY rowid")]


# ── сборка ──────────────────────────────────────────────────────────────────

def test_every_assembled_module_is_served_by_its_contract(services):
    d = serve.dispatcher(services.agent)
    served = {name.rpartition(".")[0] for name in d.ops}
    assert served == {name for name, _api, _impl in serve.modules(services.agent)}
    assert {"identity", "access", "users", "devices", "blocks", "firewall"} <= served
    assert d.classes == serve.CLASSES == frozenset({"cli"})


def test_a_module_the_build_does_not_have_is_not_served(services, monkeypatch):
    agent = services.agent
    monkeypatch.setattr(type(agent), "__setattr__", object.__setattr__, raising=False)
    object.__setattr__(agent, "firewall", None)                  # как у гостевого экземпляра
    served = {name for name, _api, _impl in serve.modules(agent)}
    assert "firewall" not in served and "identity" in served


# ── кто вправе ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("uid, cls", [(0, "cli"), (1000, None), (65534, None)])
def test_only_root_gets_the_class(uid, cls):
    assert serve.classify(Cred(uid=uid, gid=uid, pid=1)) == cls


def test_whoami_answers_the_terminal_and_names_its_actor(services):
    got = _ask(serve.dispatcher(services.agent), "access.whoami")
    assert got.error is None and got.result["actor"] == ROOT, got


@pytest.mark.parametrize("actor", ["telegram:100", "apikey:k1", "system:legacy", None])
def test_the_terminal_names_no_other_actor(services, actor):
    got = _ask(serve.dispatcher(services.agent), "identity.admin_code", {"mode": "first"}, actor=actor, idem="k0")
    assert got.error is not None and got.error.name == "denied", got
    assert _journal(services) == [] or all(r[2] != "ok" for r in _journal(services)), "действие чужого актора исполнено"


def test_an_operation_between_modules_is_closed_on_the_wire(services):
    from awgbot.agent.access.policy import POLICY
    inner = sorted(name for name, rule in POLICY.items() if not rule.roles and not rule.anyone)
    d = serve.dispatcher(services.agent)
    name = next(n for n in inner if n in d.ops)
    got = _ask(d, name, {}, idem="k1")
    assert got.error is not None and got.error.name == "denied", f"{name} открыта терминалу"


# ── хуки ядра ───────────────────────────────────────────────────────────────

def _first_admin_code(d, key: str):
    return _ask(d, "identity.admin_code", {"mode": "first"}, idem=key)


def test_an_act_is_written_to_the_action_log_with_its_outcome(services):
    d = serve.dispatcher(services.agent)
    got = _first_admin_code(d, "k-log")
    rows = [r for r in _journal(services) if r[1] == "identity.admin_code"]
    assert len(rows) == 1 and rows[0][0] == ROOT, rows
    assert rows[0][2] == ("ok" if got.error is None else got.error.name)
    _ask(d, "access.whoami")
    assert all(r[1] != "access.whoami" for r in _journal(services)), "чтение попало в журнал действий"


def test_a_repeat_under_the_same_key_gives_the_same_outcome_even_after_a_restart(services):
    first = _first_admin_code(serve.dispatcher(services.agent), "k-same")
    again = _first_admin_code(serve.dispatcher(services.agent), "k-same")      # новая сборка над той же базой
    assert (first.error is None) == (again.error is None)
    assert first.result == again.result, "повтор под тем же ключом исполнен второй раз"
    rows = [r for r in _journal(services) if r[1] == "identity.admin_code"]
    assert len(rows) == 1, f"повтор записан в журнал как второе действие: {rows}"


def test_another_key_is_another_act(services):
    d = serve.dispatcher(services.agent)
    first, second = _first_admin_code(d, "k-a"), _first_admin_code(d, "k-b")
    if first.error is None and second.error is None:
        assert first.result != second.result, "другой ключ отдал прежний исход"
    assert len([r for r in _journal(services) if r[1] == "identity.admin_code"]) == 2


# ── каталог и живой сокет ───────────────────────────────────────────────────

def test_the_folder_is_made_private_and_fixed_when_it_is_not(tmp_path):
    path = str(tmp_path / "run" / "agent.sock")
    serve.folder(path)
    here = os.path.dirname(path)
    assert stat.S_IMODE(os.lstat(here).st_mode) == 0o700
    os.chmod(here, 0o755)
    serve.folder(path)
    assert stat.S_IMODE(os.lstat(here).st_mode) == 0o700, "каталог сокета остался открыт остальным"


def test_a_file_in_place_of_the_folder_refuses(tmp_path):
    (tmp_path / "run").write_text("x")
    with pytest.raises(OSError):
        serve.folder(str(tmp_path / "run" / "agent.sock"))


async def test_a_call_goes_over_the_live_socket(services, monkeypatch):
    monkeypatch.setattr(serve, "classify", lambda cred: "cli" if cred.uid == os.geteuid() else None)
    with sock_dir() as d:
        path = os.path.join(d, "run", "agent.sock")
        try:
            assert await agentsock.ensure(services, path)
            assert stat.S_IMODE(os.lstat(path).st_mode) == 0o600 and stat.S_IMODE(os.lstat(os.path.dirname(path)).st_mode) == 0o700
            assert await agentsock.ensure(services, path), "второй подъём — отказ"
            peer, task = await connect_unix(path, part="cli", via="agent")
            try:
                await peer.hello()
                who = (await peer.call("access.whoami", {}, actor=ROOT))[0]
                assert who["actor"] == ROOT
            finally:
                await asyncio.wait_for(peer.aclose(), 5)
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        finally:
            await asyncio.wait_for(agentsock.shutdown(), 10)
        assert not os.path.exists(path), "файл сокета остался после остановки"


async def test_a_stranger_is_dropped_before_the_hello(services, monkeypatch):
    monkeypatch.setattr(serve, "classify", lambda cred: None)       # не root: класса нет
    with sock_dir() as d:
        path = os.path.join(d, "run", "agent.sock")
        try:
            assert await agentsock.ensure(services, path)
            peer, task = await connect_unix(path, part="cli", via="agent")
            try:
                with pytest.raises(Exception):
                    await asyncio.wait_for(peer.hello(), 5)
            finally:
                await asyncio.wait_for(peer.aclose(), 5)
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        finally:
            await asyncio.wait_for(agentsock.shutdown(), 10)


async def test_the_guest_instance_raises_no_socket(services, monkeypatch):
    monkeypatch.setattr(config, "GUEST", True)
    with sock_dir() as d:
        path = os.path.join(d, "run", "agent.sock")
        assert not await agentsock.ensure(services, path)
        assert not os.path.exists(os.path.dirname(path))


async def test_a_socket_that_cannot_be_raised_does_not_stop_the_service(services, tmp_path, caplog):
    (tmp_path / "run").write_text("x")                              # на месте каталога — файл
    assert not await agentsock.ensure(services, str(tmp_path / "run" / "agent.sock"))
    assert any(r.levelname == "ERROR" for r in caplog.records), "о неподнятом сокете в журнале ни строки"
    await agentsock.shutdown()
