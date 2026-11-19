"""Судьба сессии: слово не по форме сессию не рвёт; сбой исполнителя стороны и строка длиннее предела канала —
сессия закрыта на любом конце (гость переподключится и скажет `hello` заново); предел строки — свой, не предел канала
пары: реплика гостя — одно слово в мегабайты."""
from __future__ import annotations

import logging

import pytest

from awgbot.agent.reserve.guest.ctl.model import LINE_MAX
from awgbot.agent.wire.envelope import MAX_LINE as PAIR_MAX_LINE

from ._make import HOSTED, JRN_PLAIN, SECRET_MARK, link, pump_quiet


def test_garbage_does_not_break_the_session_and_the_next_word_is_executed() -> None:
    """Цена ошибки: одна порченая строка рвёт сессию — гость переподключается на каждом мусоре, и бот резерва
    теряет слова, сказанные между обрывом и новым `hello`."""
    ln = link()
    ln.host_conn.inject(b"not a word\n")
    ln.to_host.bye()
    pump_quiet(ln.pump_host)
    assert ln.host.ops() == ["bye"], f"после мусора слово не исполнено: {ln.host.ops()}"
    assert not ln.host_end.closed, "мусор закрыл сессию бота резерва"
    ln.guest_conn.inject(b"\x00\xff\n")
    ln.to_guest.stop()
    pump_quiet(ln.pump_guest)
    assert ln.guest.ops() == ["stop"] and not ln.guest_end.closed, "мусор закрыл сессию гостя"


def test_a_failing_executor_at_the_reserve_bot_closes_the_session(caplog: pytest.LogCaptureFixture) -> None:
    """Цена ошибки: исполнитель бота резерва упал на слове гостя, а сессия живёт дальше — следующие слова ложатся на
    полуприменённое состояние; гость не переподключается и не говорит `hello` заново."""
    ln = link()
    ln.host.fail["online"] = RuntimeError(SECRET_MARK)
    ln.to_host.online(n=1, jrn=JRN_PLAIN)
    ln.to_host.bye()
    caplog.set_level(logging.DEBUG)
    pump_quiet(ln.pump_host)
    assert ln.host.ops() == ["online"], f"после сбоя исполнителя исполнено ещё что-то: {ln.host.ops()}"
    assert ln.host_end.closed, "сбой исполнителя у бота резерва не закрыл сессию"
    assert SECRET_MARK not in caplog.text, "текст исключения исполнителя попал в журнал канала"
    with pytest.raises(ConnectionError):
        ln.to_guest.stop()


def test_a_failing_executor_at_the_guest_closes_the_session_too(caplog: pytest.LogCaptureFixture) -> None:
    """Цена ошибки: исполнитель гостя упал (замок базы) на `state`, а сессия цела — гость живёт с недоставленным
    состоянием до следующего слова; в прежнем выпуске клиент гостя закрывал сессию и переподключался, а `hello`
    новой сессии возвращал всё с начала."""
    ln = link()
    ln.guest.fail["state"] = RuntimeError(SECRET_MARK)
    ln.to_guest.state(s=HOSTED)
    ln.to_guest.stop()
    caplog.set_level(logging.DEBUG)
    pump_quiet(ln.pump_guest)
    assert ln.guest.ops() == ["state"], f"после сбоя исполнителя гость исполнил ещё что-то: {ln.guest.ops()}"
    assert ln.guest_end.closed, "сбой исполнителя у гостя не закрыл сессию"
    assert SECRET_MARK not in caplog.text, "текст исключения исполнителя попал в журнал канала"
    with pytest.raises(ConnectionError):
        ln.to_host.bye()


def test_the_line_limit_is_the_local_one_and_not_below_the_previous_release() -> None:
    """Цена ошибки: локальный канал берёт предел канала пары (256 КБ) — реплика гостя в десятки мегабайт не доходит
    никогда, гость переподключается и шлёт её снова без конца."""
    assert LINE_MAX > PAIR_MAX_LINE, "предел строки локального канала не выше предела канала пары"
    assert LINE_MAX >= 64 * 1024 * 1024 + 1024, "предел строки ниже прежнего выпуска (64 МиБ + 1024)"


def test_a_replica_above_the_pair_channel_limit_arrives_whole() -> None:
    """Цена ошибки: реплика больше предела канала пары обрезается или рвёт сессию — бот резерва не получает снимок
    базы гостя, и после перезагрузки резерва гость поднимается со старой базой."""
    blob = bytes(range(256)) * (PAIR_MAX_LINE // 256 + 1024)
    ln = link()
    ln.to_host.replica(blob=blob)
    ln.pump_host()
    assert ln.host.ops() == ["replica"] and ln.host.calls[0][1]["blob"] == blob, "реплика дошла не целиком"
    assert not ln.host_end.closed


def test_a_line_over_the_limit_from_the_transport_closes_the_session() -> None:
    """Цена ошибки: транспорт отказал строкой длиннее предела, а конец живёт дальше с потерянной границей строк —
    следующие слова разбираются с середины чужой строки."""
    ln = link()
    ln.to_host.tg_taken()
    ln.host_conn.limit = 8
    pump_quiet(ln.pump_host)
    assert ln.host.calls == [], "строка длиннее предела исполнена"
    assert ln.host_end.closed, "строка длиннее предела не закрыла сессию"


def test_a_line_over_the_limit_handed_by_the_transport_is_not_parsed_and_closes_the_session() -> None:
    """Цена ошибки: транспорт без своего предела отдал строку длиннее `LINE_MAX`, а конец её разбирает — память
    процесса уходит на строку, которую прежний выпуск не принимал."""
    ln = link()
    ln.host_conn.limit = LINE_MAX + 16
    ln.host_conn.inject(b"x" * (LINE_MAX + 1))
    ln.to_host.bye()
    pump_quiet(ln.pump_host)
    assert ln.host.calls == [], "после строки длиннее предела исполнено слово"
    assert ln.host_end.closed, "строка длиннее предела не закрыла сессию"
