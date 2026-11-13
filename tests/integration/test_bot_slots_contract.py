"""Модуль слотов на проводе класса `bot` (настоящий агент в процессе) и экраны слотов над ним.

- модуль выставлен операциями с телом; отзыв смены ключей тела не имеет и отвечает «нет такой
  операции» — как любая незнакомая, а не сбоем исполнителя;
- боту открыты подпись, предпочтительный слот, тумблер «SMB в туннеле», подсети и VPN-транзит,
  пинг, снятие слота, смена ключей, бот шлюза и подключение шлюза командой (команда, сообщение
  подключения, токен до кода, код, отмена — шаги слушателя канала в телах);
- подпись и предпочтение из чата — в журнале действий от `telegram:<номер>` нажавшего; повтор
  нажатия под тем же ключом второй раз не исполняется;
- чтения экранов слотов — администратору; пользователю — `denied{role}`;
- карточка слота над агентом даёт те же тексты и кнопки, что прежняя сборка состояния слота:
  карточка, «✏️ Изменить», подсети, снятие, ключи линка, VPN-транзит — с одним и двумя слотами, с
  подсетями, подписью, «шлюзом без бота» и непрочитанным на шлюзе; нет слота — `failed{no_slot}`;
- чтения для уже переведённых экранов (слоты смены ключей и токена в «🔧 Сервис», слот устройства,
  шлюзы на прежнем аплинке) и «SMB в туннеле» — те же ответы, что у прежних имён.

Цена ошибки: карточка, собранная над агентом не так, как прежде, — администратор видит другой
шлюз, другой канал или не видит отказа шлюза; действие мимо журнала — кто снял ⭐, не найти;
двойное касание — подпись переставлена дважды; пользователь, читающий карточку слота, видит линк,
адреса и бота шлюза администратора.
"""
from __future__ import annotations

import base64

import pytest

from awgbot.agent import serve
from awgbot.agent.slots import api as slots_api
from awgbot.bot import gwbot, keyboards as kb, texts
from awgbot.bot.agent import AgentClient, ApiError, scope
from awgbot.bot.screens import slots as sc
from awgbot.common import config
from awgbot.common.gwchan import id1
from awgbot.proto.ops import kind_of, ops_of
from awgbot.domain.services.gwchannel.common import chan

pytestmark = pytest.mark.integration

ADMIN = config.ADMIN_ID
USER = 5150
PRIV = base64.b64encode(b"\xab" * 32).decode()
NO_BODY = {"slots.rekey_cancel"}
OPENED = {"slots.label", "slots.prefer", "slots.smb_tunnel_put", "slots.lan_nets", "slots.lan_mode", "slots.ping",
          "slots.remove", "slots.rekey", "slots.bot_put", "slots.bot_off", "slots.join_issue", "slots.join_message",
          "slots.join_code", "slots.join_cancel", "slots.join_bot_put"}


@pytest.fixture()
def slots(services, make_active_client, monkeypatch):
    admin = make_active_client(name="Админ", tg_id=ADMIN, device_limit=0)
    pi = services.add_device(admin.id, "NASPi")
    pi2 = services.add_device(admin.id, "Pi2")
    monkeypatch.setattr(services, "_link_privkey", lambda gw=None: PRIV)
    monkeypatch.setattr(services, "_run_link_script", lambda mode, env=None: None)
    monkeypatch.setattr(services, "routing_link_ok", lambda: True)
    from awgbot.infra import routing as rt
    monkeypatch.setattr(rt.probes, "ping_peer", lambda iface="", **k: 61)
    monkeypatch.setattr(rt.probes, "link_peer_endpoint", lambda iface="": "203.0.113.10")
    services.ensure_admin_client()
    return services.db.get_device(pi.device_id), services.db.get_device(pi2.device_id)


def _slot1(services, dev):
    return services.db.gateway_add(dev.id, "awglink", 443, "10.99.99.0/30", slot_id=1)


def _slot2(services, dev):
    return services.db.gateway_add(dev.id, "awglink2", 8443, "10.99.99.4/30", slot_id=2)


def _client(services) -> AgentClient:
    return AgentClient.connect(serve.inproc(services.agent))


async def _as(uid: int, key: str | None, coro_fn):
    with scope(f"telegram:{uid}", key):
        return await coro_fn()


def _journal(services) -> list[tuple[str, str, str]]:
    with services.agent.kernel.tx() as cur:
        rows = cur.execute("SELECT actor, op, outcome FROM action_log ORDER BY id")
        return [tuple(r) for r in rows if r[1].startswith("slots.")]


def _labels(markup) -> list[tuple[str, str]]:
    return [(b.text, b.callback_data) for row in markup.inline_keyboard for b in row]


