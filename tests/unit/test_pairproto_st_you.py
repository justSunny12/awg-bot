"""Поле `you` слова `st` канала пары — «где я тебя вижу»: адрес без порта, с которого ядро
видит вторую сторону. Необязательное: сторона без него слово не шлёт, приёмник без
поля разбирает слово как прежде, а приёмник прежнего вида незнакомое поле пропускает.

Сторона прежнего вида проверяется двумя путями: словарь этого дерева без поля и код
тега v4.2.0 в отдельном интерпретаторе (tests/priorkit.py) — тот, что живёт на втором
сервере, пока его не обновили. Урезанному `st` (сторона без `id1`) поле не кладётся.

Цена ошибки: обязательное поле — сторона, не знающая его, рвёт сессию пары на каждом
переподключении; поле без потолка длины — мусор второй стороны в состоянии пары;
незнакомое поле, отвергнутое прежним выпуском, — пара 5.0.0 ↔ 4.2.x без канала.
"""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.pair.floor import st_below_floor
from awgbot.common import pairid1, pairproto as pp
from awgbot.common.gwlink import ProtocolError
from awgbot.domain.services.reserve import compat
from tests import priorkit

pytestmark = pytest.mark.unit


def _st(**over) -> dict:
    body = {"ready": True, "name": "Beta", "version": "4.2.0", "caps": list(compat.CAPS), "gen": 0, "ports": [45871],
            "self": "198.51.100.4", "out": "home", "in": "idle", "pkg": {"gen": 0, "fp": ""}, "admin_id": 1000,
            "admin_opened": False, "gw": True}
    body.update(over)
    return body


@pytest.fixture(scope="module")
def prior(tmp_path_factory) -> priorkit.PriorPair:
    return priorkit.prior_or_skip(tmp_path_factory)


def test_you_is_an_optional_string_with_a_cap():
    assert pp.PAIR_KINDS["st"][1]["you"] == (str, pp.MAX_HOST)
    assert "you" in pp.OPTIONAL["st"]


def test_the_st_is_read_with_and_without_you():
    assert pp.check(pp.PAIR_PROTO, "st", _st(you="203.0.113.7"), pp.INVITER)["you"] == "203.0.113.7"
    assert "you" not in pp.check(pp.PAIR_PROTO, "st", _st(), pp.ACCEPTOR)


@pytest.mark.parametrize("value", [7, ["203.0.113.7"], "1" * (pp.MAX_HOST + 1)])
def test_a_you_of_the_wrong_kind_or_length_is_refused(value):
    with pytest.raises(ProtocolError):
        pp.check(pp.PAIR_PROTO, "st", _st(you=value), pp.INVITER)


def test_a_dictionary_without_the_field_reads_the_word_and_drops_it(monkeypatch):
    who, fields = pp.PAIR_KINDS["st"]
    monkeypatch.setitem(pp.PAIR_KINDS, "st", (who, {k: v for k, v in fields.items() if k != "you"}))
    monkeypatch.setitem(pp.OPTIONAL, "st", pp.OPTIONAL["st"] - {"you"})
    got = pp.check(pp.PAIR_PROTO, "st", _st(you="203.0.113.7"), pp.INVITER)
    assert "you" not in got and got["name"] == "Beta"


def test_the_trimmed_st_drops_you():
    assert "you" in pairid1.BELOW_FLOOR_ST_DROPPED
    assert "you" not in st_below_floor(_st(you="203.0.113.7", floor="5.0.0"))


def test_the_prior_release_reads_an_st_with_you_and_ignores_the_field(prior):
    seen = prior.st(_st(you="203.0.113.7"), sender=priorkit.INVITER)
    assert seen["accepted"], seen
    assert "you" in seen["ignored"] and "you" not in seen["kept"], seen
