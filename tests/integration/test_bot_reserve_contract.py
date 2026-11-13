"""Экраны резерва на проводе класса `bot` (настоящий агент в процессе): чтения раздела «🛟 Резерв», экрана
роли администратора второго сервера и строки главной.

- раздел без пары и карточка пары над агентом дают те же тексты и кнопки, что прежняя сборка экрана, —
  дома, с готовым направлением и без, в отъезде, в приёме, на ходу переезда, при молчащем линке, с
  выпущенным приглашением; пары нет — карточки нет, есть раздел;
- карточка договора несёт блок голосов и строку DNS-записи (их сборщики считают без записи), а все
  чтения экранов идут одной читающей транзакцией — ни одно из них не пишет;
- экран роли и приглашение аварийного кода над агентом — те же тексты, что у прежней сборки;
- «🆘 Аварийный код» и кнопки приглашения читают то же, что прежние вызовы;
- строка главной словами бота по кодам агента — те же слова, что у прежней строки, во всех её вариантах;
- права: экраны раздела и строка главной — администратору; экран роли и приглашение кода — и
  администратору второго сервера; пользователю — `denied{role}`; отметка «открыл бот» — только
  администратору второго сервера, в журнале действий от его `telegram:`, повтор под тем же ключом второй
  раз не исполняется.

Цена ошибки: карточка над агентом говорит не то, что прежняя, — администратор не видит причины, по
которой переезд невозможен, или кнопки возврата; чтение экрана пишет — пачка экрана падает на записи в
читающей транзакции, раздел не открывается; пользователь читает состояние пары сервера; отметка «открыл
бот» на чужом аккаунте — запрос аварийного кода уходит аккаунту, которому бот писать не может.
"""
from __future__ import annotations

import pytest

from awgbot.agent import serve
from awgbot.agent.kernel.db import SnapshotWriteError
from awgbot.agent.reserve import _screens as rs_view
from awgbot.bot.agent import AgentClient, ApiError, scope
from awgbot.bot.handlers.settings.reserve.card import reserve_screen
from awgbot.bot.keyboards import reserve as rkb
from awgbot.bot.screens import reserve as rs
from awgbot.bot.texts.reserve import mainline, peeradmin as pt, section as st_t
from awgbot.common import config
from awgbot.render import timeutil
from tests.integration import _reserve_common as rc
from tests.integration import _reserve_move as rm
from tests.integration._reserve_common import PEER_ADMIN

pytestmark = pytest.mark.integration
rsv = rc.rsv
mv = rm.mv

ADMIN = config.ADMIN_ID
USER = 5150


def _client(services) -> AgentClient:
    return AgentClient.connect(serve.inproc(services.agent))


async def _as(uid: int, coro_fn, key: str | None = None):
    with scope(f"telegram:{uid}", key):
        return await coro_fn()


def _labels(markup) -> list[tuple[str, str]]:
    return [(b.text, b.callback_data or b.url or "") for row in markup.inline_keyboard for b in row]


def _journal(services) -> list[tuple[str, str, str]]:
    with services.agent.kernel.tx() as cur:
        rows = cur.execute("SELECT actor, op, outcome FROM action_log ORDER BY id")
        return [tuple(r) for r in rows if r[1].startswith("reserve.")]


@pytest.fixture()
def world(mv, monkeypatch):
    """Основа в паре, второй сервер на связи; администратор, которого знает агент; имени бота нет
    (ссылки — простым текстом у обеих сборок)."""
    mv.svc.ensure_admin_client()
    monkeypatch.setattr(mv.svc, "bot_username", "", raising=False)
    return mv


async def _same_card(services) -> None:
    agent = _client(services)
    card = await _as(ADMIN, agent.reserve.card)
    assert card is not None
    d = rs.card_dict(card)
    text, markup = rs.card_parts(card, d, "")
    old_text, old_markup = await reserve_screen(services)
    assert text == old_text
    assert _labels(markup) == _labels(old_markup)


def _serving(svc) -> None:
    svc.reserve_set_in("serving", taken_at=timeutil.now_iso())


def _down(svc) -> None:
    svc._lv.state = "down"
    svc.rsv_update("rsv_peer_state", down_since=timeutil.now_iso())


@pytest.mark.parametrize("state", [
    lambda svc: None,                                                    # дома, данных у резерва ещё нет
    lambda svc: rm.confirm_package(svc),                                 # дома, переехать можно
    lambda svc: rm.go_away(svc),                                         # пользователи у резерва
    lambda svc: rm.to_step(svc, "record"),                               # переезд идёт
    _serving,                                                            # пользователи второго сервера здесь
    _down,                                                               # линк пары молчит
], ids=["home", "ready", "away", "leaving", "serving", "down"])
async def test_the_card_over_the_wire_draws_the_former_text_and_buttons(world, state):
    state(world.svc)
    await _same_card(world.svc)


