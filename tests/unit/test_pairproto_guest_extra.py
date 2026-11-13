"""Поля гостевого канала сверх словаря 4.2.0 (`pairproto.GUEST_EXTRA`): `le` у `qview` —
эпоха, которую сервер AWG назвал в последнем ответе на пробу кворума.

Словарь гостевого канала, который знают шлюзы и серверы 4.2.x, снят в эталон
провода байт в байт (tests/wire/guest.json) и от нового поля не меняется; само
поле и `qview` с ним и без — эталон текущего дерева (tests/wire/guest-extra.json).
Здесь — разбор: новый приёмник поле берёт, без поля — тот же разбор, что прежде,
поле не того вида — отказ, как у любого поля словаря; канал пары поля не знает;
код тега v4.2.0 (tests/priorkit.py) слово с полем принимает и поле пропускает.

Цена ошибки: поле в словаре 4.2.0 — эталон прежней формы разошёлся бы с выпуском;
обязательное поле — шлюз прежней версии рвал бы сессию на каждом `qview`; прежний
приёмник, отвергающий слово с полем, — новый шлюз без голоса у резерва 4.2.x.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from awgbot.common import pairproto as pp
from awgbot.common.gwlink import ProtocolError
from tests import priorkit

pytestmark = pytest.mark.unit

WIRE = Path(__file__).resolve().parents[1] / "wire"
BODY = {"l": "a", "g": 4, "w": "see", "since": "2026-11-02T14:05:00", "e": 12, "i": {"hs": 3}, "tgt": "h"}


def test_the_new_receiver_keeps_le():
    got = pp.check(pp.GUEST_PROTO, "qview", {**BODY, "le": 13}, pp.GATEWAY)
    assert got["le"] == 13 and "tgt" not in got, got


def test_without_le_the_view_parses_as_before():
    got = pp.check(pp.GUEST_PROTO, "qview", BODY, pp.GATEWAY)
    assert got == {k: v for k, v in BODY.items() if k != "tgt"}, got


@pytest.mark.parametrize("bad", ["13", True, 1.5, None])
def test_le_of_another_kind_is_refused_like_any_field(bad):
    with pytest.raises(ProtocolError):
        pp.check(pp.GUEST_PROTO, "qview", {**BODY, "le": bad}, pp.GATEWAY)


def test_the_pair_channel_does_not_know_le():
    """`qview` второго сервера по каналу пары — свой взгляд, не ответ сервера шлюзу: поле там не берётся."""
    got = pp.check(pp.PAIR_PROTO, "qview", {**BODY, "le": 13}, pp.INVITER)
    assert "le" not in got, got


def test_the_dictionary_of_4_2_stays_as_it_is():
    """Новое поле не попадает ни в поля вида, ни в общий перечень необязательных: оба сняты в эталоны
    гостевого канала и канала пары как у 4.2.0."""
    assert "le" not in pp.GUEST_KINDS["qview"][1] and "le" not in pp.PAIR_KINDS["qview"][1]
    assert pp.OPTIONAL["qview"] == frozenset({"i"})
    assert set(pp.GUEST_EXTRA) <= set(pp.GUEST_KINDS), "поле сверх словаря у вида, которого в словаре нет"
    for kind, fields in pp.GUEST_EXTRA.items():
        assert not set(fields) & set(pp.GUEST_KINDS[kind][1]), f"{kind}: поле и в словаре 4.2.0, и сверх него"


def test_the_standard_carries_the_view_with_and_without_le():
    std = json.loads((WIRE / "guest-extra.json").read_text(encoding="utf-8"))
    assert std["fields"] == {"qview": {"le": ["int", None]}}, std["fields"]
    raws = [r["raw"] for r in std["qview"]]
    assert ["le" in r for r in raws] == [False, True], raws
    for r in raws:
        body = {k: v for k, v in r.items() if k not in ("t", "seq", "ts")}
        assert pp.check(pp.GUEST_PROTO, "qview", body, pp.GATEWAY).get("le") == r.get("le")


@pytest.fixture(scope="module")
def prior(tmp_path_factory) -> priorkit.PriorPair:
    return priorkit.prior_or_skip(tmp_path_factory)


def test_the_prior_release_accepts_the_view_with_le_and_drops_the_field(prior):
    seen = prior.guest_word("qview", {**BODY, "le": 13})
    assert seen["accepted"], seen
    assert "le" in seen["ignored"] and "le" not in seen["kept"], seen
    plain = prior.guest_word("qview", BODY)
    assert plain["accepted"] and plain["kept"] == seen["kept"], (plain, seen)
