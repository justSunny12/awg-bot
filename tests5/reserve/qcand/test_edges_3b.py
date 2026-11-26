"""Сторона ключей резерва и читатель фактов `quorum_cand`: края, которые держат поведение.

Точка и ящик — hex ровно своей длины: пробелы разбор байт пропускает, поэтому длина строки сверяется отдельно.
Поколение `M` — пара (номер, отпечаток): другое поколение — и другой номер с тем же отпечатком, и тот же номер с
другим. Запись ложится транзакцией хозяина ключей с замком записи с первой строки; проекции и строку автомата
читатель берёт курсором вызывающего."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest

from awgbot.agent.reserve.fsm.views import InView, PeerAdminView, SessionView
from awgbot.agent.reserve.quorum.cand_model import PeerKeysState
from awgbot.agent.reserve.quorum.cand_table import KEY as ROW
from awgbot.agent.reserve.quorum.qk_side import OWNER
from tests5.reserve.qcand._facts import CBOX, CY, LOGGER, MF, QBOX, Y, keys, keys_rig, pkg, word
from tests5.reserve.qcand._make import NOW
from tests5.reserve.qcand._reader import make
from tests5.reserve.qkeys._make import codes

TAKEN, REFUSED = "qkeys_in_taken", "qkeys_in_refused"
MF2 = "dummymf2"
SECRETS = {"cy": CY, "cbox": CBOX, "y": Y, "qbox": QBOX}


@pytest.fixture(autouse=True)
def _journal(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger=LOGGER)


@pytest.mark.parametrize("field", list(SECRETS))
@pytest.mark.parametrize("spaced", ["tail", "inside"])
def test_hex_with_spaces_refused(tmp_path: Path, caplog: pytest.LogCaptureFixture, field: str, spaced: str) -> None:
    """Байт в значении ровно столько, сколько нужно, но строка длиннее на пробелы — слово не принимается."""
    value = SECRETS[field]
    padded = value + "  " if spaced == "tail" else value[:2] + " " + value[2:]
    assert len(bytes.fromhex(padded)) == len(bytes.fromhex(value))
    rig = keys_rig(tmp_path)
    assert rig.side.qkeys_in(word(poly=3, **{field: padded})) is True
    assert rig.raw() is None and rig.acks() == []
    assert codes(caplog) == [REFUSED]


def test_other_number_same_print_shifts_prev(tmp_path: Path) -> None:
    rig = keys_rig(tmp_path)
    rig.side.qkeys_in(word())
    first = rig.now()
    rig.clock.shift(seconds=60)
    rig.side.qkeys_in(word(m_gen=2))
    assert rig.rec() == PeerKeysState(cur=keys(rig.now(), m_gen=2), prev=keys(first))


def test_code_box_other_number_same_print(tmp_path: Path) -> None:
    rig = keys_rig(tmp_path)
    rig.put(keys(NOW, m_gen=2, mf=MF2), keys(NOW))
    assert rig.side.code_box(pkg(3, MF2)) is False
    assert rig.side.code_box(pkg(2, MF2)) is True
    assert MF != MF2


def test_same_word_again_is_not_journaled_twice(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    rig = keys_rig(tmp_path)
    rig.side.qkeys_in(word(poly=3))
    rig.clock.shift(seconds=60)
    rig.side.qkeys_in(word(poly=3))
    assert codes(caplog) == [TAKEN] and len(rig.acks()) == 2


def test_record_written_in_owners_locking_tx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rig = keys_rig(tmp_path)
    opened: list[dict[str, Any]] = []
    in_tx: list[bool] = []
    real_tx, real_put = rig.kernel.tx, rig.state.put

    def tx(**kw: Any) -> Any:
        opened.append(kw)
        return real_tx(**kw)

    def put(key: str, value: str, **kw: Any) -> bool:
        in_tx.append(rig.kernel.conn().in_transaction)
        return real_put(key, value, **kw)

    monkeypatch.setattr(rig.kernel, "tx", tx)
    monkeypatch.setattr(rig.state, "put", put)
    assert rig.side.qkeys_in(word(poly=3)) is True
    # первой открыта транзакция стороны; запись состояния внутри неё открывает свою, вложенную
    assert opened[0] == {"immediate": True, "owner": OWNER} and in_tx == [True]
    assert rig.rec() is not None


@pytest.mark.parametrize("paired", [True, False])
def test_reader_reads_by_callers_cursor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, paired: bool) -> None:
    rig = make(tmp_path, paired=paired)
    views: list[tuple[Any, Any]] = []
    rows: list[tuple[Any, Any]] = []
    real_view, real_row = rig.engine.view, rig.engine.row

    def view(kind: Any, **kw: Any) -> Any:
        views.append((kind, kw.get("cur")))
        return real_view(kind, **kw)

    def row(key: Any, **kw: Any) -> Any:
        rows.append((key, kw.get("cur")))
        return real_row(key, **kw)

    monkeypatch.setattr(rig.engine, "view", view)
    monkeypatch.setattr(rig.engine, "row", row)
    with rig.kernel.tx(immediate=True) as cur:
        rig.reader.facts(cur)
        assert rows == [(ROW, cur)]
        assert all(c is cur for _, c in views)
        assert {k for k, _ in views} == ({SessionView, InView, PeerAdminView} if paired else {SessionView, InView})