async def test_without_a_pair_the_card_is_none_and_the_section_draws_the_former_screen(services, rsv, monkeypatch):
    services.ensure_admin_client()
    agent = _client(services)
    assert await _as(ADMIN, agent.reserve.card) is None
    for step in (lambda: None, services.reserve_invite_issue):           # без приглашения и с выпущенным
        step()
        s = await _as(ADMIN, agent.reserve.unpaired)
        old_text, old_markup = await reserve_screen(services)
        assert st_t.section_text(rs.section_dict(s)) == old_text
        new_markup = rkb.section(s.ready, invite_live=s.invite_live, accepting=s.accepting)
        assert _labels(new_markup) == _labels(old_markup)


async def test_the_card_of_the_contract_carries_the_dns_line_and_the_votes(world):
    """Строка DNS-записи и блок голосов — в карточке договора, словами прежних сборщиков."""
    svc = world.svc
    card = await _as(ADMIN, _client(svc).reserve.card)
    assert card is not None and card.peer.name == "Beta"
    assert rs.dns_dict(card.dns) == svc.reserve_dns_screen_data()
    assert rs.quorum_dict(card.quorum) == rs.quorum_dict(rs_view.quorum_block(svc._quorum_card_safe()))


async def test_every_screen_read_goes_in_one_reading_transaction(world):
    """Пачка — одна читающая транзакция: запись в ней — отказ, а не тихий коммит; чтения экранов
    резерва проходят её все разом."""
    agent = _client(world.svc)
    got = await _as(ADMIN, lambda: agent.batch(
        agent.reserve.card.call(), agent.reserve.unpaired.call(), agent.reserve.emergency.call(),
        agent.reserve.pairing.call(), agent.reserve.self_admin.call(), agent.reserve.peer_admin.call(),
        agent.reserve.code_prompt.call(), agent.reserve.main_status.call()))
    assert got[0] is not None and got[0].peer.name == "Beta"


def test_the_reading_transaction_refuses_the_write_of_the_own_address(world):
    """Сторож предыдущего теста — не пустой: резолв своего адреса с записью (свой адрес запоминается
    при первом удачном резолве) в читающей транзакции — отказ записи; строка DNS-записи экрана резолвит
    без записи и проходит."""
    svc = world.svc
    svc.__dict__.pop("_rsv_own_ip", None)
    svc.rsv_update("rsv_dns", own_last="", own_last_host="")
    world.dns.system[rc.HOST_A] = [rm.OWN_IP]
    with svc.agent.kernel.snapshot():
        assert svc.reserve_dns_screen_data()["own_ip"] == rm.OWN_IP
    with pytest.raises(SnapshotWriteError):
        with svc.agent.kernel.snapshot():
            svc.reserve_own_ip()


async def test_the_emergency_screen_and_the_invite_buttons_read_what_the_former_calls_read(world):
    svc = world.svc
    agent = _client(svc)
    e = await _as(ADMIN, agent.reserve.emergency)
    keys, peer = svc.reserve_keys(), svc.reserve_peer() or {}
    assert (e.paired, e.has_code, e.shown_at) == (True, bool(keys.get("m")), str(keys.get("code_shown_at") or ""))
    assert (e.peer_name, e.peer_bot) == (svc.reserve_peer_name(), str(peer.get("bot_username") or "").lstrip("@"))
    p = await _as(ADMIN, agent.reserve.pairing)
    assert (p.id, p.wait) == (str(svc.reserve_invite().get("id") or ""), svc.reserve_pair_wait())


async def test_the_role_screen_and_the_code_prompt_draw_the_former_texts(world, monkeypatch):
    svc = world.svc
    monkeypatch.setattr(svc, "server_ok", lambda *a, **k: True)
    agent = _client(svc)
    for window in ({"open": False, "since": ""}, {"open": True, "since": timeutil.now_iso()}):
        monkeypatch.setattr(svc, "reserve_code_window", lambda w=window: dict(w))
        view = await _as(PEER_ADMIN, agent.reserve.peer_admin)
        assert pt.screen(rs.peer_admin_dict(view)) == pt.screen(svc.reserve_peer_admin_summary())
        text, markup = await _as(PEER_ADMIN, lambda: rs.peer_admin_parts(agent, in_card=False))
        old = svc.reserve_peer_admin_summary()
        assert _labels(markup) == _labels(rkb.peer_admin(code_needed=bool(old["code_needed"]),
                                                         has_client=bool(old["has_client"])))
        c = await _as(PEER_ADMIN, agent.reserve.code_prompt)
        assert c.open is window["open"]
        assert pt.code_prompt(rs.code_prompt_dict(c)) == pt.code_prompt(svc.reserve_code_prompt_data())


# ── строка главной ───────────────────────────────────────────────────────────

def _fixed(svc, monkeypatch, **reads) -> None:
    for name, value in reads.items():
        monkeypatch.setattr(svc, name, lambda *a, v=value, **k: v)


SOON = "2099-01-01T12:00:00+03:00"
PAST = "2026-11-01T09:30:00+03:00"


