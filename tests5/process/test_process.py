"""Процесс агента поднимается с настоящей сборкой сервера и шлюза над службой хоста — сборкой службы хоста над
подставной системой (`tests5/kit/core`) за настоящим сокетом с классом `agent` по uid теста.

Бот — клиент сокета агента с подставным исполнителем порта интерфейса; uid бота — uid теста. Класс `cli` по
сокету без root не проверить — его держат функция классов и тесты диспетчера. Такты, которые ходят в сеть,
здесь не исполняются (журнал входа пишет их первый ход), слушатель канала слотов — без сети.
"""
from __future__ import annotations

import asyncio
import os

import pytest

from awgbot.agent import main, roles, serve as agent_serve
from awgbot.agent.channels.telegram import api as telegram_api, serves as telegram_serves
from awgbot.core import dispatch as core_dispatch
from awgbot.proto.dispatch import Dispatcher
from awgbot.proto.errors import RemoteError
from awgbot.proto.transport.local import UnixServer, connect_unix
from tests5.kit.core import assembly
from tests5.kit.core.system import FakeSystem
from tests5.process._agent import Journal, conf_of, until, watchers_alive
from tests5.process.test_listener import FakeUi
from tests5.roles import _make


async def _connect(path: str, ui: FakeUi):
    own = Dispatcher(classes=frozenset({"agent"}), primary=frozenset({"agent"}))
    own.add(agent_serve.BOT, telegram_api.Ui, ui)
    for _ in range(int(_make.LIMIT_S / 0.05)):                  # сокет есть с привязки, слушает — чуть позже
        try:
            return await connect_unix(path, part="bot", via=agent_serve.PART, dispatcher=own, shares={"agent": 2},
                                      peer_class="agent")
        except OSError:
            await asyncio.sleep(0.05)
    raise AssertionError("сокет агента не принял соединение")


@pytest.mark.parametrize("role", ["server", "gateway"])
async def test_the_agent_process_comes_up_over_the_host_service(role, tmp_path, sockdir,
                                                                                   monkeypatch):
    Journal(monkeypatch, jobs_run=True)
    monkeypatch.setattr("awgbot.agent.slots.channel.transport.Tcp.listen", lambda self, addr, port: _make._Silent())
    built: list[roles.Assembled] = []
    real = main._assemble

    def assemble(*args):
        built.append(real(*args))
        return built[-1]
    monkeypatch.setattr(main, "_assemble", assemble)

    conf = conf_of(tmp_path, sockdir, role, bot_uid=os.getuid())
    core = assembly.assemble(FakeSystem(tmp_path / "core5").env(role=role))
    host = UnixServer(conf.core_sock, assembly.dispatcher_of(core), part="core",
                      classify=core_dispatch.classify(os.getuid(), unit=lambda pid: None), shares=core_dispatch.SHARES,
                      mode=0o660)
    await host.start()
    stop = asyncio.Event()
    agent = asyncio.ensure_future(main.serve(conf, stop))
    try:
        await until(lambda: os.path.exists(conf.sock) or agent.done(), "сокет агента")
        assert not agent.done(), agent.result()
        if role == "gateway":
            assert built[0].ui is None
            with pytest.raises(RemoteError):
                peer, reading = await _connect(conf.sock, FakeUi())
                try:
                    await peer.hello()
                finally:
                    peer.shut()
                    await asyncio.gather(reading, return_exceptions=True)
        else:
            peer, reading = await _connect(conf.sock, FakeUi(4242, "Alpha"))
            welcome = await peer.hello()
            assert welcome.caps == (*roles.ORDER[role], role), "привет называет не модули роли"
            one = built[0]
            channel = one.of("channels.telegram").api
            await until(lambda: channel.adapter().on, "адаптер канала")
            assert (channel.adapter().number, channel.adapter().name) == (4242, "Alpha")

            internal = next(op for op, rule in sorted(one.rules.items()) if not rule.roles and not rule.anyone
                            and op.rpartition(".")[2] in one.served.get(op.rpartition(".")[0], ()))
            with pytest.raises(RemoteError) as e:
                await peer.call(internal, {}, actor="telegram:4242")
            assert e.value.name == "unknown_op", f"{internal}: {e.value.name}"
            assert await peer.call("access.whoami", {}, actor="telegram:4242") is not None

            peer.shut()
            await asyncio.gather(reading, return_exceptions=True)
            await until(lambda: isinstance(one.ui.get(), telegram_serves.NoUi), "снятие исполнения порта")
    finally:
        stop.set()
        await asyncio.wait_for(asyncio.gather(agent, return_exceptions=True), 3 * main.TASK_STOP_S)
        await host.close()
        assembly.close(core)
    agent.result()
    assert not os.path.lexists(conf.sock), "сокет агента остался после остановки"
    assert not watchers_alive()
