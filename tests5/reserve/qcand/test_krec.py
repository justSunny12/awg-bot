"""Запись `rsv_qkeys_in`: форма строки и строгий разбор."""
from __future__ import annotations

import json
from typing import Any, Callable

import pytest

from awgbot.agent.reserve.quorum import cand_krec
from awgbot.agent.reserve.quorum.cand_krec import KrecBad
from awgbot.agent.reserve.quorum.cand_model import PeerKeys, PeerKeysState
from tests5.reserve.qcand._facts import CBOX, CY, QBOX, Y, keys
from tests5.reserve.qcand._make import NOW, at

CUR = keys(at(60), m_gen=2, mf="dummymf2", poly=3)
PREV = keys(NOW)
FULL = PeerKeysState(cur=CUR, prev=PREV)

Spoil = Callable[[dict[str, Any]], None]


def _set(who: str, **kw: Any) -> Spoil:
    def spoil(d: dict[str, Any]) -> None:
        d[who].update(kw)
    return spoil


def _drop(who: str | None, field: str) -> Spoil:
    def spoil(d: dict[str, Any]) -> None:
        del (d if who is None else d[who])[field]
    return spoil


def _top(**kw: Any) -> Spoil:
    def spoil(d: dict[str, Any]) -> None:
        d.update(kw)
    return spoil


@pytest.mark.parametrize("rec", [
    FULL,
    PeerKeysState(cur=CUR, prev=None),
    PeerKeysState(cur=PREV, prev=None),
    PeerKeysState(cur=PREV, prev=CUR),
], ids=["poly-prev", "poly", "plain", "plain-prev-poly"])
def test_round_trip(rec: PeerKeysState) -> None:
    raw = cand_krec.dump(rec)
    assert cand_krec.load(raw) == rec
    assert cand_krec.dump(cand_krec.load(raw) or rec) == raw


def test_dump_is_sorted_compact() -> None:
    raw = cand_krec.dump(FULL)
    body = json.loads(raw)
    assert raw == json.dumps(body, separators=(",", ":"), sort_keys=True)
    assert "\n" not in raw
    assert set(body) == {"cur", "prev"}
    assert set(body["cur"]) == set(PeerKeys.__dataclass_fields__) == set(body["prev"])


def test_no_key_is_none() -> None:
    assert cand_krec.load(None) is None


BAD: list[tuple[str, Spoil | str, str]] = [
    ("not-json", "{", "json"),
    ("not-object", "[]", "json"),
    ("number", "7", "json"),
    ("extra-top", _top(zz=1), "json"),
    ("no-cur", _drop(None, "cur"), "json"),
    ("no-prev", _drop(None, "prev"), "json"),
    ("cur-null", _top(cur=None), "cur"),
    ("prev-list", _top(prev=[]), "prev"),
    ("extra-gen", _set("cur", zz=1), "cur"),
    ("missing-gen", _drop("cur", "mf"), "cur"),
    ("missing-prev-field", _drop("prev", "at"), "prev"),
    ("bool-number", _set("cur", c_gen=True), "cur.c_gen"),
    ("string-number", _set("cur", m_gen="2"), "cur.m_gen"),
    ("negative-m", _set("cur", m_gen=-1), "cur.m_gen"),
    ("thr-256", _set("cur", thr=256), "cur.thr"),
    ("line", _set("cur", l="c"), "cur.l"),
    ("empty-cy", _set("cur", cy=""), "cur.cy"),
    ("empty-cbox", _set("prev", cbox=""), "prev.cbox"),
    ("not-hex", _set("cur", cy="zz" * 16), "cur.cy"),
    ("qf-without-y", _set("cur", y=""), "cur.y"),
    ("y-without-qbox", _set("cur", qbox=""), "cur.qbox"),
    ("thr-empty-qf", _set("cur", qf=""), "cur.qf"),
    ("q-gen-zero", _set("cur", q_gen=0), "cur.q_gen"),
    ("thr-zero", _set("cur", thr=0), "cur.thr"),
    ("thr-one", _set("cur", thr=1), "cur.thr"),
    ("thr-one-without-poly", _set("prev", thr=1), "prev.thr"),
    ("poly-in-prev", _set("prev", y=Y), "prev.q_gen"),
    ("prev-other-line", _set("prev", l="b"), "prev.l"),
    ("long-print", _set("cur", mf="f" * 17), "cur.mf"),
    ("long-secret", _set("cur", cbox="ab" * 129), "cur.cbox"),
    ("moment", _set("cur", at="2026-11-05"), "cur.at"),
    ("moment-kind", _set("cur", at=5), "cur.at"),
]


@pytest.mark.parametrize("spoil,field", [(s, f) for _, s, f in BAD], ids=[n for n, _, _ in BAD])
def test_bad_shapes(spoil: Spoil | str, field: str) -> None:
    if isinstance(spoil, str):
        raw = spoil
    else:
        body = json.loads(cand_krec.dump(FULL))
        spoil(body)
        raw = json.dumps(body)
    with pytest.raises(KrecBad) as e:
        cand_krec.load(raw)
    assert e.value.field == field
    assert str(e.value) == field


@pytest.mark.parametrize("spoil", [_set("cur", qbox=""), _set("cur", thr=256), _set("prev", l="b"), _top(zz=1)])
def test_error_text_has_no_values(spoil: Spoil) -> None:
    body = json.loads(cand_krec.dump(FULL))
    spoil(body)
    with pytest.raises(KrecBad) as e:
        cand_krec.load(json.dumps(body))
    text = f"{e.value} {e.value!r} {e.value.args}"
    assert not [s for s in (CY, CBOX, Y, QBOX) if s in text]
    with pytest.raises(KrecBad) as e:
        cand_krec.load(cand_krec.dump(FULL)[:-1])        # обрезанная строка: не JSON, а секреты в ней есть
    assert not [s for s in (CY, CBOX, Y, QBOX) if s in f"{e.value} {e.value!r}"]
    assert e.value.__cause__ is None                     # текст разбора JSON несёт кусок строки — причиной не едет
