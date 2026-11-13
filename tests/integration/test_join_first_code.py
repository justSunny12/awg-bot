"""Первый код подключения стоящего шлюза — с обеих сторон.

Сервер: слова, которые клиент канала шлюза пропускает в сессию сопряжения
(`JOIN_WORDS`), боевой слушатель разбирает, не обрывая сессию (обрыв обнуляет код
на экране шлюза); любое другое слово по-прежнему рвёт её.

Бот сервера: ответ «шлюз ещё не подключился» на присланный код ввод не закрывает —
новый код с экрана шлюза принимается без нового нажатия «✏️ Ввести код».
"""
from __future__ import annotations

import asyncio
import logging

import pytest

from awgbot.agent.gw.channel.common import JOIN_WORDS
from awgbot.util import joinsas
from tests.conftest import FakeMessage, FakeState
from tests.integration import _join_common as jc
from tests.integration._join_common import ADMIN, Gateway, connect
from tests.integration import test_join_quarantine as _q
from tests.integration.test_join_quarantine import _hello

pytestmark = pytest.mark.integration
admin, vps, join = jc.admin, jc.vps, _q.join      # фикстуры сцены и слушателя сопряжения

SERVER_LOG = "awgbot.runtime.linkserver.common"
GUARD_S = 5                                       # предохранитель ожидания конца сессии


async def _broken_on(services, join, caplog, words: list[str]) -> list:
    """Слова шлюза подряд в сессию сопряжения, затем конец сессии: что сервер назвал
    причиной обрыва (вид слова в строке журнала)."""
    caplog.set_level(logging.WARNING, logger=SERVER_LOG)
    gw, _side, first = await _hello(join)
    assert first["t"] == "join_eph", first
    for word in words:
        await gw.send(word, {"id": "a1b2c3d4e5f6", "state": "ready"})
    await asyncio.wait_for(gw.reader.read(), GUARD_S)           # сервер закрыл сессию — EOF
    await gw.close()
    return [r.args[1] for r in caplog.records if r.name == SERVER_LOG and len(r.args or ()) == 2
            and r.args[0] == 1]


@pytest.mark.parametrize("word", sorted(JOIN_WORDS))
async def test_the_pairing_words_of_the_gateway_do_not_break_the_session(services, join, caplog, word):
    assert await _broken_on(services, join, caplog, [word, "snap"]) == ["snap"]


async def test_any_other_word_still_breaks_the_session(services, join, caplog):
    assert await _broken_on(services, join, caplog, ["snap"]) == ["snap"]


async def test_after_wait_the_input_stays_open_and_the_next_code_is_taken(services, vps, fake_bot, monkeypatch):
    from awgbot.bot.handlers.settings import gwjoin as h
    from awgbot.bot.states import GatewayJoinCode
    from tests.botagent import Thin
    accepted: list[int] = []

    def step(name, slot, arg=0):
        # шаг слушателя канала, который операция кода делает сама: «секреты живой сессии»
        if name == "accepted":
            accepted.append(slot)
        return True
    monkeypatch.setattr(services, "channel_join", step, raising=False)
    services.ensure_admin_client()
    thin = Thin(services, ADMIN, role="admin")
    res = services.agent.join.issue()
    jid = res["state"]["id"]
    state = FakeState()
    await state.set_state(GatewayJoinCode.value)
    await state.update_data(gwjoin_slot=1, gwjoin_id=jid)
    # сессия, в которой человек прочёл код, оборвалась — код больше ничего не значит
    stale = Gateway(res["command"])
    first = connect(services, stale, 1)
    services.gwjoin_session_closed(1, first["sid"])
    msg = FakeMessage(text=joinsas.show(stale.code), chat_id=ADMIN, user_id=ADMIN, bot=fake_bot)
    await thin(h.gwjoin_code_received, msg, state)
    assert await state.get_state() == GatewayJoinCode.value.state, "ввод кода закрыт ответом «ещё не подключился»"
    answers = [s for s in msg.sent if s[0] == "answer"]
    assert answers and answers[-1][2] is not None, "под ответом нет «✖️ Отмена»"
    assert services.gwjoin(1)["attempts"] == 0 and accepted == []
    # шлюз переподключился — новый код с его экрана, без нового нажатия
    fresh = Gateway(res["command"])
    connect(services, fresh, 1)
    msg = FakeMessage(text=joinsas.show(fresh.code), chat_id=ADMIN, user_id=ADMIN, bot=fake_bot)
    await thin(h.gwjoin_code_received, msg, state)
    assert accepted == [1] and services.gwjoin(1)["state"] == "accepted"
    assert await state.get_state() is None
