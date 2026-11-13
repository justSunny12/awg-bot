"""Экран «🛰 Шлюзы» и строка набора карточки слота над настоящим агентом (провод класса `bot`).

- строки слотов и новые слоты в сопряжении — чтение `slots.overview` (администратору; пользователю —
  `denied{role}`), оно идёт в пачку; строки — те же, что у карточки слота;
- экран над агентом даёт те же текст и кнопки, что прежняя сборка: один и два слота, подписи,
  предпочтительный, лежащий резерв, новый слот в сопряжении; из чата он не зовёт прежние строки
  слотов и сопряжения, а возвраты на него с карточки (SMB, переключение, снятие) — тоже, и листают
  страницу списка чата, где нажали;
- строка набора карточки — чтение `updates.fleet_card`: карточка с ней та же, что прежняя, в
  состояниях шлюза в наборе (выпуск набора, догон не прошёл и повтор назначен, повторы исчерпаны,
  шлюз не отвечает, идёт ход, шлюз не на связи, агент без команды обновления, сборка не из выпуска);
  слова причины неудачи по коду — те же, что прежний слой строил к хранимой причине;
- мост прежнего слоя для этих двух мест снят.

Цена ошибки: экран «🛰 Шлюзы», тихо собранный прежним слоем, байт в байт тот же — снимки этого не
видят; строка набора с другой причиной или без повтора — администратор не узнаёт, что шлюз отстал от
выпуска; чтение экрана, открытое пользователю, — он видит линки и шлюзы администратора.
"""
from __future__ import annotations

import base64

import pytest

from awgbot.agent import serve
from awgbot.agent.updates.fleet._common import why_rec
from awgbot.agent.updates.model import Reason
from awgbot.bot import gwbot, keyboards as kb, texts
from awgbot.bot.agent import AgentClient, ApiError, scope
from awgbot.bot.callbacks import GwSlotCB, SetCB
from awgbot.bot.handlers.settings import render, slotcards
from awgbot.bot.screens import fleet as fleetview
from awgbot.bot.screens import gateways as gws
from awgbot.bot.screens import slots as sc
from awgbot.bot.texts import fleet as ft
from awgbot.common import config, settings
from awgbot.domain.fleet.words import Words
from tests.botagent import dispatcher_of
from tests.botkit import Chat

pytestmark = pytest.mark.integration

ADMIN = int(config.ADMIN_ID)
USER = 5152
PRIV = base64.b64encode(b"\xab" * 32).decode()
V0, V1 = "v1.2.3", "v1.3.0"


def _boom(*_a, **_k):
    raise AssertionError("прежний слой позван мимо агента")


@pytest.fixture()
def slots(services, make_active_client, monkeypatch):
    """Администратор, два устройства; доступ через шлюзы в сборке и включён."""
    monkeypatch.setattr(config, "ROUTING_ENABLED", True)
    admin = make_active_client(name="Админ", tg_id=ADMIN, device_limit=0)
    pi = services.add_device(admin.id, "NASPi")
    pi2 = services.add_device(admin.id, "Pi2")
    monkeypatch.setattr(services, "_link_privkey", lambda gw=None: PRIV)
    monkeypatch.setattr(services, "_run_link_script", lambda mode, env=None: None)
    monkeypatch.setattr(services, "routing_link_ok", lambda: True)
    monkeypatch.setattr(services, "bot_username", "test_bot", raising=False)
    from awgbot.infra import routing as rt
    monkeypatch.setattr(rt.probes, "ping_peer", lambda iface="", **k: 61)
    monkeypatch.setattr(rt.probes, "link_peer_endpoint", lambda iface="": "203.0.113.10")
    services.ensure_admin_client()
    settings.set_value("app.routing.enabled", True)
    return services.db.get_device(pi.device_id), services.db.get_device(pi2.device_id)


def _slot1(services, dev):
    return services.db.gateway_add(dev.id, "awglink", 443, "10.99.99.0/30", slot_id=1)


def _slot2(services, dev):
    return services.db.gateway_add(dev.id, "awglink2", 8443, "10.99.99.4/30", slot_id=2)


def _client(services) -> AgentClient:
    return AgentClient.connect(serve.inproc(services.agent))


async def _as(uid: int, coro_fn):
    with scope(f"telegram:{uid}", None):
        return await coro_fn()