@pytest.mark.parametrize("out, inn, reads", [
    ({"state": "leaving"}, {}, {}),
    ({"state": "away", "taken_at": PAST}, {}, {}),
    ({"state": "away"}, {}, {}),                                          # момента нет — «?»
    ({"state": "returning"}, {}, {}),
    ({"state": "home", "relay_until": SOON}, {}, {}),
    ({}, {"state": "taking", "since": PAST}, {}),
    ({}, {"state": "serving", "taken_at": PAST}, {}),
    ({}, {"state": "releasing"}, {}),
    ({}, {"state": "relay", "relay_until": SOON}, {}),
    ({}, {}, {"reserve_peer_seen": "down", "reserve_down_since": PAST}),
    ({}, {}, {"reserve_peer_seen": "ok", "reserve_online": False}),
    ({}, {}, {"reserve_peer_seen": "ok", "reserve_online": False, "reserve_peer_state": {"session_at": PAST}}),
    ({}, {}, {"reserve_peer_seen": "ok", "reserve_online": True,
              "reserve_directions": {"out": (False, "у «Beta» выключено «Готов быть резервом»"), "in": (True, "")}}),
    ({}, {}, {"reserve_peer_seen": "ok", "reserve_online": True,
              "reserve_directions": {"out": (False, "«Beta» не читает формат данных переезда — нужен выпуск новее"),
                                     "in": (True, "")}}),
    ({}, {}, {"reserve_peer_seen": "ok", "reserve_online": True,
              "reserve_directions": {"out": (True, ""), "in": (True, "")}}),          # данных ещё нет
    ({}, {"state": "idle"}, {"reserve_peer_seen": "ok", "reserve_online": True,
                             "reserve_directions": {"out": (True, ""), "in": (True, "")}, "pkg": PAST}),
], ids=["leaving", "away", "away-no-moment", "returning", "relay-home", "taking", "serving", "releasing",
        "relay-guest", "down", "never", "offline", "not-ready", "not-ready-name", "no-data", "ready"])
async def test_the_main_line_in_bot_words_is_the_former_line(world, monkeypatch, out, inn, reads):
    svc = world.svc
    reads = dict(reads)
    pkg = reads.pop("pkg", "")
    svc.rsv_put("rsv_out", out or None)
    svc.rsv_put("rsv_in", inn or None)
    svc.rsv_put("rsv_pkg_sent", {"gen": 7, "fp": "DUMMY-fp", "at": pkg} if pkg else None)
    _fixed(svc, monkeypatch, **reads)
    st = await _as(ADMIN, _client(svc).reserve.main_status)
    assert mainline.main_status(st) == svc.reserve_main_status()
    assert mainline.main_line(st) == svc.reserve_main_line()


async def test_without_a_pair_the_main_line_is_empty(services, rsv):
    services.ensure_admin_client()
    st = await _as(ADMIN, _client(services).reserve.main_status)
    assert st is None and mainline.main_status(st) == {} == services.reserve_main_status()
    assert mainline.main_line(st) == "" == services.reserve_main_line()


# ── права ────────────────────────────────────────────────────────────────────

ADMIN_READS = ("card", "unpaired", "emergency", "pairing", "self_admin", "main_status")
STAFF_READS = ("peer_admin", "code_prompt")


@pytest.mark.parametrize("op", ADMIN_READS + STAFF_READS)
async def test_a_user_is_refused_every_screen_read(world, make_active_client, op):
    make_active_client(name="Пользователь", tg_id=USER)
    with pytest.raises(ApiError) as e:
        await _as(USER, getattr(_client(world.svc).reserve, op))
    assert (e.value.name, e.value.data.get("why")) == ("denied", "role"), e.value


@pytest.mark.parametrize("op", ADMIN_READS)
async def test_the_peer_admin_reads_only_his_role_screen(world, op):
    agent = _client(world.svc)
    with pytest.raises(ApiError) as e:
        await _as(PEER_ADMIN, getattr(agent.reserve, op))
    assert (e.value.name, e.value.data.get("why")) == ("denied", "role"), e.value
    for allowed in STAFF_READS:
        await _as(PEER_ADMIN, getattr(agent.reserve, allowed))


async def test_the_opened_mark_is_his_account_in_the_journal_once_per_key(world):
    svc = world.svc
    agent = _client(svc)
    with pytest.raises(ApiError) as e:
        await _as(ADMIN, agent.reserve.peer_admin_opened, key="press-1")
    assert (e.value.name, e.value.data.get("why")) == ("denied", "role"), e.value
    assert not svc.rsv_get("rsv_peer_admin").get("opened")
    await _as(PEER_ADMIN, agent.reserve.peer_admin_opened, key="press-2")
    assert svc.rsv_get("rsv_peer_admin")["opened_by"] == [PEER_ADMIN]
    svc.rsv_update("rsv_peer_admin", opened=False, opened_by=[])
    await _as(PEER_ADMIN, agent.reserve.peer_admin_opened, key="press-2")          # повтор того же нажатия
    assert not svc.rsv_get("rsv_peer_admin").get("opened"), "повтор под тем же ключом исполнен второй раз"
    rows = [r for r in _journal(svc) if r[1] == "reserve.peer_admin_opened"]
    assert (f"telegram:{PEER_ADMIN}", "reserve.peer_admin_opened", "ok") in rows
    assert sum(1 for r in rows if r[0] == f"telegram:{PEER_ADMIN}") == 1, rows
