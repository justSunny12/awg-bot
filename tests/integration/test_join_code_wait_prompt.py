"""Переспрос в открытом вводе кода, когда шлюз ещё не подключился.

Код прислан, а сессии сопряжения нет (шлюз переподключается или ещё ставится):
ответ — своя строка переспроса (`JOIN_CODE_WAIT_RETRY`), а не всплывашка кнопки
(`JOIN_CODE_WAIT`): ввод открыт, под ответом «✖️ Отмена», и строка называет команду,
которой код показывают на шлюзе без экрана. Всплывашка «✏️ Ввести код» до
подключения шлюза — прежняя строка.

Цена ошибки: «код появится в конце установки» у давно стоящего шлюза — человек не
понимает, что ввод открыт, и снова жмёт кнопку.
"""
from __future__ import annotations

import pytest

from awgbot.bot.callbacks import GwJoinCB
from awgbot.bot.texts.routing import join as jt
from awgbot.util import joinsas
from tests.conftest import FakeCallback, FakeMessage, FakeState
from tests.integration import _join_common as jc
from tests.integration._join_common import ADMIN, Gateway, connect

pytestmark = pytest.mark.integration
admin, vps = jc.admin, jc.vps                    # фикстуры сцены


def _thin(services):
    """Обработчик над клиентом агента от администратора (tests/botagent.Thin)."""
    from tests.botagent import Thin
    services.ensure_admin_client()
    return Thin(services, ADMIN, role="admin")


async def test_a_code_without_a_pairing_session_gets_its_own_prompt(services, vps, fake_bot):
    from awgbot.bot.handlers.settings import gwjoin as h
    from awgbot.bot.states import GatewayJoinCode
    res = services.agent.join.issue()
    jid = res["state"]["id"]
    state = FakeState()
    await state.set_state(GatewayJoinCode.value)
    await state.update_data(gwjoin_slot=1, gwjoin_id=jid)
    stale = Gateway(res["command"])
    first = connect(services, stale, 1)
    services.gwjoin_session_closed(1, first["sid"])
    msg = FakeMessage(text=joinsas.show(stale.code), chat_id=ADMIN, user_id=ADMIN, bot=fake_bot)
    await _thin(services)(h.gwjoin_code_received, msg, state)
    answers = [s for s in msg.sent if s[0] == "answer"]
    assert answers and answers[-1][1] == jt.JOIN_CODE_WAIT_RETRY, answers
    assert answers[-1][2] is not None, "под переспросом нет «✖️ Отмена»"
    assert await state.get_state() == GatewayJoinCode.value.state


async def test_the_button_before_the_gateway_connects_keeps_the_former_toast(services, vps, fake_bot):
    from awgbot.bot.handlers.settings import gwjoin as h
    res = services.agent.join.issue()
    jid = res["state"]["id"]
    cb = FakeCallback(data=GwJoinCB(action="code", slot=1, jid=jid).pack(), user_id=ADMIN, bot=fake_bot)
    await _thin(services)(h.gwjoin_code_ask, cb, GwJoinCB(action="code", slot=1, jid=jid), state=FakeState())
    assert cb.answers == [(jt.JOIN_CODE_WAIT, True)]


def test_the_prompt_is_a_new_line_and_names_the_status_command():
    assert jt.JOIN_CODE_WAIT_RETRY != jt.JOIN_CODE_WAIT
    assert "<code>sudo awg-bot join --status</code>" in jt.JOIN_CODE_WAIT_RETRY
    assert jt.JOIN_CODE_WAIT_RETRY[0] == jt.JOIN_CODE_FORMAT[0], "значок не как у соседних переспросов"
    assert not jt.JOIN_CODE_WAIT_RETRY.endswith(".")
