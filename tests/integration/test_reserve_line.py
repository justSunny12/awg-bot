"""Линия совместимости в паре серверов: сервер называет свою линию второму
(`floor` в `st`, в `hello` сопряжения и в `pair_eph`), сторона второго сервера
хранит ЕГО линию, матрица направлений сверяет настоящие значения.

Цена ошибки: своя линия, подставленная в сторону второго сервера, — проверка
«линия одна» всегда сходится, и после обновления одного сервера через линию
карточка показывает готовое направление, а переезд увозит пользователей на
сервер, чьи данные их серверу уже не вернуть; поле, без которого сторона
прежнего выпуска рвёт сессию или сопряжение, — пара с ней не живёт вовсе;
молчание о разошедшихся линиях — администратор узнаёт, что резерва нет, в
день аварии.
"""
from __future__ import annotations

import pytest

from awgbot.common import compat as line
from awgbot.common import config
from awgbot.domain.services.reserve import compat
from awgbot.domain.services.reserve import invite as invitemod
from awgbot.util import pairproto
from awgbot.util.gwlink import ProtocolError

from awgbot.proto import events as ev
from tests import eventkit
from tests.integration import _reserve_common as rc
from tests.integration._reserve_common import PEER_ADMIN, Acceptor, Inviter

pytestmark = pytest.mark.integration
rsv = rc.rsv

LINES = "у серверов разные линии совместимости"


def _st(**over) -> dict:
    """`st` второго сервера в том виде, как его шлёт 4.2.0: поля `floor` нет."""
    body = {"ready": True, "name": "Beta", "version": "4.0.0", "caps": list(compat.CAPS), "gen": 0, "ports": [45871],
            "self": rc.HOST_B, "out": "home", "in": "idle", "pkg": {"gen": 0, "fp": ""},
            "admin_id": PEER_ADMIN, "admin_opened": False, "gw": True}
    body.update(over)
    return body


@pytest.fixture()
def paired(services, rsv, monkeypatch):
    # сценарии — про сторону, которая линию не называет: она стоит на линии до появления поля;
    # этот сервер в них — на той же линии, пока тест сам не поставит ему другую
    monkeypatch.setattr(compat, "COMPAT_FLOOR", compat.LEGACY_FLOOR)
    rc.pair_as_inviter(services, rsv, floor=compat.LEGACY_FLOOR)
    monkeypatch.setattr(services, "reserve_pkg_in_present", lambda: True)   # пакет второй стороны на месте
    return services


def _whys(services) -> tuple[str, str]:
    dirs = services.reserve_directions()
    return dirs["out"][1], dirs["in"][1]


# ── передача ────────────────────────────────────────────────────────────────

def test_the_server_names_its_own_line_in_st_and_in_both_pairing_words(services, rsv):
    assert services.reserve_st_body()["floor"] == line.COMPAT_FLOOR
    _res, _acc, out = rc.invite_and_hello(services, rsv)
    assert out["body"]["floor"] == line.COMPAT_FLOOR, "pair_eph без линии пригласившего"
    invitemod._live_set(None)
    services.rsv_put("rsv_invite", None)
    services.reserve_accept_go(Inviter().token, True)
    assert services.reserve_accept_hello_body()["floor"] == line.COMPAT_FLOOR, "hello сопряжения без линии"


@pytest.mark.parametrize("kind, sender", [("st", pairproto.INVITER), ("hello", pairproto.ACCEPTOR),
                                          ("pair_eph", pairproto.INVITER)])
def test_the_dictionary_carries_the_line_and_does_not_demand_it(services, rsv, kind, sender):
    """Поле доходит до разбора (словарь отдаёт только свои поля) и не обязательно:
    сторона 4.2.0 его не шлёт."""
    if kind == "st":
        rc.pair_as_inviter(services, rsv)
        body = services.reserve_st_body()
    elif kind == "hello":
        services.reserve_accept_go(Inviter().token, True)
        body = services.reserve_accept_hello_body()
    else:
        body = rc.invite_and_hello(services, rsv)[2]["body"]
    assert pairproto.check(pairproto.PAIR_PROTO, kind, body, sender)["floor"] == line.COMPAT_FLOOR
    without = {k: v for k, v in body.items() if k != "floor"}
    assert "floor" not in pairproto.check(pairproto.PAIR_PROTO, kind, without, sender)
    with pytest.raises(ProtocolError):
        pairproto.check(pairproto.PAIR_PROTO, kind, {**body, "floor": 5}, sender)


