"""Сокет агента во входе шлюза (runtime/main/gateway.py, run_gateway): поднимается
рядом с клиентом канала — после него, с названным циклом процесса для ответа
серверу сразу; закрывается первым при остановке, и цикл снимается; не
поднялся — строка в журнале, шлюз доходит до поллинга.

Цена ошибки: сокет, поднятый до клиента канала или без цикла, — ответ с
терминала ждёт новой сессии; сокет, не закрытый при остановке, — файл сокета
мёртвого процесса, и следующий старт его не поднимет; неподнятый сокет,
уронивший вход, — шлюз без канала и монитора из-за команды терминала.

Сборка роли настоящая до конца run_gateway (подмены — у старта теста токена).
"""
from __future__ import annotations

import asyncio
import logging

import pytest

from awgbot.agent import serve
from awgbot.runtime import agentsock, guestlink, gwrelay, linkclient, quorum
from awgbot.runtime.main import common
from tests.unit.test_gateway_token_start import _Start

pytestmark = pytest.mark.unit


@pytest.fixture()
def quick(monkeypatch):
    monkeypatch.setattr(common, "SHUTDOWN_STEP_S", 0.05)


async def test_the_socket_rises_after_the_channel_and_closes_first(monkeypatch, tmp_path, quick):
    st = _Start(monkeypatch, tmp_path)
    seen: list[str] = []

    async def ensure(services, path=None):
        st.events.append(("socket", gwrelay._loop is asyncio.get_running_loop(), services is not None))
        return True

    def record(module, name):
        async def fn():
            seen.append(name)
        monkeypatch.setattr(module, "shutdown", fn)
    monkeypatch.setattr(agentsock, "ensure", ensure)
    for module, name in ((agentsock, "agentsock"), (quorum, "quorum"), (guestlink, "guestlink"),
                         (linkclient, "linkclient")):
        record(module, name)
    await st.run_to_polling()
    order = [e if isinstance(e, str) else e[0] for e in st.events]
    assert order.index("channel") < order.index("socket") < order.index("polling"), order
    assert ("socket", True, True) in st.events, "сокет поднят без цикла процесса для ответа серверу"
    assert seen == ["agentsock", "quorum", "guestlink", "linkclient"], seen
    assert gwrelay._loop is None, "цикл остановленного процесса остался названным"


async def test_a_socket_that_cannot_rise_does_not_stop_the_gateway(monkeypatch, tmp_path, quick, caplog):
    st = _Start(monkeypatch, tmp_path)
    (tmp_path / "run").write_text("x")                    # на месте каталога сокета — файл
    monkeypatch.setattr(serve, "SOCK", str(tmp_path / "run" / "agent.sock"))
    caplog.set_level(logging.ERROR, logger="awgbot.main")
    await st.run_to_polling()
    assert "polling" in st.events and "channel" in st.events
    assert any(r.levelno == logging.ERROR and r.name == "awgbot.main" for r in caplog.records), \
        "о неподнятом сокете в журнале ни строки"
    assert agentsock._server is None
