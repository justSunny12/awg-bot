"""Сторона лидера кворума: слепота своего зонда — вход `probe_sent`, отметка строки и строки журнала.

Цена ошибки: зонд, из которого пробы не уходят, принимается за молчание второй стороны; о долгой слепоте журнал
молчит либо пишет строку на каждую пробу.
"""
from __future__ import annotations

import logging
import socket

from awgbot.agent.reserve.quorum.dgram import ifindex
from awgbot.agent.reserve.quorum.lead_moves import blind_limit
from awgbot.agent.reserve.quorum.lead_side import LOG_BLIND, LOG_SEES
from awgbot.proto.types import IfName

from ._make import LOGGER, T, make


def _codes(caplog) -> list[str]:
    return [str(r.args[0]) for r in caplog.records
            if r.name == LOGGER and isinstance(r.args, tuple) and r.args and r.args[0] in (LOG_BLIND, LOG_SEES)]


def test_a_sent_probe_without_a_mark_changes_nothing(tmp_path, caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path).up()
    assert rig.side.probe_sent(True) == ""
    assert rig.data().blind_since is None and not _codes(caplog)


def test_blindness_is_marked_once_told_at_the_limit_and_closed_by_a_sent_probe(tmp_path, caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path).up()
    limit = blind_limit(T.up_s)
    since = rig.clock.moment()
    assert rig.side.probe_sent(False) == "N01"
    assert rig.data().blind_since == since and not rig.data().blind_told
    rig.shift(limit - 1)
    assert rig.side.probe_sent(False) == "", "до предела слепота не говорится"
    assert not _codes(caplog)
    rig.shift(1)
    assert rig.side.probe_sent(False) == "N03"
    assert rig.data().blind_told and rig.data().blind_since == since
    rig.shift(30)
    assert rig.side.probe_sent(False) == ""
    assert _codes(caplog) == [LOG_BLIND], "строка о долгой слепоте — одна на эпизод"
    assert rig.side.probe_sent(True) == "N02"
    assert rig.data().blind_since is None and not rig.data().blind_told
    assert rig.side.probe_sent(True) == ""
    assert _codes(caplog) == [LOG_BLIND, LOG_SEES]


def test_a_short_blindness_ends_without_a_line(tmp_path, caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path).up()
    assert rig.side.probe_sent(False) == "N01"
    rig.shift(5)
    assert rig.side.probe_sent(True) == "N02"
    assert rig.data().blind_since is None and not _codes(caplog)


def test_the_told_mark_survives_a_restart_and_the_return_is_still_said(tmp_path, caplog):
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path).up()
    rig.side.probe_sent(False)
    rig.shift(blind_limit(T.up_s))
    assert rig.side.probe_sent(False) == "N03"
    rig.restart()
    assert rig.side.probe_sent(False) == "", "после перезапуска о той же слепоте второй строки нет"
    assert rig.side.probe_sent(True) == "N02"
    assert _codes(caplog) == [LOG_BLIND, LOG_SEES]


def test_ifindex_of_a_standing_and_of_a_missing_interface():
    name = socket.if_nameindex()[0][1]
    assert ifindex(IfName(name)) > 0
    assert ifindex(IfName("awgnone9")) == 0
