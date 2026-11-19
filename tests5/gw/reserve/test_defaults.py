"""Исполнения швов по умолчанию (докстрока `build.py`): запись у авторитетного сервера и разрешение имени — общим
помощником `common/dnsauth`, своего запроса к DNS за именем у модуля нет.

Цена ошибки: свой запрос к DNS мимо общего помощника — второй путь со своими сроками и отказами; «не прочиталось»,
ставшее пустым ответом, закрыло бы пересылку посреди переезда (запись «указывает не туда»).
"""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.agent.gw.reserve import _host as reserve_host, record
from awgbot.agent.gw.reserve._net import Real
from awgbot.common import dnsauth

from . import _make as M


class _Names:
    """На месте `dnsauth.Names`: ответы теста, журнал вопросов."""

    def __init__(self, answer: tuple[tuple[str, ...], int] | None, fault: dnsauth.DnsFault | None = None) -> None:
        self.answer, self.fault = answer, fault
        self.asked: list[tuple[str, Any]] = []

    def authoritative(self, name: str) -> tuple[tuple[str, ...], int] | None:
        self.asked.append(("auth", name))
        return self.answer

    def resolve4(self, host: str, timeout: float = dnsauth.TIMEOUT) -> str:
        self.asked.append(("resolve4", host))
        return M.RSV_IP


def test_the_record_is_read_by_the_common_helper():
    names = _Names(((M.RSV_IP,), 60))
    assert tuple(record.AuthDns(names).addrs(M.RECORD)) == (M.RSV_IP,)    # type: ignore[arg-type]
    assert names.asked == [("auth", M.RECORD)]


def test_an_unread_record_is_a_refusal_not_an_empty_answer():
    """Не прочиталась — отказ (`OSError`), а не «записи нет»: факт записи тогда «не знаю» и пересылку не трогает."""
    names = _Names(None, dnsauth.DnsFault("silent", "192.0.2.53"))
    with pytest.raises(OSError):
        record.AuthDns(names).addrs(M.RECORD)                                  # type: ignore[arg-type]


def test_an_unread_record_keeps_the_last_fact_and_without_it_says_unknown():
    names = _Names(None, dnsauth.DnsFault("silent"))
    rec = record.Record(record.AuthDns(names), monotonic=lambda: 0.0, jitter=lambda s: s)   # type: ignore[arg-type]
    assert rec.points_to(M.RECORD, M.RSV_IP) is None


def test_a_name_is_resolved_by_the_common_helper():
    names = _Names(None)
    real = Real(reserve_host.Core(M.HostScene(M.Net()).host), names)          # type: ignore[arg-type]
    assert real.resolve4("rsv.example.org", 3.0) == M.RSV_IP
    assert names.asked == [("resolve4", "rsv.example.org")]
