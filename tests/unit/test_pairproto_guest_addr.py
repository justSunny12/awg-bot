"""Слово гостевого канала `addr{ip}` — вид сверх словаря 4.2.0 (`pairproto.GUEST_EXTRA_KINDS`):
второй сервер пары называет шлюзу адрес, с которого видит его сервер AWG. Возможность
`addr1` шлюз называет в `hello`; шлюзу без неё слово не шлётся.

Словарь гостевого канала, который знают шлюзы и серверы 4.2.x, снят в эталон провода
байт в байт (tests/wire/guest.json) и от нового вида не меняется; вид и его строка —
эталон текущего дерева (tests/wire/guest-extra.json). Сторона прежнего выпуска — код
тега v4.2.0 в отдельном интерпретаторе (tests/priorkit.py): слово для неё незнакомое
(пропуск, сессия цела), `hello` с новой возможностью она принимает.

Цена ошибки: вид в словаре 4.2.0 — эталон прежней формы разошёлся бы с выпуском; слово,
принятое не с той стороны или с мусором вместо адреса, — шлюз стучится линком куда скажут;
прежний резерв, отвергающий `hello` с новой возможностью, — новый шлюз без гостевого канала.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from awgbot.agent.gw.reserve import vote
from awgbot.common import pairproto as pp
from awgbot.common import srvaddr
from awgbot.common.gwlink import ProtocolError
from tests import priorkit

pytestmark = pytest.mark.unit

WIRE = Path(__file__).resolve().parents[1] / "wire"
BODY = {"ip": "203.0.113.7"}


def test_the_reserve_may_say_addr_and_the_body_is_one_short_string():
    assert pp.check(pp.GUEST_PROTO, "addr", {**BODY, "extra": 1}, pp.RESERVE) == BODY


def test_the_gateway_may_not_say_it():
    with pytest.raises(ProtocolError) as e:
        pp.check(pp.GUEST_PROTO, "addr", BODY, pp.GATEWAY)
    assert not isinstance(e.value, pp.UnknownKind), "вид известен — не с той стороны это отказ, а не пропуск"


@pytest.mark.parametrize("body", [{}, {"ip": 7}, {"ip": None}, {"ip": ["203.0.113.7"]}, {"ip": "1" * 16}])
def test_a_body_out_of_form_is_refused(body):
    with pytest.raises(ProtocolError):
        pp.check(pp.GUEST_PROTO, "addr", body, pp.RESERVE)


def test_the_pair_channel_does_not_know_the_word():
    with pytest.raises(pp.UnknownKind):
        pp.check(pp.PAIR_PROTO, "addr", BODY, pp.INVITER)


def test_the_dictionary_of_4_2_stays_as_it_is():
    assert "addr" not in pp.GUEST_KINDS and "addr" not in pp.kinds_for(pp.GUEST_PROTO)
    assert not set(pp.GUEST_EXTRA_KINDS) & set(pp.GUEST_KINDS), "вид и в словаре 4.2.0, и сверх него"
    assert pp.GUEST_EXTRA_KINDS == {"addr": (pp.RESERVE, {"ip": (str, 15)})}


def test_the_gateway_names_the_capability_in_its_hello():
    assert srvaddr.CAP in vote.GW_CAPS
    assert vote.GW_CAPS[:3] == ("rsv1", "quo1", "rsvtg1"), "прежние возможности — на прежних местах"


def test_the_standard_carries_the_kind_and_its_line():
    std = json.loads((WIRE / "guest-extra.json").read_text(encoding="utf-8"))
    assert std["kinds"] == {"addr": ["reserve", {"ip": ["str", 15]}]}, std["kinds"]
    (row,) = std["addr"]
    body = {k: v for k, v in row["raw"].items() if k not in ("t", "seq", "ts")}
    assert row["raw"]["t"] == "addr" and pp.check(pp.GUEST_PROTO, "addr", body, pp.RESERVE) == body


@pytest.fixture(scope="module")
def prior(tmp_path_factory) -> priorkit.PriorPair:
    return priorkit.prior_or_skip(tmp_path_factory)


def test_the_prior_release_takes_the_word_as_unknown_not_as_garbage(prior):
    seen = prior.guest_word("addr", BODY, sender=pp.RESERVE)
    assert seen["unknown_kind"] and not seen["accepted"] and seen["rejected"] is None, seen


def test_the_prior_reserve_accepts_a_hello_with_the_new_capability(prior):
    seen = prior.guest_word("hello", {"slot": 1, "caps": list(vote.GW_CAPS), "nonce": "DUMMY"})
    assert seen["accepted"], seen
    assert "caps" in seen["kept"] and not seen["ignored"], seen