def test_the_plain_session_hello_of_4_2_0_still_passes(services, rsv):
    """Обычная сессия: `hello` несёт нонс и `seen` — как у 4.2.0, без линии."""
    pairproto.check(pairproto.PAIR_PROTO, "hello", {"nonce": "AAECAwQFBgcICQoLDA0ODw", "seen": ""},
                    pairproto.ACCEPTOR)


# ── приём: st ───────────────────────────────────────────────────────────────

def test_st_stores_the_line_the_other_server_named(paired):
    paired.reserve_st_in(_st(floor="5.0.0"))
    assert paired.reserve_peer_state()["floor"] == "5.0.0"


def test_st_of_4_2_0_without_the_field_means_the_4_0_0_line(paired, monkeypatch):
    """Сторона 4.2.0 линию не называет — она на 4.0.0, какой бы ни была наша."""
    monkeypatch.setattr(compat, "COMPAT_FLOOR", "5.0.0")
    paired.reserve_st_in(_st(version="4.2.0"))
    assert paired.reserve_peer_state()["floor"] == "4.0.0" == compat.LEGACY_FLOOR, \
        "в сторону второго сервера подставлена своя линия"


@pytest.mark.parametrize("raw", ["мусор", "", "5.x"], ids=["word", "empty", "letter"])
def test_a_line_that_is_not_a_version_is_taken_as_absent(paired, raw, caplog, monkeypatch):
    monkeypatch.setattr(compat, "_BAD_FLOOR", {})
    with caplog.at_level("WARNING"):
        paired.reserve_st_in(_st(floor=raw))
    assert paired.reserve_peer_state()["floor"] == compat.LEGACY_FLOOR
    said = [r for r in caplog.records if "линия совместимости второго сервера не читается" in r.getMessage()]
    assert len(said) == (1 if raw else 0), "пустое поле — как отсутствующее, без строки; мусор — со строкой"


def test_a_line_named_once_is_not_kept_after_an_st_without_it(paired):
    """Второй сервер откатился на выпуск без поля: его линия — снова 4.0.0, а не
    та, что он называл раньше."""
    paired.reserve_st_in(_st(floor="5.0.0"))
    paired.reserve_st_in(_st())
    assert paired.reserve_peer_state()["floor"] == compat.LEGACY_FLOOR


# ── матрица по настоящим линиям ─────────────────────────────────────────────

def test_the_other_server_on_a_new_line_closes_both_directions_and_says_so_once(paired):
    paired.reserve_st_in(_st())
    assert _whys(paired) == ("", ""), f"подготовка: одна линия — оба направления готовы: {_whys(paired)}"
    eventkit.take(paired)
    notes = paired.reserve_st_in(_st(floor="5.0.0"))
    assert _whys(paired) == (LINES, LINES)
    assert not eventkit.of(notes, ev.evt_reservePair_direction_off), "прежним путём"
    off = [(e.kind, e.fields) for e in eventkit.take(paired) if e.kind == ev.evt_reservePair_direction_off]
    assert off == [(ev.evt_reservePair_direction_off, {"peer": "Beta", "reason": LINES, "direction": "out"})], \
        f"линии разошлись молча или двумя словами: {off}"
    assert not paired.reserve_st_in(_st(floor="5.0.0")) and not eventkit.queued(paired), \
        "то же расхождение — второе уведомление"
    back = paired.reserve_st_in(_st())
    assert not eventkit.of(back, ev.evt_reservePair_direction_on), "прежним путём"
    assert [(e.kind, e.fields) for e in eventkit.queued(paired) if e.kind.startswith("evt_reservePair_direction")] == \
        [(ev.evt_reservePair_direction_on, {"peer": "Beta", "direction": "out"})], eventkit.said(paired)
    assert _whys(paired) == ("", "")