def _labels(markup) -> list[tuple[str, str]]:
    return [(b.text, b.callback_data) for row in markup.inline_keyboard for b in row]


async def _same_screen(services) -> str:
    """Экран над агентом против прежней сборки (вне события `render` собирает его прежним слоем)."""
    agent = _client(services)
    old_text, old_kb = await render.gateways_screen(services)
    new_text, new_kb = await _as(ADMIN, lambda: gws.screen(agent, chat_id=ADMIN, bot_username="test_bot"))
    assert new_text == old_text
    assert _labels(new_kb) == _labels(old_kb)
    return new_text


# ── чтение строк ─────────────────────────────────────────────────────────────

async def test_the_rows_are_the_rows_of_the_card_and_go_into_a_batch(services, slots):
    pi, pi2 = slots
    _slot1(services, pi)
    _slot2(services, pi2)
    agent = _client(services)
    got, smb = await _as(ADMIN, lambda: agent.batch(agent.slots.overview.call(), agent.slots.smb_tunnel.call()))
    card = await _as(ADMIN, lambda: agent.slots.card(1))
    assert got.rows == card.rows and got.joins == []
    assert smb.on is False
    assert [sc.row_state(r)["display"] for r in got.rows] == [x["display"] for x in services.gateway_states()]


async def test_a_user_does_not_read_the_rows(services, slots, make_active_client):
    pi, _pi2 = slots
    _slot1(services, pi)
    make_active_client(name="U", tg_id=USER)
    agent = _client(services)
    with pytest.raises(ApiError) as e:
        await _as(USER, lambda: agent.slots.overview())
    assert (e.value.name, e.value.data.get("why")) == ("denied", "role")


async def test_a_new_slot_in_pairing_is_its_former_card(services, slots, monkeypatch):
    pi, _pi2 = slots
    _slot1(services, pi)
    card = {"slot": 2, "name": "Pi5", "id": "0123456789abcdef", "state": "waiting",
            "until": "2026-11-13T13:00:00+03:00"}
    monkeypatch.setattr(services.agent.join, "new_cards", lambda: [dict(card)])
    agent = _client(services)
    got = await _as(ADMIN, lambda: agent.slots.overview())
    assert gws.rows_of(got)[1] == [card] == services.gwjoin_new_cards()
    text = await _same_screen(services)
    assert "Pi5" in text


# ── экран над агентом = прежняя сборка ───────────────────────────────────────

async def test_no_slot_is_the_former_screen(services, slots):
    await _same_screen(services)


async def test_one_slot_is_the_former_screen(services, slots):
    pi, _pi2 = slots
    _slot1(services, pi)
    await _same_screen(services)


async def test_two_slots_with_a_label_a_star_and_a_failing_standby_are_the_former_screen(services, slots,
                                                                                        monkeypatch):
    pi, pi2 = slots
    _slot1(services, pi)
    _slot2(services, pi2)
    services.agent.mark.set_label(2, "дача")
    services.gateway_set_preferred(2)
    monkeypatch.setattr(services, "_rt_unavailable", lambda slot: int(slot) == 1)       # резерв лежит
    monkeypatch.setattr(services, "_rt_bad_ticks", lambda slot: 30 if int(slot) == 1 else 0)
    text = await _same_screen(services)
    assert "дача" in text and "🔴" in text


async def test_the_switched_off_access_is_the_former_screen(services, slots):
    pi, _pi2 = slots
    _slot1(services, pi)
    settings.set_value("app.routing.enabled", False)
    await _same_screen(services)


# ── из чата — мимо прежних строк ─────────────────────────────────────────────

async def test_the_screen_and_the_returns_to_it_do_not_read_the_former_rows(services, slots, monkeypatch):
    pi, pi2 = slots
    _slot1(services, pi)
    _slot2(services, pi2)
    for old in ("gateway_states", "gwjoin_new_cards"):
        monkeypatch.setattr(services, old, _boom)
    chat = Chat(dispatcher_of("client", services), ADMIN)
    await chat.press(SetCB(sec="rt", act="open").pack())
    await chat.press(GwSlotCB(action="switch_yes", slot=2, val="l").pack())
    await chat.press(GwSlotCB(action="smb_yes", val="0").pack())
    bodies = [c.body or "" for c in chat.calls if c.body]
    assert len([b for b in bodies if b.startswith("🛰 <b>Шлюзы</b>")]) == 3, bodies


