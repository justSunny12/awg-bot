"""Подключение шлюза командой с провода класса `bot` над настоящим агентом и экраны, которые его зовут.

- команда, сообщение подключения, токен бота до кода, код и отмена — в журнале действий от
  `telegram:<номер>` нажавшего; повтор того же ключа команду второй раз не выпускает; пользователю —
  `denied{role}` и на чтения экранов подключения;
- экраны «🛰 Подключить шлюз» → команда → «✏️ Ввести код» → отмена идут операциями агента, а не
  прежними обёртками сопряжения;
- слушатель канала процесса даёт модулю порт: шаги сессии сопряжения из потока операции — в цикле
  слушателя с ожиданием итога; без цикла и из самого цикла — не сделаны; «слушатели заново» — не ждёт;
- раздел «🔧 Сервис» над одним клиентом агента — тот же экран, что над прежним слоем.

Цена ошибки: команда мимо журнала — кто выпустил ключи линка под токен, не найти; двойное касание —
два слота; экран, зовущий прежнюю обёртку, — шаги сессии сопряжения делаются дважды или ни разу.
"""
from __future__ import annotations

import asyncio
import base64

import pytest

from awgbot.agent.slots import model as m
from awgbot.bot.agent import ApiError
from awgbot.bot.callbacks import GwJoinCB, GwMarkCB
from awgbot.bot.handlers import settings as sh
from awgbot.bot.roles import MAIN
from awgbot.bot.screens import service
from awgbot.bot.states import GatewayJoinCode
from awgbot.runtime import linkserver
from awgbot.runtime.linkserver.common import _Session
from awgbot.util import gwlink
from tests.botagent import Thin
from tests.conftest import FakeCallback, FakeMessage, FakeState
from tests.integration import test_bot_slots_contract as _contract
from tests.integration.test_bot_slots_acts_contract import _Wire
from tests.integration.test_bot_slots_contract import ADMIN, USER, _as, _client, _journal, _slot1

pytestmark = pytest.mark.integration

slots = _contract.slots
TOKEN = "222222222:DUMMY-token-of-the-gateway-bot-aa"


@pytest.fixture()
def joinable(services, slots, monkeypatch):
    """Сцена подключения: токен команды из конфигов линка — заглушка, id заявок по порядку, токены ботов —
    в памяти."""
    from awgbot.domain.services.gwjoin import issue
    monkeypatch.setattr(services, "_gwjoin_token", lambda slot, jid, **k: "AWGJ1." + "DUMMY" * 8, raising=False)
    ids = iter(f"{n:016x}" for n in range(1, 100))
    monkeypatch.setattr(issue, "_new_id", lambda: next(ids))
    monkeypatch.setattr(services, "_gwjoin_kit", lambda: False, raising=False)
    monkeypatch.setattr(services, "_gw_firewall_refresh", lambda strict=False: None, raising=False)
    tokens: dict[int, str] = {}
    monkeypatch.setattr(services, "gw_bot_token", lambda slot=None: tokens.get(int(slot or 1), ""), raising=False)
    monkeypatch.setattr(services, "set_gw_bot_token", lambda t, slot=None: tokens.__setitem__(int(slot or 1), t),
                        raising=False)
    return slots, tokens


# ── провод ───────────────────────────────────────────────────────────────────

async def test_the_join_acts_from_the_chat_are_journalled_by_the_admin(services, joinable):
    (pi, _pi2), tokens = joinable
    _slot1(services, pi)
    agent = _client(services)
    await _as(ADMIN, "1:1:a", lambda: agent.slots.join_bot_put(2, TOKEN, None))
    assert tokens[2] == TOKEN
    got = await _as(ADMIN, "1:2:a", lambda: agent.slots.join_issue("new", None, None, m.BotChoice(token=None, keep=True)))
    assert (got.slot, got.rec.state, got.rec.no_bot) == (2, "waiting", False)
    await _as(ADMIN, "1:3:a", lambda: agent.slots.join_message(2, ADMIN, 41))
    assert (await _as(ADMIN, None, lambda: agent.slots.join(2))).msg.message == 41
    assert (await _as(ADMIN, "1:4:a", lambda: agent.slots.join_code(2, got.join, "K7F2QX"))).result == "wait"
    closed = await _as(ADMIN, "1:5:a", lambda: agent.slots.join_cancel(2, got.join))
    assert closed is not None and closed.revert == "" and services.gwjoin(2) == {}
    actor = f"telegram:{ADMIN}"
    assert _journal(services) == [(actor, f"slots.{op}", "ok") for op in
                                  ("join_bot_put", "join_issue", "join_message", "join_code", "join_cancel")]