def test_this_server_on_a_new_line_next_to_4_2_0_closes_both_directions(paired, monkeypatch):
    """Расчёт с другой стороны: на новой линии — этот сервер, второй (4.2.0) поля
    не шлёт. Прежде в его сторону ложилась наша линия, и направления были готовы."""
    monkeypatch.setattr(compat, "COMPAT_FLOOR", "5.0.0")
    paired.reserve_st_in(_st())
    assert _whys(paired) == (LINES, LINES)


def test_a_side_stored_by_the_previous_code_is_corrected_by_the_first_st(paired):
    """В базе — сторона второго сервера с нашей линией (так её писал прежний
    код), а сам он уже на новой. До его `st` расчёт идёт по записи и не падает;
    первый же `st` ставит настоящую линию."""
    paired.reserve_st_in(_st())
    stale = dict(paired.reserve_peer_state())
    assert stale["floor"] == compat.COMPAT_FLOOR
    paired.rsv_put("rsv_peer_state", stale)
    assert _whys(paired) == ("", ""), "до первого st запись прежнего вида сломала расчёт"
    paired.reserve_st_in(_st(floor="5.0.0"))
    assert paired.reserve_peer_state()["floor"] == "5.0.0" and _whys(paired) == (LINES, LINES)


def test_a_stored_side_without_the_line_at_all_does_not_break_the_card(paired):
    paired.reserve_st_in(_st())
    bare = {k: v for k, v in paired.reserve_peer_state().items() if k != "floor"}
    paired.rsv_put("rsv_peer_state", bare)
    assert _whys(paired) == ("", ""), "запись без линии — как сторона, не приславшая поле"


# ── приём: сопряжение ───────────────────────────────────────────────────────

def _as_sent(body: dict, sent: dict) -> dict:
    """Слово сопряжения ровно с той линией, что названа в `sent`: общий помощник
    называет линию этого кода, а сторона 4.2.0 поля не шлёт вовсе."""
    if "floor" not in sent:
        body.pop("floor", None)
    return body


@pytest.mark.parametrize("sent, want", [({"floor": "5.0.0"}, "5.0.0"), ({}, "4.0.0"), ({"floor": "мусор"}, "4.0.0")],
                         ids=["named", "absent-as-4.2.0", "garbage"])
def test_the_inviter_takes_the_line_of_the_acceptor_from_its_hello(services, rsv, monkeypatch, sent, want):
    monkeypatch.setattr(compat, "COMPAT_FLOOR", "5.1.0")       # своя линия ни в один исход попасть не должна
    res = services.reserve_invite_issue()
    assert services.reserve_pair_hello(_as_sent(Acceptor(res["state"]["id"]).hello(**sent), sent))["ok"]
    assert invitemod._live()["peer"]["floor"] == want


@pytest.mark.parametrize("sent, want", [({"floor": "5.0.0"}, "5.0.0"), ({}, "4.0.0"), ({"floor": "мусор"}, "4.0.0")],
                         ids=["named", "absent-as-4.2.0", "garbage"])
def test_the_acceptor_takes_the_line_of_the_inviter_from_pair_eph(services, rsv, monkeypatch, sent, want):
    monkeypatch.setattr(compat, "COMPAT_FLOOR", "5.1.0")
    inv = Inviter()
    services.reserve_accept_go(inv.token, True)
    res = services.reserve_accept_eph_in(_as_sent(inv.eph_reply(services.reserve_accept_hello_body(), **sent), sent))
    assert res["peer"]["floor"] == want


def test_the_pair_is_written_with_the_line_named_at_pairing(services, rsv, monkeypatch):
    """До первого `st` матрица считает по стороне, записанной сопряжением, — в ней
    линия второго сервера, а не наша."""
    monkeypatch.setattr(config, "INSTALLED_VERSION", rc.PEER_VERSION)   # выпуски равны — причину называет линия
    rc.pair_as_inviter(services, rsv, floor="5.0.0")
    assert services.reserve_peer_state()["floor"] == "5.0.0"
    monkeypatch.setattr(services, "reserve_pkg_in_present", lambda: True)
    assert _whys(services) == (LINES, LINES)
