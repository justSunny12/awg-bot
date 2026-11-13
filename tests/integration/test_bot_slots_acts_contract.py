"""Действия слотов шлюзов с провода класса `bot` над настоящим агентом и экраны, которые их зовут.

- подсети, VPN-транзит, пинг, снятие слота, смена ключей и бот шлюза — в журнале действий от
  `telegram:<номер>` нажавшего; повтор того же ключа второй раз не исполняется; пользователю —
  `denied{role}`;
- ответы — то, что прежде собирали экраны из прежнего слоя: снятие — бывшее устройство, несёт ли
  трафик другой слот, строка токена, оставшаяся в файле окружения; отказ перекладки трафика — код
  со словами обвязки, слот на месте; бот шлюза — те же «шлюз без бота» и «убрать можно», что у
  прежних помощников экрана; токен с ответом Telegram запоминает, кто бот (ссылка карточки);
- слушатель канала процесса даёт модулю слотов порт: предложение новых ключей уходит шлюзу из
  потока операции и ждёт итога отправки; без цикла слушателя и из самого цикла — «не ушло» (уйдёт
  доставкой);
- экраны «🛑 Не шлюз?», «🔑 Сменить», «🤖 Токен бота» и «🚫 Убрать» идут через операции агента.

Цена ошибки: действие мимо журнала — кто снял слот, не найти; двойное касание — подсети записаны
дважды, ключи выпущены второй раз; снятие при неудавшейся перекладке — трафик в никуда.
"""
from __future__ import annotations

import asyncio
import base64

import pytest

from awgbot.agent.slots.acts import model as acts
from awgbot.bot import gwbot
from awgbot.bot.agent import ApiError
from awgbot.bot.callbacks import GwSlotCB, SetCB
from awgbot.bot.handlers import settings as sh
from awgbot.common.gwchan import id1
from awgbot.runtime import linkserver
from awgbot.runtime.linkserver.common import _Session
from awgbot.util import gwlink
from tests.botagent import Thin
from tests.conftest import FakeCallback, FakeMessage, FakeState
from tests.integration import test_bot_slots_contract as _contract
from tests.integration.test_bot_slots_contract import ADMIN, USER, _as, _client, _journal, _slot1, _slot2

pytestmark = pytest.mark.integration

TOKEN = "222222222:DUMMY-token-of-the-gateway-bot-aa"

slots = _contract.slots


# ── провод ───────────────────────────────────────────────────────────────────

async def test_the_slot_acts_from_the_chat_are_journalled_by_the_admin(services, slots, monkeypatch):
    pi, pi2 = slots
    _slot1(services, pi)
    _slot2(services, pi2)
    monkeypatch.setattr(services.agent.rekey, "stage", lambda slot, auto="": {"state": "staged"})
    monkeypatch.setattr(services, "forget_gw_bot_token", lambda slot=None: None)
    agent = _client(services)
    got = await _as(ADMIN, "1:1:a", lambda: agent.slots.lan_nets(2, "192.168.68.0/24 8.8.8.0/24"))
    assert got.kept == ["192.168.68.0/24"] and [(r.entry, r.why) for r in got.refused] == [("8.8.8.0/24", "public")]
    await _as(ADMIN, "1:2:a", lambda: agent.slots.lan_mode(2, True))
    assert services.db.gateway(2).lan_mode
    assert await _as(ADMIN, "1:3:a", lambda: agent.slots.ping(2)) == 61
    assert (await _as(ADMIN, "1:4:a", lambda: agent.slots.rekey(2))).sent is False
    assert await _as(ADMIN, "1:5:a", lambda: agent.slots.bot_off(2)) is False
    removed = await _as(ADMIN, "1:6:a", lambda: agent.slots.remove(2))
    assert (removed.device, removed.name, removed.active) == (pi2.id, "Pi2", True)
    actor = f"telegram:{ADMIN}"
    assert _journal(services) == [(actor, f"slots.{op}", "ok")
                                  for op in ("lan_nets", "lan_mode", "ping", "rekey", "bot_off", "remove")]


async def test_a_repeated_press_writes_the_subnets_once(services, slots, monkeypatch):
    pi, _pi2 = slots
    _slot1(services, pi)
    seen: list[str] = []
    real = services.agent.mark.lan_nets
    monkeypatch.setattr(services.agent.mark, "lan_nets", lambda slot, text: seen.append(text) or real(slot, text))
    agent = _client(services)
    for _ in range(2):
        await _as(ADMIN, "u77", lambda: agent.slots.lan_nets(1, "192.168.1.0/24"))
    assert seen == ["192.168.1.0/24"] and [op for _a, op, _o in _journal(services)] == ["slots.lan_nets"]


