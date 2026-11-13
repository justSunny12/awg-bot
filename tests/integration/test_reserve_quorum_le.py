"""Резерв принимает от шлюза основы поле `le` слова `qview` (эпоха, которую основа
назвала шлюзу в последнем ответе на пробу) и кладёт его во взгляд этого шлюза рядом
с остальным (quorum/inbound: reserve_quorum_guest_view_in). Решений по полю нет:
кандидат считает голоса и открывает окно кода так же, как без него.

Мир — `Cand` из tests/integration/_reserve_vote_common.py: резерв «Alpha» (сторона
`a`), линия `b` второй стороны с составом b, a, b1, b2 (v = 3, t = 2), шлюзы
«Beta» — слоты 1 и 2 на гостевом канале; тело слова проходит словарь гостевого
канала, как у слушателя (runtime/pairlink/guest), часы — модельные.

Цена ошибки: поле не доходит до взгляда — позже прочитать факт «основа приняла
эпоху» негде; отсутствие поля, затирающее названное, — шлюз прежней версии или
новый до ответа основы стирал бы факт; поле в счёте кандидата — переезд или окно
кода по эпохе, а не по голосам.
"""
from __future__ import annotations

import pytest

from awgbot.common import pairproto as pp
from tests.integration import _reserve_common as rc
from tests.integration._reserve_vote_common import LINE, NEED2, ASK, T_UP, Cand, box, gw_sent, sent

pytestmark = pytest.mark.integration
rsv = rc.rsv
__all__ = ["box"]

LES = [None, 7, 8]                                       # нет поля; эпоха линии; основа ответила под следующей


@pytest.fixture()
def c(box, monkeypatch):
    return Cand(box, monkeypatch)


def _view(c, slot: int, w: str, le: int | None) -> list[tuple]:
    body = {"l": LINE, "g": 1, "w": w, "e": 7, "since": f"2026-10-30T10:0{slot}:{len(w)}0+03:00", "tgt": "h"}
    if le is not None:
        body["le"] = le
    return c.s.reserve_guest_in(slot, "qview", pp.check(pp.GUEST_PROTO, "qview", body, pp.GATEWAY))


def _stored(c, slot: int) -> dict:
    return dict(c.s.reserve_quorum_gw_views(LINE).get(f"{LINE}{slot}") or {})


# ── поле во взгляде ─────────────────────────────────────────────────────────

def test_le_lands_in_the_stored_view_of_that_gateway(c):
    _view(c, 1, "see", 8)
    _view(c, 2, "see", None)
    one, two = _stored(c, 1), _stored(c, 2)
    assert (one["w"], one["e"], one["le"], one["via"]) == ("see", 7, 8, "guest"), one
    assert "le" not in two, f"шлюз без поля — эпоха ответа выдумана: {two}"


def test_a_view_without_le_keeps_the_last_named_one(c):
    """Поля нет — «не знаю», а не «ноль»: названная раньше эпоха ответа остаётся; новая — заменяет."""
    _view(c, 1, "see", 8)
    _view(c, 1, "uns", None)
    assert (_stored(c, 1)["w"], _stored(c, 1)["le"]) == ("uns", 8)
    _view(c, 1, "see", 9)
    assert _stored(c, 1)["le"] == 9


def test_a_new_session_of_the_gateway_forgets_the_view_with_its_le(c):
    """Новая сессия шлюза — прежний взгляд неизвестен до свежего `qview` (и `qask` за ним); `le`
    уходит вместе со взглядом и возвращается первым же словом шлюза."""
    _view(c, 1, "see", 8)
    c.b.gone(1)
    c.b.hello(1)
    assert _stored(c, 1) == {}
    _view(c, 1, "see", 8)
    assert _stored(c, 1)["le"] == 8


# ── счёт кандидата от поля не зависит ────────────────────────────────────────

@pytest.mark.parametrize("le", LES)
def test_the_majority_of_no_takes_after_t_up_with_or_without_le(c, le):
    c.own("uns")
    _view(c, 1, "uns", le)
    _view(c, 2, "uns", le)
    acts = c.tick() + c.run(T_UP - 5)
    assert not gw_sent(acts, "qtake"), "«забираю» раньше T_up"
    acts = c.run(5)
    assert sorted(gw_sent(acts, "qtake")) == [(1, {"l": LINE, "e": 7}), (2, {"l": LINE, "e": 7})], acts
    assert [a["case"] for a in sent(acts, "ask")] == ["q"] and c.stage() == "ask"
    assert c.s.reserve_quorum_candidate_view()["no"] == 3


@pytest.mark.parametrize("le", LES)
def test_seeing_gateways_keep_the_code_window_shut_with_or_without_le(c, le):
    c.own("uns")
    _view(c, 1, "see", le)
    _view(c, 2, "see", le)
    acts = c.tick() + c.run(T_UP + 10)
    assert not gw_sent(acts, "qtake") and not gw_sent(acts, "qask"), acts
    assert not c.s.reserve_code_window()["open"], "основу видят, а окно кода открыто"
    assert c.s.reserve_quorum_candidate_view()["no"] == 1


@pytest.mark.parametrize("le", LES)
def test_the_code_window_by_the_decision_opens_and_closes_the_same_with_or_without_le(c, le):
    c.own("uns")
    _view(c, 1, "uns", le)
    _view(c, 2, "uns", le)
    c.tick()
    c.run(T_UP)
    c.run(ASK)
    c.run(NEED2)
    assert c.s.reserve_code_window()["open"], "окно кода в ходе решения не открылось"
    _view(c, 1, "see", le)
    _view(c, 2, "see", le)
    c.tick()
    assert not c.s.reserve_code_window()["open"] and c.stage() == "", "шлюзы снова видят — окно осталось"