async def test_the_return_to_the_screen_shows_the_page_of_the_viewer(services, slots, monkeypatch):
    """Возврат на «🛰 Шлюзы» с карточки листает список слотов того чата, где нажали, — как экран с
    главной (второй аккаунт администратора видит свою страницу)."""
    pi, _pi2 = slots
    _slot1(services, pi)
    from awgbot.bot import paging
    seen: list[tuple[int, str]] = []
    real = paging.page_of
    monkeypatch.setattr(paging, "page_of", lambda chat, kind: seen.append((chat, kind)) or real(chat, kind))
    agent = _client(services)
    await _as(ADMIN, lambda: slotcards.list_screen(agent, 777))
    assert seen == [(777, "rt_gw")]


def test_the_bridge_of_the_slot_screens_is_gone():
    import importlib.util
    assert importlib.util.find_spec("awgbot.bot.handlers.settings.slotbridge") is None


# ── строка набора карточки ───────────────────────────────────────────────────

def _fleet_world(services, monkeypatch, *, caps=("cfg1", "upd1"), version="1.2.3", online=True):
    """Выпуски V0 (набор, версия сервера) и V1 в базе так, как их сохраняет проверка; шлюз слота 1 — с
    агентом `version` (не из этих выпусков — сборка не из выпуска)."""
    from awgbot.infra import awglock
    from awgbot.agent.updates.github import release as ghrel
    from awgbot.agent.updates.github import meta as ghmeta
    from awgbot.domain.releases import github as ghub
    monkeypatch.setattr(config, "INSTALLED_VERSION", V0[1:])   # до сохранения: список хранит выпуски не ниже своего
    releases = []
    for tag in (V0, V1):
        meta = {"schema": 1, "version": tag[1:], "awg_gen": 1,
                "roles": {"main": {"requires": "1.2.0"}, "gw": {"requires": "1.2.0"}}}
        releases.append(ghrel.Release(tag=tag, version=ghrel.parse_version(tag), body="- правка",
                                        asset_url=f"https://api/assets/{tag}", sha256="ab" * 32, title="",
                                        meta=ghmeta.check(meta, tag)))
    services.agent.updates_self.store(releases, {})
    monkeypatch.setattr(ghub, "list_releases", lambda **_: list(releases))
    monkeypatch.setattr(awglock, "generation", lambda: 1)
    services.gwlink_snapshot_in(1, {"agent_version": version}, 1, True)
    if online:
        services.gwlink_session_opened(1, version, 2, list(caps))
    else:
        services.db.set_state("gwlink_caps_1", ",".join(caps))
        services.db.set_state("gwlink_seen_1", "2026-09-12T10:00:00+00:00")


def _gw_state(**st) -> dict:
    return {"id": "b1b2c3d4", "run": "", "target": V0, "prev": "1.2.0", "hold": False,
            "at": "2026-11-13T10:00:00+00:00", **st}


async def _same_card(services) -> dict:
    """Карточка с прежней строкой набора против карточки над агентом со строкой из `updates.fleet_card`."""
    old = await gwbot.mark(services, services.gateway_screen_state(1, lazy_ping=False))
    agent = _client(services)
    card = await _as(ADMIN, lambda: agent.slots.card(1))
    line = await _as(ADMIN, lambda: fleetview.card_line(agent, 1))
    new = sc.card_state(card, bot=services.bot_username or "", fleet=line)
    assert texts.gateway_card_text(new, new["states"]) == texts.gateway_card_text(old, old["states"])
    assert _labels(kb.gateway_card(new, back_to_list=False)) == _labels(kb.gateway_card(old, back_to_list=False))
    return new


def _line(new: dict) -> str:
    f = new["fleet"]
    return ft.gw_state_line(f["row"], release=f["release"], run=f["run"])


