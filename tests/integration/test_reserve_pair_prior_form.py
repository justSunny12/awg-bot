"""Слово `st` второй стороне пары без новой формы канала (`id1`) и причина «обнови
её» в матрице этого сервера; пол пары — одно значение на все места, где его читают.

Сервисы резерва поверх временной БД (сопряжение пригласившим — tests/integration/
_reserve_common), живой слушатель канала пары на петле для начала сессии.

Цена ошибки: полное `st` такой стороне — её матрица сочтёт переезд готовым, а
реплику новой схемы базы она не прочтёт; урезанное `st` стороне, которую уже
обновили, — пара навсегда без журнала, кворума и переезда; урезанное `st` на каждый
такт — слово раз в пять секунд без смены; карточка без причины — администратор не
знает, что второй сервер надо обновить; пол пары разными числами в разных местах —
приглашение принято при разборе и отвергнуто при сопряжении.
"""
from __future__ import annotations

import asyncio
import types

import pytest

from awgbot import __version__ as version_mod
from awgbot.bot.texts.reserve import notices as rnt, pairing as rpt
from awgbot.bot.texts.reserve.section import card as card_t
from awgbot.common import config, pairid1
from awgbot.common.compat import COMPAT_FLOOR
from awgbot.common.pairproto import OPTIONAL, PAIR_KINDS
from awgbot.domain.services.reserve import compat, floor, package, pairing, session
from awgbot.domain.services.types import ServiceError
from awgbot.proto import events as ev
from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration._reserve_common import Acceptor, Inviter
from tests.integration import test_reserve_pair_below_floor as below

pytestmark = pytest.mark.integration
rsv = rc.rsv
server = below.server                                    # слушатель канала пары на петле
_open = below._open

VERSION = str(version_mod.__version__)
PRIOR = list(pairid1.CAPS_PRIOR) + list(pairid1.JOURNAL_CAPS_PRIOR)    # сервер 4.2.0: возможности без id1
NEW = list(compat.CAPS) + list(compat.JOURNAL_CAPS)


def _st(**over) -> dict:
    """`st` второй стороны: по умолчанию — сервер 4.2.0 (без id1 и без поля линии)."""
    body = {"ready": True, "name": "Beta", "version": "4.2.0", "caps": list(PRIOR), "gen": 0, "ports": [45871],
            "self": rc.HOST_B, "out": "home", "in": "idle", "pkg": {"gen": 0, "fp": ""},
            "admin_id": rc.PEER_ADMIN, "admin_opened": False, "gw": True}
    body.update(over)
    return body


def _new_st(**over) -> dict:
    """`st` второй стороны новой формы того же выпуска, что этот сервер."""
    return _st(version=VERSION, caps=list(NEW), floor=COMPAT_FLOOR, **over)


@pytest.fixture()
def paired(services, rsv, monkeypatch):
    """Пара после сопряжения, этот сервер — выпуск дерева; вторая сторона ещё не говорила."""
    monkeypatch.setattr(config, "INSTALLED_VERSION", VERSION)
    monkeypatch.setattr(compat, "caps", lambda: list(NEW) + [pairid1.TG_PATH])   # журнал и выход в Telegram есть
    rc.pair_as_inviter(services, rsv)
    return services


@pytest.fixture()
def prior_peer(paired):
    """Вторая сторона назвалась сервером 4.2.0."""
    paired.reserve_st_in(_st())
    return paired


# ── урезанное тело ───────────────────────────────────────────────────────────

def test_the_trimmed_st_has_the_prior_caps_no_readiness_and_no_new_schema_fields(prior_peer):
    full_caps = compat.caps()
    body = prior_peer.reserve_st_body()
    assert body["caps"] == pairid1.prior_caps(full_caps) + [pairid1.CAP], body["caps"]
    assert "quo1" not in body["caps"] and set(body["caps"]) <= pairid1.BELOW_FLOOR | {pairid1.CAP}
    assert pairid1.TG_PATH in body["caps"], "выход в Telegram через зону — по оболочке, он с ней остаётся"
    assert body["ready"] is False
    assert not set(body) & pairid1.BELOW_FLOOR_ST_DROPPED, sorted(set(body) & pairid1.BELOW_FLOOR_ST_DROPPED)
    assert type(body["admin_id"]) is int and body["admin_id"] == int(config.ADMIN_ID)
    required = set(PAIR_KINDS["st"][1]) - set(OPTIONAL["st"]) - {"admin", "floor"}
    assert required <= set(body), sorted(required - set(body))


