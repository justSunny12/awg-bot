"""Роль стенда экранов в своём процессе — лицо агента у мира: выпуск процесса роли виден боту по сокету агента,
операции модулей возвращают те же типы и отказы, такты и долгие задачи идут в процессе роли, терминал хоста — класс
`cli` с журналом действий роли, перезапуск на другом выпуске сохраняет базу, счёт кодов и пробелы службы хоста,
файл адреса линка убитого процесса снимает мир.

Функции, которые исполняет процесс роли, — в этом модуле (`run "tests5.bot.screens.test_role_remote:_имя"`).
"""
from __future__ import annotations

import asyncio
import logging
import os
import stat
import threading
from pathlib import Path
from typing import Any, AsyncIterator

import pytest

from awgbot.agent.gw.channel.model import State
from awgbot.agent.updates import api as updates_api
from awgbot.proto import release as own_release
from awgbot.proto.errors import ApiError
from tests5.bot.screens.kit import proc_role
from tests5.bot.screens.kit import world_gw as GW
from tests5.bot.screens.kit.agent import LINE, VERSION, Codes
from tests5.bot.screens.kit.bot import connect
from tests5.bot.screens.kit.clockfile import WorldClock
from tests5.bot.screens.kit.host_gw import ANSWERS, HOST, GatewayHost
from tests5.bot.screens.kit.link import LinkDir
from tests5.bot.screens.kit.proc import RoleError
from tests5.bot.screens.kit.remote import RemoteAgent, launch
from tests5.bot.screens.kit.world import World
from tests5.bot.screens.kit.world_updates import Releases

HERE = __name__
NEW = "1.3.0"                        # выпуск роли в своём процессе: у процесса тестов — стенда (`VERSION`)
ADDR, PORT = "192.0.2.1", 51820      # адрес линка, который слушает роль

_held: list[Any] = []                # слушатели линка процесса роли: живут, пока жив процесс


def _listen(addr: str, port: int) -> None:
    _held.append(proc_role.current().links.listen(addr, port))


def _info(text: str) -> None:
    logging.getLogger("tests5.role").info(text)


def _links(sockdir: str) -> Path:
    return Path(sockdir) / "l"                 # путь файла адреса короче предела AF_UNIX


@pytest.fixture
async def gateway(tmp_path: Path, sockdir: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[RemoteAgent]:
    monkeypatch.setattr(own_release, "VERSION", VERSION)
    monkeypatch.setattr(own_release, "LINE", LINE)
    clock = WorldClock(tmp_path / "now")
    remote = await launch(tmp_path / "gw", sockdir, role="gateway", name=HOST, clock=clock, links=_links(sockdir),
                          model=GatewayHost(), nets={"updates": Releases()}, version=NEW)
    yield remote
    await remote.down()                  # перезапущенную роль останавливает сам тест


async def test_the_bot_hears_the_release_of_the_role_process_not_of_the_test_process(gateway, tmp_path):
    bot = await connect(gateway.path, tmp_path / "gw", gateway.clock)
    try:
        w = World(gateway, bot.link, gateway.clock)
        await GW.admin(w)
        got = await w.wire(w.admin, updates_api.Api, "updates", "installed")
        await w.wire(w.admin, updates_api.Api, "updates", "check")
    finally:
        await bot.close()
    assert (got.version, own_release.VERSION) == (NEW, VERSION)
    assert gateway.nets["updates"].asked, "сетевой порт сборки у мира не позван"


async def test_module_answers_and_refusals_cross_the_boundary_as_themselves(gateway):
    assert isinstance(gateway.api("gw.channel").state(), State)
    with pytest.raises(ApiError) as refused:
        gateway.api("identity").get(424242)
    assert refused.value.name == "failed" and refused.value.data.get("why") == "no_participant"


async def test_ticks_and_long_tasks_run_in_the_role_process_and_stop_in_time(gateway):
    before = len(gateway.host.calls)
    await asyncio.to_thread(gateway.tick, "gw.mon.tick")
    assert len(gateway.host.calls) > before, "такт не дошёл до службы хоста мира"
    with pytest.raises(AssertionError, match="gw.nope"):
        gateway.tick("gw.nope")
    with gateway.tasks(("gw.channel.session", "slots.channel")) as found:
        assert found == ["gw.channel.session"]
        assert "gw.channel.session" not in {t.name for t in threading.enumerate()}


async def test_the_host_terminal_is_a_cli_client_written_to_the_role_action_log(gateway):
    term = gateway.terminal()
    assert term.progress() is None
    with pytest.raises(ApiError):
        term.begin("DUMMY" * 4)                                    # команда по форме, но не команда сервера
    acts = [(actor.split(":")[0], op) for actor, op, _ in gateway.acts()]
    assert ("cli", "gw.join.begin") in acts, acts


async def test_a_restart_on_another_release_keeps_the_base_the_code_count_and_the_host_gaps(
        tmp_path, sockdir, monkeypatch):
    monkeypatch.setattr(own_release, "VERSION", VERSION)
    clock = WorldClock(tmp_path / "now")
    codes = Codes()
    model = GatewayHost()
    remote = await launch(tmp_path / "gw", sockdir, role="gateway", name=HOST, clock=clock, links=_links(sockdir),
                          model=model, codes=codes)
    try:
        first = remote.api("identity").admin_code("first").code
        await GW.admin(World(remote, None, clock))         # мир без бота: только `inner`
        seen = set(remote.host.ops())
        await asyncio.to_thread(remote.tick, "gw.mon.tick")
        gap = next(op for op in remote.host.ops() if op in ANSWERS and op not in seen)
        remote.host.reset(gap)
        await asyncio.to_thread(remote.tick, "gw.mon.tick")
        assert remote.unanswered() == [gap]
        remote.host.answer_with(gap, getattr(model, ANSWERS[gap]))      # служба хоста снова отвечает
        old, fresh = remote, await remote.restart(NEW)
        remote = fresh
        assert fresh.api("updates").installed().version == NEW
        assert fresh.api("identity").admin() is not None, "база роли после перезапуска — не та"
        second = fresh.api("identity").admin_code("add").code
        assert second != first and codes.n == 2, (first, second)
        assert fresh.unanswered() == [gap]
        with pytest.raises(RoleError):
            old.api("updates").installed()                              # прежний процесс больше не отвечает
    finally:
        await remote.down()


async def test_the_world_removes_the_link_file_of_a_killed_role(gateway):
    links = LinkDir(_links(os.path.dirname(gateway.path)))
    gateway.proc.call("run", f"{HERE}:_listen", ADDR, PORT)
    gateway.kill()
    where = Path(links.path) / f"{ADDR}-{PORT}"
    assert stat.S_ISSOCK(os.stat(where).st_mode), "убитый процесс снял файл сам"
    fresh = await gateway.restart()
    try:
        assert links.listening() == []
        fresh.proc.call("run", f"{HERE}:_listen", ADDR, PORT)       # адрес свободен для нового процесса
        assert links.listening() == [(ADDR, PORT)]
    finally:
        await fresh.down()
    assert links.listening() == [], "файл адреса пережил остановку роли"


async def test_the_role_logs_at_the_level_of_the_test_process(gateway, caplog):
    caplog.set_level(logging.INFO)
    fresh = await gateway.restart()
    try:
        assert fresh.job.log_level == logging.INFO
        fresh.proc.call("run", f"{HERE}:_info", "DUMMY role info")
        assert ("tests5.role", logging.INFO, "DUMMY role info") in [
            (r.name, r.levelno, r.getMessage()) for r in caplog.records]
    finally:
        await fresh.down()