@pytest.mark.parametrize("state, want", [
    ({}, ""),                                                                            # на выпуске набора
    ({"state": "failed", "error": why_rec(Reason(why="gateway", detail="диск  полон")),
      "next_at": "2026-11-13T12:30:00+00:00", "tries": 1}, "⚠️ не обновился до v1.2.3: диск полон — повтор в"),
    ({"state": "refused", "error": why_rec(Reason(why="gw_no_answer")), "final": True},
     "после выхода на связь: шлюз на связи, но не ответил за 30 минут"),
    ({"state": "rolled_back", "error": "обновлённый агент не вышел на связь за 5 минут", "final": True},
     "после выхода на связь: обновлённый агент не вышел на связь за 5 минут"),       # причина прежнего вида
    ({"state": "failed", "error": "", "next_at": "2026-11-13T12:30:00+00:00"}, ": failed — повтор в"),
    ({"state": "sent", "target": V1}, "🟡 обновляется до v1.3.0"),                       # вне хода
    ({"state": "lost", "target": V1}, "пропал посреди обновления"),
])
async def test_the_fleet_line_of_the_card_is_the_former_one(services, slots, monkeypatch, state, want):
    pi, _pi2 = slots
    _slot1(services, pi)
    _fleet_world(services, monkeypatch, version="1.2.3")
    if state:
        services.agent.fleet.slot_set(1, _gw_state(**state))
    new = await _same_card(services)
    assert (want in _line(new)) if want else _line(new) == "", _line(new)
    assert not want or want in texts.gateway_card_text(new, new["states"])


async def test_a_running_fleet_line_is_the_former_one(services, slots, monkeypatch):
    pi, _pi2 = slots
    _slot1(services, pi)
    _fleet_world(services, monkeypatch, version="1.2.3")
    services.fleet_run_set({"id": "a1b2c3d4", "tag": V1, "prev": V0, "why": "button", "at": "2026-11-13T10:00:00+00:00",
                            "digest": "", "failed_on": "", "reason": "", "revert_failed": [], "msg": [ADMIN, 1],
                            "undo": 0, "state": "running", "steps": [["main", V1]]})
    services.agent.fleet.slot_set(1, _gw_state(run="a1b2c3d4", target=V1, prev=V0, state="sent", hold=True))
    new = await _same_card(services)
    assert _line(new) == "🟡 обновляется до v1.3.0"


@pytest.mark.parametrize("caps, version, online, want", [
    (("cfg1",), "1.2.0", True, "командой сервера AWG не обновляется"),       # агент без команды обновления
    (("cfg1", "upd1"), "1.3.0", False, "не на связи с 12.09: обновится, когда выйдет на связь"),
    (("cfg1", "upd1"), "1.3.0", True, "Агент новее поставки сервера AWG — вернётся к v1.2.3"),
    (("cfg1", "upd1"), "1.2.0", True, "сборка не из выпуска"),
])
async def test_the_fleet_line_of_an_old_or_offline_agent_is_the_former_one(services, slots, monkeypatch, caps,
                                                                           version, online, want):
    pi, _pi2 = slots
    _slot1(services, pi)
    _fleet_world(services, monkeypatch, caps=caps, version=version, online=online)
    new = await _same_card(services)
    assert want in texts.gateway_card_text(new, new["states"])


async def test_the_card_does_not_read_the_former_fleet_line(services, slots, monkeypatch):
    pi, _pi2 = slots
    _slot1(services, pi)
    monkeypatch.setattr(services, "fleet_card", _boom)
    chat = Chat(dispatcher_of("client", services), ADMIN)
    await chat.press(GwSlotCB(action="card", slot=1).pack())
    assert [c for c in chat.calls if c.body and "NASPi" in c.body]


async def test_the_guest_has_no_fleet_line():
    class Guest:
        class updates:
            @staticmethod
            async def fleet_card(slot):
                raise ApiError("failed", {"why": "guest"})
    assert await fleetview.card_line(Guest(), 1) is None


async def test_another_refusal_of_the_fleet_line_goes_up():
    class Broken:
        class updates:
            @staticmethod
            async def fleet_card(slot):
                raise ApiError("failed", {"why": "other"})
    with pytest.raises(ApiError):
        await fleetview.card_line(Broken(), 1)


# ── слова причины ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("reason", [
    Reason(why="gw_no_answer"), Reason(why="gw_revert_no_answer"), Reason(why="gateway", detail="нет  места\nна диске"),
    Reason(why="gateway", detail="x" * 300), Reason(why="server_step_late"), Reason(why="server_step_not_applied"),
    Reason(why="server_silent", minutes=7), Reason(why="needs_gw"), Reason(why="server_not_back"),
    Reason(why="server_no_prev"), Reason(why="server_held_away", peer="Beta"),
    Reason(why="server_held_guest", peer="Beta"),
])
def test_the_words_of_a_reason_are_the_former_words_of_the_stored_one(reason):
    assert ft.reason(reason) == Words().stored(why_rec(reason))