@pytest.mark.parametrize("field,kept", [
    ("caps", "prior"), ("ready", "off"), ("admin_id", "same"), ("pkg", "same"), ("name", "same"),
    ("version", "same"), ("gen", "same"), ("ports", "same"), ("self", "same"), ("gw", "same"),
    ("floor", "same"), ("admin_opened", "same"), ("zone", "same"), ("mem_free", "same"), ("online", "same"),
    ("out", "idle"), ("in", "idle"), ("healthy", "idle"), ("can_return", "idle"), ("in_kind", "idle"),
    ("in_by", "idle"), ("in_tg", "dropped"), ("in_keep", "dropped"),
    ("jrn", "dropped"), ("quo", "dropped"), ("rfp", "dropped"), ("exposed", "dropped"), ("tg_pult", "dropped"),
    ("admin", "dropped"),
])
def test_each_field_of_the_full_st_goes_to_the_side_without_id1_by_its_rule(field, kept):
    """Таблица «полное → урезанное» на теле со всеми полями словаря: без эпизода."""
    full = {n: f"DUMMY-{n}" for n in PAIR_KINDS["st"][1]}
    full.update(caps=list(NEW) + [pairid1.TG_PATH], ready=True, out="home", **{"in": "idle"})
    got = floor.st_below_floor(full)
    if kept == "prior":
        assert got[field] == pairid1.prior_caps(full["caps"]) + [pairid1.CAP]
    elif kept == "off":
        assert got[field] is False
    elif kept == "same":
        assert got[field] == full[field]
    elif kept == "idle":
        assert got[field] == {"out": "home", "in": "idle", "healthy": False, "can_return": False, "in_kind": "",
                              "in_by": ""}[field]
    else:
        assert field not in got


def test_an_episode_under_way_is_shown_as_it_is(prior_peer):
    """Её пользователи у меня (начато до обновления): ход эпизода — как есть."""
    prior_peer.rsv_update("rsv_in", state="serving", kind="code", by="quorum")
    body = prior_peer.reserve_st_body()
    assert (body["in"], body["in_kind"], body["in_by"]) == ("serving", "code", "quorum"), body
    assert body["ready"] is False and "quo1" not in body["caps"]
    full = {"out": "returning", "in": "idle", "healthy": True, "can_return": True, "in_tg": "wait", "caps": []}
    assert floor.st_below_floor(full) == {**full, "ready": False}


def test_without_an_episode_stale_episode_marks_do_not_go(prior_peer):
    prior_peer.rsv_update("rsv_in", state="idle", kind="code", by="quorum")
    body = prior_peer.reserve_st_body()
    assert (body["in"], body["in_kind"], body["in_by"], body["can_return"]) == ("idle", "", "", False), body


def test_a_side_with_id1_and_a_side_that_named_no_caps_get_the_full_st(paired):
    paired.rsv_update("rsv_peer_state", caps=[])
    assert paired.reserve_st_body()["caps"] == compat.caps(), "до возможностей второй стороны — прежняя форма"
    paired.reserve_st_in(_new_st())
    body = paired.reserve_st_body()
    assert body["caps"] == compat.caps() and body["ready"] is True, body


# ── причина матрицы, карточка, уведомление ───────────────────────────────────

def test_both_directions_are_off_with_one_version_reason(prior_peer):
    dirs = prior_peer.reserve_directions()
    assert dirs["out"][0] is False and dirs["in"][0] is False, dirs
    assert dirs["out"][1] == dirs["in"][1], dirs
    why = dirs["out"][1]
    assert session._compat_reason(why), "причину не узнает уведомление о несовместимости"
    assert f"v{compat.PAIR_FLOOR_RELEASE}" in why and "v4.2.0" in why, why


