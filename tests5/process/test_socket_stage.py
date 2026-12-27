"""Сокет встаёт на место без смены umask процесса: временное имя — в подкаталоге, закрытом для всех, права и группа —
явно до переименования; после старта и после отказа в каталоге сокета нет ничего лишнего. Каталог сокета — и закрытый
(агент), и открытый группе на чтение (служба хоста).
"""
from __future__ import annotations

import os
import stat
from typing import Any

import pytest

from awgbot.agent import serve
from awgbot.agent.kernel.actlog import ActionLog
from awgbot.agent.kernel.idem import DbIdem
from awgbot.proto.transport.local import UnixServer
from tests5.roles._make import Rig


def listen(rig: Rig, path: str) -> UnixServer:
    return serve.listener(rig.assembled, bot_uid=os.getuid() + 1, idem=DbIdem(rig.kernel), log=ActionLog(rig.kernel),
                          seat=serve.Seat(rig.assembled) if rig.assembled.ui is not None else None, path=path,
                          group=os.getgid())


def no_umask(monkeypatch: pytest.MonkeyPatch) -> None:
    def umask(mask: int) -> int:
        raise AssertionError("umask процесса тронут")
    monkeypatch.setattr(os, "umask", umask)


@pytest.mark.parametrize("folder_mode", [0o700, 0o750])
async def test_the_socket_takes_its_place_closed_until_renamed_without_touching_umask(rig, sockdir, monkeypatch,
                                                                                       folder_mode):
    here = os.path.join(sockdir, "run")
    os.mkdir(here)
    os.chmod(here, folder_mode)
    path = os.path.join(here, "agent.sock")
    server = listen(rig, path)
    seen: list[tuple[int, int, int]] = []
    real = os.rename

    def rename(src: Any, dst: Any, **kw: Any) -> None:
        stage = os.lstat(os.path.dirname(src))
        sock = os.lstat(src)
        seen.append((stat.S_IMODE(stage.st_mode), stat.S_IMODE(sock.st_mode), sock.st_gid))
        real(src, dst, **kw)
    monkeypatch.setattr(os, "rename", rename)
    no_umask(monkeypatch)
    await server.start()
    try:
        assert seen == [(0o700, 0o660, os.getgid())], "под временным именем сокет открыт не так"
        assert os.listdir(here) == ["agent.sock"]
        assert stat.S_IMODE(os.lstat(path).st_mode) == 0o660, "сокет агента открыт не только владельцу и группе бота"
    finally:
        await server.close()
    assert os.listdir(here) == []


async def test_a_refused_socket_leaves_nothing_in_the_folder(rig, sockdir, monkeypatch):
    here = os.path.join(sockdir, "run")
    os.mkdir(here, 0o750)
    path = os.path.join(here, "agent.sock")
    server = listen(rig, path)

    def chown(*args: Any, **kw: Any) -> None:
        raise PermissionError("группа не дана")
    monkeypatch.setattr(os, "chown", chown)
    no_umask(monkeypatch)
    with pytest.raises(PermissionError):
        await server.start()
    assert os.listdir(here) == []