async def _both(services, agent, slot: int) -> tuple[dict, dict]:
    """(прежнее состояние карточки — сборка прежнего слоя и пометка «без бота»; то же над агентом)."""
    old = await gwbot.mark(services, services.gateway_screen_state(slot, lazy_ping=False))
    card = await _as(ADMIN, None, lambda: agent.slots.card(slot))
    new = sc.card_state(card, bot=services.bot_username or "", fleet=old.get("fleet"))
    return old, new


def _same_screens(old: dict, new: dict) -> None:
    assert texts.gateway_card_text(new, new["states"]) == texts.gateway_card_text(old, old["states"])
    assert texts.gateway_edit_text(new) == texts.gateway_edit_text(old)
    assert texts.gateway_lan_text(new) == texts.gateway_lan_text(old)
    assert texts.gateway_label_text(new) == texts.gateway_label_text(old)
    assert texts.gateway_keys_ask(new, True) == texts.gateway_keys_ask(old, True)
    for on in (True, False):
        assert texts.gateway_lan_ask(new, on, "") == texts.gateway_lan_ask(old, on, "")
    if old.get("device") is not None:
        other_old = next((x for x in old["states"] if x["gateway"].id != old["gateway"].id), None)
        other_new = next((x for x in new["states"] if x["gateway"].id != new["gateway"].id), None)
        assert texts.gateway_remove_ask(new["device"], state=new, other=other_new) == \
            texts.gateway_remove_ask(old["device"], state=old, other=other_old)
    two = len(old["states"]) > 1
    assert _labels(kb.gateway_card(new, back_to_list=two)) == _labels(kb.gateway_card(old, back_to_list=two))
    assert _labels(kb.gateway_edit_kb(new, two_slots=two)) == _labels(kb.gateway_edit_kb(old, two_slots=two))
    for key in ("no_bot", "attn", "active", "preferred", "link_ok", "unavailable", "display", "ext_ip", "peer_nets",
                "lan_twins", "active_display"):
        assert new.get(key) == old.get(key), key
    assert [x["display"] for x in new["states"]] == [x["display"] for x in old["states"]]


# ── провод ───────────────────────────────────────────────────────────────────

def test_the_module_is_served_by_the_operations_that_have_a_body(services):
    d = serve.dispatcher(services.agent)
    served = {name for name in d.ops if name.startswith("slots.")}
    contract = {f"slots.{n}" for n in ops_of(slots_api.Api, "slots")}
    assert served == contract - NO_BODY


async def test_an_operation_without_a_body_is_an_unknown_one(services, slots):
    agent = _client(services)
    with pytest.raises(ApiError) as e:
        await _as(ADMIN, "1:1:a", lambda: agent.slots.rekey_cancel(1))
    assert e.value.name == "unknown_op"


def test_only_the_slot_acts_with_a_body_are_open_to_the_bot():
    acts = {f"slots.{n}" for n, fn in ops_of(slots_api.Api, "slots").items() if kind_of(fn) == "act"}
    assert acts & serve.BOT_ACTS == OPENED
    assert not OPENED & serve.ACTS


async def test_the_admin_labels_and_prefers_from_the_chat_and_the_journal_names_him(services, slots):
    pi, pi2 = slots
    _slot1(services, pi)
    _slot2(services, pi2)
    agent = _client(services)
    await _as(ADMIN, "1:10:a", lambda: agent.slots.label(2, "дача"))
    await _as(ADMIN, "1:11:b", lambda: agent.slots.prefer(2))
    assert services.db.gateway(2).label == "дача" and services.db.gateway(2).preferred
    actor = f"telegram:{ADMIN}"
    assert _journal(services) == [(actor, "slots.label", "ok"), (actor, "slots.prefer", "ok")]


async def test_a_repeated_press_does_not_act_twice(services, slots, monkeypatch):
    pi, _pi2 = slots
    _slot1(services, pi)
    seen: list[str] = []
    real = services.agent.mark.set_label
    monkeypatch.setattr(services.agent.mark, "set_label", lambda slot, label: seen.append(label) or real(slot, label))
    agent = _client(services)
    await _as(ADMIN, "1:20:x", lambda: agent.slots.label(1, "офис"))
    await _as(ADMIN, "1:20:x", lambda: agent.slots.label(1, "офис"))
    assert seen == ["офис"] and [op for _a, op, _o in _journal(services)] == ["slots.label"]


async def test_a_missing_slot_is_refused_with_its_code(services, slots):
    agent = _client(services)
    calls = (lambda: agent.slots.card(5), lambda: agent.slots.prefer(5), lambda: agent.slots.label(5, "x"))
    for n, call in enumerate(calls):
        with pytest.raises(ApiError) as e:
            await _as(ADMIN, f"1:30:{n}", call)
        assert (e.value.name, e.value.data.get("why")) == ("failed", "no_slot")