def test_the_reason_comes_before_readiness_and_package_format(paired):
    """У стороны 4.2.0 выключена готовность и нет общего формата пакета — причина та же:
    чинить нужно выпуск."""
    paired.reserve_st_in(_st())
    want = paired.reserve_directions()["out"][1]
    paired.reserve_st_in(_st(ready=False, caps=["pair1", "keys1"]))
    assert paired.reserve_directions()["out"][1] == want


def test_the_rule_is_by_capability_not_by_release_number(paired):
    """Сборка без id1, выпуск которой по номеру не ниже пола, — та же сторона без id1."""
    paired.reserve_st_in(_st(version=VERSION, floor=COMPAT_FLOOR))
    dirs = paired.reserve_directions()
    assert not dirs["out"][0] and session._compat_reason(dirs["out"][1]) and f"v{VERSION}" in dirs["out"][1], dirs
    assert paired.reserve_st_body()["ready"] is False


def test_the_card_shows_the_reason_in_both_direction_lines(prior_peer):
    why = prior_peer.reserve_directions()["out"][1]
    text = card_t.card_text(prior_peer.reserve_card_data())
    assert text.count(why) == 2, text


def test_the_incompatibility_is_told_once_and_compatibility_back_once(paired):
    def said(st: dict, kind: str) -> list:
        """События шага `kind` — очередью (прежним путём их нет); забираются этим взглядом."""
        assert not eventkit.of(paired.reserve_st_in(st), kind), "прежним путём"
        return [e for e in eventkit.take(paired) if e.kind == kind]

    eventkit.take(paired)
    assert len(said(_st(), ev.evt_reservePair_direction_off)) == 1
    for over in ({}, {"version": "4.2.0.1"}, {"ready": False}):
        assert not said(_st(**over), ev.evt_reservePair_direction_off), over
    assert len(said(_new_st(), ev.evt_reservePair_direction_on)) == 1
    assert not said(_new_st(), ev.evt_reservePair_direction_on)


# ── переход формы без перезапуска ────────────────────────────────────────────

class _Reached(Exception):
    """Такт дошёл до сборки, которой у стороны без id1 нет."""


class _Clock:
    def __init__(self):
        self.t = 1000.0

    def monotonic(self) -> float:
        return self.t