@pytest.mark.parametrize("op", ["lan_nets", "lan_mode", "ping", "remove", "rekey", "bot_put", "bot_off", "bot"])
async def test_a_user_gets_none_of_the_slot_acts(services, slots, make_active_client, op):
    pi, _pi2 = slots
    _slot1(services, pi)
    make_active_client(name="U", tg_id=USER)
    agent = _client(services)
    call = {"lan_nets": lambda: agent.slots.lan_nets(1, "192.168.1.0/24"),
            "lan_mode": lambda: agent.slots.lan_mode(1, False), "ping": lambda: agent.slots.ping(1),
            "remove": lambda: agent.slots.remove(1), "rekey": lambda: agent.slots.rekey(1),
            "bot_put": lambda: agent.slots.bot_put(1, TOKEN), "bot_off": lambda: agent.slots.bot_off(1),
            "bot": lambda: agent.slots.bot(1)}[op]
    with pytest.raises(ApiError) as e:
        await _as(USER, "1:9:u", call)
    assert (e.value.name, e.value.data.get("why")) == ("denied", "role")
    assert services.db.gateway(1) is not None


# ── ответы, как прежде собирали экраны ───────────────────────────────────────

async def test_a_refused_traffic_move_keeps_the_slot_and_says_the_script(services, slots, monkeypatch):
    pi, pi2 = slots
    _slot1(services, pi)
    _slot2(services, pi2)
    from awgbot.infra.routing import RoutingError

    def refuse(slot_id=None):
        raise RoutingError("DUMMY: маршрут не переложен")
    monkeypatch.setattr(services.agent.mark, "remove_slot", refuse)
    with pytest.raises(ApiError) as e:
        await _as(ADMIN, "1:20:a", lambda: _client(services).slots.remove(1))
    assert e.value.data == {"why": "switch", "detail": "DUMMY: маршрут не переложен"}
    assert services.db.gateway(1) is not None


async def test_a_token_left_in_the_env_is_named_by_the_answer(services, slots, monkeypatch):
    pi, _pi2 = slots
    _slot1(services, pi)
    monkeypatch.setattr(services, "gw_bot_token", lambda slot=None: TOKEN)
    monkeypatch.setattr(services, "forget_gw_bot_token", lambda slot=None: None)
    got = await _as(ADMIN, "1:21:a", lambda: _client(services).slots.remove(1))
    assert (got.token_var, got.token_path) == tuple(services.gw_token_env_info(1))
    assert got.active is False, "последний слот снят — трафик никто не несёт"


async def test_the_bot_read_is_the_former_screen_helpers(services, slots, monkeypatch):
    pi, _pi2 = slots
    _slot1(services, pi)
    agent = _client(services)
    for caps, snap in (([], {}), ([id1.CAP], {}), ([id1.CAP], {"adapters": []}),
                       ([id1.CAP], {"adapters": [{"p": "telegram", "handle": "pi_gw_bot", "name": "Pi"}]})):
        monkeypatch.setattr(services, "gwlink_agent_caps", lambda slot, c=caps: list(c))
        monkeypatch.setattr(services, "gwlink_snapshot", lambda slot, s=snap: dict(s))
        got = await _as(ADMIN, None, lambda: agent.slots.bot(1))
        assert got.no_bot == await gwbot.no_bot(services, 1), (caps, snap)
        assert got.removable == await gwbot.removable(services, 1), (caps, snap)


async def test_a_token_with_the_telegram_answer_is_remembered_for_the_card(services, slots, monkeypatch):
    pi, _pi2 = slots
    _slot1(services, pi)
    tokens: dict[int, str] = {}
    monkeypatch.setattr(services, "gw_bot_token", lambda slot=None: tokens.get(int(slot or 1), ""))
    monkeypatch.setattr(services, "set_gw_bot_token", lambda t, slot=None: tokens.__setitem__(int(slot or 1), t))
    monkeypatch.setattr(services, "channel_online", lambda slot: slot == 1, raising=False)
    me = acts.BotMe(id=222222222, username="pi_gw_bot", name="Pi")
    got = await _as(ADMIN, "1:30:a", lambda: _client(services).slots.bot_put(1, TOKEN, me))
    assert got == acts.BotPut(new_bot=False, online=True)
    assert services.gw_bot_identity(1) == {"username": "pi_gw_bot", "name": "Pi"}