@pytest.mark.parametrize("op", ["card", "smb_tunnel", "rekey_slots", "old_uplink", "label"])
async def test_a_user_reads_and_acts_on_no_slot(services, slots, make_active_client, op):
    pi, _pi2 = slots
    _slot1(services, pi)
    make_active_client(name="U", tg_id=USER)
    agent = _client(services)
    call = {"card": lambda: agent.slots.card(1), "smb_tunnel": lambda: agent.slots.smb_tunnel(),
            "rekey_slots": lambda: agent.slots.rekey_slots(), "old_uplink": lambda: agent.slots.old_uplink(),
            "label": lambda: agent.slots.label(1, "x")}[op]
    with pytest.raises(ApiError) as e:
        await _as(USER, "1:40:u", call)
    assert (e.value.name, e.value.data.get("why")) == ("denied", "role")
    assert _journal(services) == [] or all(o != "ok" for _a, _op, o in _journal(services))


# ── карточка над агентом = прежняя сборка ────────────────────────────────────

async def test_one_slot_card_is_the_former_card(services, slots):
    pi, _pi2 = slots
    _slot1(services, pi)
    _same_screens(*await _both(services, _client(services), 1))


async def test_two_slots_with_subnets_transit_and_label_are_the_former_cards(services, slots):
    pi, pi2 = slots
    _slot1(services, pi)
    _slot2(services, pi2)
    services.agent.mark.set_lan_subnets(2, "192.168.68.0/24 192.168.70.0/24")
    services.agent.gwpeers.set_lan_mode(2, True)
    services.agent.mark.set_label(2, "дача")
    services.gateway_set_preferred(2)
    agent = _client(services)
    for slot in (1, 2):
        _same_screens(*await _both(services, agent, slot))


async def test_a_botless_gateway_with_unread_notices_is_the_former_card(services, slots, monkeypatch):
    pi, _pi2 = slots
    _slot1(services, pi)
    monkeypatch.setattr(services, "gwlink_agent_caps", lambda slot: [id1.CAP])
    monkeypatch.setattr(services, "gwlink_snapshot", lambda slot: {"adapters": [], "attn": 3})
    old, new = await _both(services, _client(services), 1)
    assert new["no_bot"] is True and new["attn"] == 3
    _same_screens(old, new)


async def test_a_gateway_with_its_bot_and_without_a_count_is_the_former_card(services, slots, monkeypatch):
    pi, _pi2 = slots
    _slot1(services, pi)
    monkeypatch.setattr(services, "gwlink_agent_caps", lambda slot: [id1.CAP])
    monkeypatch.setattr(services, "gwlink_snapshot", lambda slot: {
        "adapters": [{"p": "telegram", "handle": "pi_gw_bot", "name": "Pi"}], "attn": "много"})
    old, new = await _both(services, _client(services), 1)
    assert new["no_bot"] is False and "attn" not in new
    _same_screens(old, new)


# ── чтения для переведённых экранов ──────────────────────────────────────────

async def test_the_service_device_and_migration_reads_are_the_former_ones(services, slots):
    pi, pi2 = slots
    _slot1(services, pi)
    _slot2(services, pi2)
    agent = _client(services)
    rekey = await _as(ADMIN, None, lambda: agent.slots.rekey_slots())
    token = await _as(ADMIN, None, lambda: agent.slots.token_slots())
    assert [(n.slot, n.name) for n in rekey] == [tuple(x) for x in services.gateway_rekey_slots()]
    assert [(n.slot, n.name) for n in token] == [tuple(x) for x in services.gateway_token_slots()]
    assert await _as(ADMIN, None, lambda: agent.slots.by_device(pi2.id)) == 2
    assert await _as(ADMIN, None, lambda: agent.slots.by_device(999)) is None
    old = services.gwcfg_old_uplink()
    got = await _as(ADMIN, None, lambda: agent.slots.old_uplink())
    assert [(u.name, u.slot) for u in got] == [(name, slot) for name, _bot, slot in old]
    for u in got:
        assert u.no_bot == await gwbot.no_bot(services, u.slot)


async def test_the_smb_toggle_read_is_the_former_one(services, slots):
    agent = _client(services)
    got = await _as(ADMIN, None, lambda: agent.slots.smb_tunnel())
    assert got.on == services.smb_tunnel_on()
    from awgbot.bot.texts.refusals.slots import SMB_BLOCKED
    assert SMB_BLOCKED.get(got.blocked, "") == chan(services).smb.unavailable()