def test_the_first_word_with_id1_switches_everything_to_the_new_form(prior_peer, monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(package, "time", types.SimpleNamespace(monotonic=clock.monotonic))
    builds: list[bool] = []
    monkeypatch.setattr(prior_peer, "reserve_pkg_build", lambda force=False: builds.append(force))

    def _refresh():
        raise _Reached()
    monkeypatch.setattr(prior_peer, "reserve_quorum_refresh", _refresh)
    prior_peer.reserve_keys_init()
    prior_peer.rsv_update("rsv_peer_state", session=True)
    trimmed = prior_peer.reserve_st_if_changed()
    assert trimmed is not None and trimmed["ready"] is False
    prior_peer.reserve_pkg_mark()                          # правка, пока вторая сторона на прежнем выпуске
    clock.t += 11
    assert prior_peer.reserve_pkg_tick() is None and builds == []
    assert prior_peer.reserve_jrn_on() is False and prior_peer.quorum_tick() == []
    prior_peer.reserve_st_in(_new_st())                    # её обновили: первое слово с id1
    full = prior_peer.reserve_st_if_changed()
    assert full is not None and full["ready"] is True and pairid1.CAP in full["caps"], full
    assert prior_peer.reserve_jrn_on() is True and "jrn" in full
    with pytest.raises(_Reached):
        prior_peer.quorum_tick()
    clock.t += 11                                          # отметка ждала; пачка правок — как всегда
    prior_peer.reserve_pkg_tick()
    assert builds, "пакет не собрался после первого слова с id1"


def test_the_first_word_without_id1_trims_again(paired):
    """Вторую сторону вернули на прежний выпуск: урезанное `st` с её первого слова без id1."""
    paired.reserve_st_in(_new_st())
    assert paired.reserve_st_if_changed()["ready"] is True
    paired.reserve_st_in(_st())
    back = paired.reserve_st_if_changed()
    assert back is not None and back["ready"] is False and "quo1" not in back["caps"], back


def test_a_hundred_ticks_send_one_trimmed_st(prior_peer, monkeypatch):
    mem = iter(range(1000, 2000))
    monkeypatch.setattr(prior_peer, "reserve_mem_free_mb", lambda: next(mem))   # память меняется каждый такт
    sent = [b for b in (prior_peer.reserve_st_if_changed() for _ in range(100)) if b is not None]
    assert len(sent) == 1 and sent[0]["ready"] is False, len(sent)


async def test_the_first_st_of_a_session_follows_the_form_of_its_hello(services, server, monkeypatch):
    """Слушатель: сессия от стороны без id1 начинается урезанным `st`, следующая от неё же
    после обновления — полным, без перезапуска процесса."""
    monkeypatch.setattr(config, "INSTALLED_VERSION", VERSION)
    gw, first = await _open(services, server, PRIOR)
    assert first["t"] == "st" and first["ready"] is False and "quo1" not in first["caps"], first
    await gw.close()
    gw, first = await _open(services, server, NEW)
    assert first["t"] == "st" and pairid1.CAP in first["caps"] and "ready" in first, first
    assert first["caps"] == compat.caps()
    await gw.close()


async def test_a_pair_with_the_prior_release_stays_and_its_session_lives(services, server, monkeypatch):
    monkeypatch.setattr(config, "INSTALLED_VERSION", VERSION)
    gw, _first = await _open(services, server, PRIOR)
    await gw.send("st", _st())
    await gw.send("ping", {"n": "0f1e2d3c4b5a6978"})
    pong = await gw.recv()
    assert (pong["t"], pong["n"]) == ("pong", "0f1e2d3c4b5a6978"), "st прежнего выпуска порвал сессию"
    assert server.online and services.reserve_paired()
    assert services.reserve_peer_state()["version"] == "4.2.0"
    assert services.reserve_card_data()["peer"]["name"] == "Beta"
    await asyncio.sleep(0)
    await gw.close()


# ── пол пары ─────────────────────────────────────────────────────────────────

def test_the_pair_floor_is_one_value(paired):
    assert compat.PAIR_FLOOR == pairid1.PAIR_FLOOR
    assert compat.below_pair_floor("4.2.0") and not compat.below_pair_floor(pairid1.PAIR_FLOOR)


def test_an_invitation_below_the_floor_is_refused_with_the_floor_number(services, rsv):
    with pytest.raises(ServiceError) as e:
        services.reserve_accept_parse(Inviter(version="4.2.0").token)
    assert str(e.value) == pairing._peer_too_old("4.2.0") and f"v{compat.PAIR_FLOOR_RELEASE}" in str(e.value)


def test_an_acceptor_below_the_floor_or_without_id1_is_refused_as_old(services, rsv):
    res = services.reserve_invite_issue()
    acc = Acceptor(res["state"]["id"])
    assert services.reserve_pair_hello(acc.hello(version="4.2.0"))["why"] == "old"
    out = services.reserve_pair_hello(acc.hello(version=VERSION, caps=[c for c in compat.CAPS if c != pairid1.CAP]))
    assert out["why"] == "old", "сборка без id1 с выпуском не ниже пола принята в пару"
    assert f"v{compat.PAIR_FLOOR_RELEASE}" in rpt.invite_tail(services.reserve_invite())
    assert services.reserve_pair_hello(acc.hello())["ok"]


def test_the_refusal_words_name_the_floor():
    assert f"v{compat.PAIR_FLOOR_RELEASE}" in rnt.refused_by_inviter("old")
    assert f"v{compat.PAIR_FLOOR_RELEASE}" in pairing._peer_too_old("4.2.0")