# ── порт слушателя канала ────────────────────────────────────────────────────

class _Wire:
    def __init__(self):
        self.lines: list[bytes] = []

    def write(self, data: bytes) -> None:
        self.lines.append(data)

    async def drain(self) -> None:
        pass


async def test_the_listener_offers_the_keys_from_a_thread_and_waits_for_the_send(services, slots, monkeypatch):
    pi, _pi2 = slots
    _slot1(services, pi)
    srv = linkserver.LinkServer(services)
    assert services.channel_rekey == srv.rekey_now and services.channel_online == srv.online
    assert srv.rekey_now(1) is False, "цикла слушателя нет — не ушло"
    key = gwlink.channel_key(base64.b64encode(b"DUMMY-LINK-KEY-FOR-TESTS-32BYTES").decode())
    sess = _Session(_Wire(), key)
    sess.hello, sess.caps, sess.cn = True, ["cfg1", "confirm1"], gwlink.new_nonce()
    srv._sessions[1] = sess
    srv._loop = asyncio.get_running_loop()
    monkeypatch.setattr(services, "gateway_rekey_next_body", lambda slot, stage=False: {"id": "a1", "conf": "DUMMY",
                                                                                         "fp": "ab12"})
    monkeypatch.setattr(services, "gateway_rekey_cancel_peek", lambda slot: "")
    assert await asyncio.to_thread(srv.rekey_now, 1) is True
    assert [gwlink.unpack(key, line, nonce=sess.cn)["t"] for line in sess.writer.lines] == ["link_next"]
    assert srv.rekey_now(1) is False, "из самого цикла ждать нельзя — уйдёт доставкой"
    await asyncio.sleep(0)
    task = srv.__dict__.get("_deliver_task")
    assert task is not None, "доставка из цикла не назначена"
    await task
    assert srv.online(1) and not srv.online(2)


# ── экраны идут через агента ─────────────────────────────────────────────────

def _thin(services) -> Thin:
    services.ensure_admin_client()
    return Thin(services, ADMIN, role="admin")


def _acb(bot):
    nav = FakeMessage(chat_id=ADMIN, user_id=ADMIN, bot=bot)
    return FakeCallback(message=nav, user_id=ADMIN, bot=bot), nav


def _spy(monkeypatch, part, name: str) -> list[tuple]:
    seen: list[tuple] = []
    real = getattr(part, name)
    monkeypatch.setattr(part, name, lambda *a, **k: seen.append(a) or real(*a, **k))
    return seen


async def test_the_removal_screen_goes_through_the_agent(services, slots, fake_bot, monkeypatch):
    pi, pi2 = slots
    _slot1(services, pi)
    _slot2(services, pi2)
    seen = _spy(monkeypatch, services.agent.mark, "remove")
    cb, nav = _acb(fake_bot)
    await _thin(services)(sh.gw_slot_remove_yes, cb, GwSlotCB(action="remove_yes", slot=2))
    assert seen == [(2,)] and services.db.gateway(2) is None
    assert "Pi2 больше не шлюз" in nav.sent[-1][1]


async def test_the_keys_and_token_screens_go_through_the_agent(services, slots, fake_bot, monkeypatch):
    pi, _pi2 = slots
    _slot1(services, pi)
    services.gwlink_session_opened(1, "3.3.0", 2, ["cfg1", "confirm1", "token1", id1.CAP])
    monkeypatch.setattr(services.agent.rekey, "stage", lambda slot, auto="": {"state": "staged"})
    rekey = _spy(monkeypatch, services.agent.rekey, "rekey")
    off = _spy(monkeypatch, services.agent.token, "bot_off")
    monkeypatch.setattr(services, "forget_gw_bot_token", lambda slot=None: None)
    cb, _nav = _acb(fake_bot)
    await _thin(services)(sh.linkkeys_action, cb, SetCB(sec="lk", act="do", key="yes", val="1"))
    state = FakeState()
    cb, _nav = _acb(fake_bot)
    await _thin(services)(sh.gwtoken_action, cb, SetCB(sec="gtk", act="do", key="off", val="1"), state=state)
    assert rekey == [(1,)] and off == [(1,)] and services.gateway_bot_is_off(1)