async def test_a_repeated_press_issues_one_command(services, joinable, monkeypatch):
    seen: list[dict] = []
    real = services.agent.join.issue
    monkeypatch.setattr(services.agent.join, "issue", lambda **kw: seen.append(kw) or real(**kw))
    agent = _client(services)
    for _ in range(2):
        await _as(ADMIN, "u42", lambda: agent.slots.join_issue("new", None, None, m.BotChoice(token=None, keep=True)))
    assert len(seen) == 1 and [op for _a, op, _o in _journal(services)] == ["slots.join_issue"]


@pytest.mark.parametrize("op", ["join", "join_wait", "join_command", "join_peek", "candidates", "join_issue",
                                "join_message", "join_code", "join_cancel", "join_bot_put"])
async def test_a_user_gets_none_of_the_join_operations(services, joinable, make_active_client, op):
    make_active_client(name="U", tg_id=USER)
    agent = _client(services)
    jid = "0" * 16
    call = {"join": lambda: agent.slots.join(1), "join_wait": lambda: agent.slots.join_wait(1, jid),
            "join_command": lambda: agent.slots.join_command(1, jid), "join_peek": lambda: agent.slots.join_peek(),
            "candidates": lambda: agent.slots.candidates(),
            "join_issue": lambda: agent.slots.join_issue("new", None, None, m.BotChoice(token=None)),
            "join_message": lambda: agent.slots.join_message(1, USER, 5),
            "join_code": lambda: agent.slots.join_code(1, jid, "K7F2QX"),
            "join_cancel": lambda: agent.slots.join_cancel(1, jid),
            "join_bot_put": lambda: agent.slots.join_bot_put(1, TOKEN, None)}[op]
    with pytest.raises(ApiError) as e:
        await _as(USER, "1:9:u", call)
    assert (e.value.name, e.value.data.get("why")) == ("denied", "role")
    assert services.gwjoin_all() == []


async def test_the_candidates_are_the_former_ones(services, joinable):
    (pi, pi2), _tokens = joinable
    _slot1(services, pi)
    got = await _as(ADMIN, None, lambda: _client(services).slots.candidates())
    assert [(c.id, c.name, c.address) for c in got] == [(d.id, d.name, d.address) for d in services.gateway_candidates()]
    assert [c.id for c in got] == [pi2.id]


# ── слушатель канала: шаги сопряжения из потока операции ────────────────────

async def test_the_listener_takes_the_join_steps_from_a_thread(services, slots, monkeypatch):
    srv = linkserver.LinkServer(services)
    assert services.channel_join == srv.join_now
    assert srv.join_now("wrong", 1, 2) is False, "цикла слушателя нет — не сделано"
    key = gwlink.channel_key(base64.b64encode(b"DUMMY-LINK-KEY-FOR-TESTS-32BYTES").decode())
    sess = _Session(_Wire(), key)
    sess.cn = gwlink.new_nonce()
    srv._join_sessions[1] = sess
    srv._loop = asyncio.get_running_loop()
    assert await asyncio.to_thread(srv.join_now, "wrong", 1, 2) is True
    assert srv.join_now("wrong", 1, 1) is False, "из самого цикла ждать нельзя"
    ensured: list[object] = []

    async def ensure(svc):
        ensured.append(svc)
    monkeypatch.setattr(linkserver, "ensure", ensure)
    assert await asyncio.to_thread(srv.join_now, "ensure", 0) is True
    for _ in range(50):
        if ensured:
            break
        await asyncio.sleep(0.01)
    assert ensured == [services], "после новой заявки — полный подъём слушателя процесса"
    rebound: list[int] = []

    async def own_ensure():
        rebound.append(1)
    monkeypatch.setattr(srv, "ensure", own_ensure)
    assert await asyncio.to_thread(srv.join_now, "rebind", 0) is True
    assert rebound == [1], "после возврата — слушатели по адресам, и поток дождался"
    assert await asyncio.to_thread(srv.join_now, "refused", 1, "cancel") is True
    kinds = [gwlink.unpack(key, line, nonce=sess.cn)["t"] for line in sess.writer.lines]
    assert kinds == ["join_wrong", "join_refused"] and 1 not in srv._join_sessions


