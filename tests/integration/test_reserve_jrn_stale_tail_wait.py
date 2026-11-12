"""Основа узнаёт от резерва эпоху своей линии больше своей (`jstale`), а её хвост к отправке лежит
под теми же номерами, что свои неподтверждённые события: слой журнала такую уступку отказывает
(`ValueError` — она затёрла бы хвост), и разбор слова обязан это пережить.

Цена ошибки: отказ выходит из разбора слова резерва исключением — такт пары падает на каждом его
слове, пока хвост не перенесён; или уступка всё же записана — строки хвоста заменены, правки людей
пропали.
"""
from __future__ import annotations

import logging

import pytest

from tests.integration import _reserve_common as rc

pytestmark = pytest.mark.integration
rsv = rc.rsv


def test_a_refused_yield_leaves_the_epoch_and_the_word_handler_alive(services, rsv, monkeypatch, caplog):
    svc = services
    svc.db.jrn_pass(holder="self", role="holder", why="DUMMY")
    before = dict(svc.db.jrn_meta())
    monkeypatch.setattr(type(svc), "reserve_peer_state", lambda self: {"inn": "serving", "jrn_keep": {}})

    def refuse(e, why, fork_i=None):
        raise ValueError("DUMMY-tail-in-the-way")

    monkeypatch.setattr(svc.db, "jrn_adopt", refuse)
    with caplog.at_level(logging.WARNING):
        svc._jrn_stale_in(int(before["epoch"]) + 1)
    after = dict(svc.db.jrn_meta())
    assert (after["epoch"], after["holder"], after["role"]) == (before["epoch"], before["holder"], before["role"])
    assert any("DUMMY-tail-in-the-way" in r.getMessage() for r in caplog.records), "отказ уступки не попал в журнал"
