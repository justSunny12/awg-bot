"""Группа сокета — и группа его каталога, одним правилом у обоих слушателей; служба хоста по умолчанию берёт
основную группу пользователя агента, как агент — группу бота.

Каталог сокета юнит заводит с группой процесса (`RuntimeDirectory=`, 0750): без смены группы каталога процесс из
группы сокета до файла не дошёл бы — ни агент до службы хоста, ни бот до агента. Смена владельца на машине прогона
недоступна: `os.chown` подставной, он пишет журнал и ставит группу процесса.
"""
from __future__ import annotations

import os
from types import SimpleNamespace
from typing import Any

import pytest

from awgbot.agent import serve
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.idem import DbIdem
from awgbot.core import main as core_main
from tests5.roles._make import Rig

OTHER_UID = os.geteuid() + 4321
GROUP = os.getgid() + 777


def _listen(rig: Rig, path: str, group: int | None):
    return serve.listener(rig.assembled, bot_uid=os.getuid() + 1, idem=DbIdem(rig.kernel), log=ActionLog(rig.kernel),
                          seat=serve.Seat(rig.assembled) if rig.assembled.ui is not None else None, path=path,
                          group=group)


def _chowns(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, int, int]]:
    calls: list[tuple[str, int, int]] = []
    real = os.chown

    def chown(path: Any, uid: int, gid: int, **kw: Any) -> None:
        calls.append((os.path.abspath(path), uid, gid))
        real(path, uid, os.getgid(), **kw)
    monkeypatch.setattr(os, "chown", chown)
    return calls


async def test_the_socket_folder_takes_the_group_of_the_socket_before_the_socket_appears(rig, sockdir, monkeypatch):
    here = os.path.join(sockdir, "run")
    os.mkdir(here)
    os.chmod(here, 0o750)
    calls = _chowns(monkeypatch)
    server = _listen(rig, os.path.join(here, "agent.sock"), GROUP)
    await server.start()
    try:
        folder = [c for c in calls if c[0] == os.path.abspath(here)]
        assert folder == [(os.path.abspath(here), -1, GROUP)], calls
        assert calls.index(folder[0]) == 0, "каталог получил группу уже после файла сокета"
        assert [c[2] for c in calls] == [GROUP, GROUP], "группа файла сокета и каталога разошлись"
    finally:
        await server.close()


async def test_without_a_group_and_with_the_same_group_the_folder_is_not_touched(rig, sockdir, monkeypatch):
    here = os.path.join(sockdir, "run")
    os.mkdir(here)
    calls = _chowns(monkeypatch)
    for group in (None, os.lstat(here).st_gid):
        server = _listen(rig, os.path.join(here, "agent.sock"), group)
        await server.start()
        await server.close()
    assert [c for c in calls if c[0] == os.path.abspath(here)] == [], calls


# ── служба хоста: группа сокета по умолчанию ─────────────────────────────────

def _agent_named(monkeypatch: pytest.MonkeyPatch, uid: int, gid: int) -> None:
    def by_name(name: str) -> SimpleNamespace:
        if name != core_main.AGENT_USER:
            raise KeyError(name)
        return SimpleNamespace(pw_uid=uid, pw_gid=gid)
    monkeypatch.setattr(core_main.pwd, "getpwnam", by_name)


def test_the_host_service_socket_group_is_the_main_group_of_the_agent_user(monkeypatch):
    _agent_named(monkeypatch, OTHER_UID, 4242)
    got = core_main.settings({"AWG_CORE_ROLE": "server"})
    assert (got.agent_uid, got.sock_gid) == (OTHER_UID, 4242)
    assert core_main.settings({"AWG_CORE_ROLE": "server", "AWG_CORE_SOCK_GID": "77"}).sock_gid == 77
    monkeypatch.setattr(core_main.pwd, "getpwuid", lambda uid: SimpleNamespace(pw_uid=uid, pw_gid=99))
    named = core_main.settings({"AWG_CORE_ROLE": "server", "AWG_CORE_AGENT_UID": str(OTHER_UID + 1)})
    assert (named.agent_uid, named.sock_gid) == (OTHER_UID + 1, 99), "у названного uid группа — не его основная"


def test_without_the_agent_in_the_accounts_the_socket_group_is_the_process_group(monkeypatch):
    def missing(key: Any) -> SimpleNamespace:
        raise KeyError(key)
    monkeypatch.setattr(core_main.pwd, "getpwnam", missing)
    monkeypatch.setattr(core_main.pwd, "getpwuid", missing)
    got = core_main.settings({"AWG_CORE_ROLE": "server"})
    assert (got.agent_uid, got.sock_gid) == (None, None)
    named = core_main.settings({"AWG_CORE_ROLE": "server", "AWG_CORE_AGENT_UID": str(OTHER_UID)})
    assert (named.agent_uid, named.sock_gid) == (OTHER_UID, None)


def test_the_agent_named_as_root_is_still_refused(monkeypatch):
    monkeypatch.setattr(core_main.pwd, "getpwuid", lambda uid: SimpleNamespace(pw_uid=uid, pw_gid=0))
    with pytest.raises(ValueError) as e:
        core_main.settings({"AWG_CORE_ROLE": "server", "AWG_CORE_AGENT_UID": "0"})
    assert "AWG_CORE_AGENT_UID" in str(e.value)