# ── экраны идут через агента ─────────────────────────────────────────────────

def _thin(services) -> Thin:
    services.ensure_admin_client()
    return Thin(services, ADMIN, role="admin")


def _acb(bot):
    nav = FakeMessage(chat_id=ADMIN, user_id=ADMIN, bot=bot)
    return FakeCallback(message=nav, user_id=ADMIN, bot=bot), nav


def _no_former(services, monkeypatch) -> None:
    """Прежние обёртки сопряжения экранам больше не нужны: позвали — тест падает."""
    for name in ("gwjoin_issue", "gwjoin_code", "gwjoin_cancel", "gwjoin_wait", "gwjoin_set_message",
                 "gwjoin_peek_slot", "gateway_candidates", "gwjoin_command_for"):
        monkeypatch.setattr(services, name, lambda *a, **k: pytest.fail("экран позвал прежнюю обёртку"),
                            raising=False)


async def test_the_join_screens_go_through_the_agent(services, joinable, fake_bot, monkeypatch):
    (pi, _pi2), tokens = joinable
    _slot1(services, pi)
    _no_former(services, monkeypatch)
    state = FakeState()
    cb, _nav = _acb(fake_bot)
    await _thin(services)(sh.gateway_new_yes, cb, GwMarkCB(action="new_yes", slot=0), state=state)
    msg = FakeMessage(text=TOKEN, chat_id=ADMIN, user_id=ADMIN, bot=fake_bot)
    await _thin(services)(sh.gateway_token_received, msg, state)
    assert tokens[2] == TOKEN
    rec = services.gwjoin(2)
    assert rec["state"] == "waiting" and len(rec["msg"]) == 2, "сообщение подключения запомнено заявке"
    cb, _nav = _acb(fake_bot)
    await _thin(services)(sh.gwjoin_code_ask, cb, GwJoinCB(action="code", slot=2, jid=rec["id"]), state=state)
    assert await state.get_state() is None, "шлюз не подключился — ввод не открыт"
    cb, _nav = _acb(fake_bot)
    await _thin(services)(sh.gwjoin_cancel, cb, GwJoinCB(action="cancel", slot=2, jid=rec["id"]), state=state)
    assert services.gwjoin(2) == {}
    ops = [op for _a, op, _o in _journal(services)]
    assert ops == ["slots.join_bot_put", "slots.join_issue", "slots.join_message", "slots.join_cancel"]


async def test_a_code_in_the_dialog_goes_through_the_agent(services, joinable, fake_bot, monkeypatch):
    (pi, _pi2), _tokens = joinable
    _slot1(services, pi)
    got = services.agent.join.issue(slot_id=None)
    _no_former(services, monkeypatch)
    state = FakeState()
    await state.set_state(GatewayJoinCode.value)
    await state.update_data(gwjoin_slot=2, gwjoin_id=got["state"]["id"])
    msg = FakeMessage(text="K7F", chat_id=ADMIN, user_id=ADMIN, bot=fake_bot)
    await _thin(services)(sh.gwjoin_code_received, msg, state)
    assert await state.get_state() == GatewayJoinCode.value.state, "не тот формат — ввод открыт"
    assert [op for _a, op, _o in _journal(services)] == ["slots.join_code"]


# ── «🔧 Сервис» над клиентом агента ──────────────────────────────────────────

async def test_the_service_section_over_the_agent_is_the_former_one(services, slots):
    from awgbot.bot import sections
    pi, _pi2 = slots
    _slot1(services, pi)
    services.gwlink_session_opened(1, "3.3.0", 2, ["cfg1", "confirm1", "token1"])
    agent = _client(services)
    text, markup = await _as(ADMIN, None, lambda: service.section(agent))
    old_text, old_markup = await sections.screen("svc", MAIN, services)
    assert text == old_text
    assert [[b.callback_data for b in r] for r in markup.inline_keyboard] == \
        [[b.callback_data for b in r] for r in old_markup.inline_keyboard]
    assert any("lk:do:pick" in (b.callback_data or "") for r in markup.inline_keyboard for b in r), \
        "шлюз умеет смену каналом — «🔑 Ключи линка» на месте"
