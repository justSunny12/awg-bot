"""Незнакомый вид слова сервера — строка журнала шлюза один раз на вид за сессию, а не на каждое слово.

Цена ошибки: сервер более нового выпуска шлёт новое слово каждым тактом — журнал шлюза (карта памяти) забивается
одинаковыми строками; либо строки нет вовсе — и расхождение выпусков не видно в журнале.
"""
from __future__ import annotations

import logging

from ._make import wait

LOGGER = "awgbot.agent.gw.channel"


def _lines(caplog, kind: str) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name.startswith(LOGGER) and kind in r.getMessage()]


def test_an_unknown_kind_goes_to_the_journal_once_per_kind_in_a_session(ch, caplog):
    caplog.set_level(logging.INFO, logger=LOGGER)
    ch.scene.part("gw.lan", ["lists_ok"])
    srv = ch.open()
    for kind in ("zz_future", "zz_future", "zz_next", "zz_future"):
        srv.raw_word(kind, {"x": 1})
    srv.say("lists_ok", {"hash": "a" * 64})
    assert wait(lambda: ch.scene.words()), "после незнакомых видов знакомое слово не дошло"
    for kind in ("zz_future", "zz_next"):
        said = _lines(caplog, kind)
        assert len(said) == 1, f"незнакомое {kind}: строк журнала {len(said)} за сессию"
        assert said[0].levelno == logging.INFO, f"строка о незнакомом виде уровня {said[0].levelname}"


def test_a_new_session_tells_an_unknown_kind_again(ch, caplog):
    caplog.set_level(logging.INFO, logger=LOGGER)
    ch.scene.part("gw.lan", ["lists_ok"])
    srv = ch.open()
    srv.raw_word("zz_future", {"x": 1})
    srv.say("lists_ok", {"hash": "a" * 64})
    assert wait(lambda: len(ch.scene.words()) == 1)
    srv = ch.reopen()
    srv.raw_word("zz_future", {"x": 1})
    srv.say("lists_ok", {"hash": "b" * 64})
    assert wait(lambda: len(ch.scene.words()) == 2), "во второй сессии знакомое слово не дошло"
    assert len(_lines(caplog, "zz_future")) == 2, "в новой сессии незнакомый вид не записан снова"
