"""Списки доменов резолвера гостевой зоны (`route.domains_put` в сборке для зоны,
`dns_reload="watch"`): гость кладёт файл списков, резолвер зоны перезапускает юнит наблюдения за
файлом и кладёт отметку применённых списков в каталог состояния зоны; запись ждёт отметку.

Юнит перезапуска зоны здесь — поток теста: дождался новых списков в файле гостя — кладёт их
копию отметкой (событие по файлу, а не по времени). Сроки гостя — в множителе `FAST`.

Цена ошибки: запись, не дождавшаяся перезапуска, — досев наборов спрашивает резолвер о
доменах, которых тот ещё не знает, и адреса уходят мимо шлюза; «применено» без отметки —
агент гостя считает списки стоящими, а резолвер зоны поднят с прежними; отказ без срока
при отсутствии юнита зоны — запись висит до таймаута вызова на каждой правке.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from awgbot.core.route.model import DomainList
from awgbot.proto.errors import ApiError

from tests5.core.route._make import ZONE_MARK
from tests5.kit.core import assembly, outcome
from tests5.kit.core.fixtures import FAST

LISTS = (DomainList("vpn_base", ("gosuslugi.ru", "ozon.ru")),)
LIMIT_S = 20.0


class _ZoneRestart:
    """Юнит перезапуска резолвера зоны: новые списки в файле гостя — их копия отметкой."""

    def __init__(self, lists: Path, mark: Path) -> None:
        self._lists, self._mark = lists, mark
        self._stop = threading.Event()
        self.applied: list[str] = []
        self._seen = lists.read_text() if lists.exists() else ""
        self._thread = threading.Thread(target=self._run, daemon=True)

    def __enter__(self) -> "_ZoneRestart":
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        self._thread.join(LIMIT_S)

    def _run(self) -> None:
        while not self._stop.wait(0.02):
            try:
                text = self._lists.read_text()
            except OSError:
                continue
            if text and text != self._seen:
                self._seen = text
                self._mark.write_text(text)
                self.applied.append(text)


@pytest.fixture()
def zone(core_system, core_zone):
    core_system.program("dnsmasq", out="dnsmasq: syntax check OK.\n")
    return assembly.guest_host(core_system, core_zone, applied=True, scale=FAST)


def _paths(system):
    return system.path(assembly.ZONE_LISTS), system.path(assembly.ZONE_APPLIED_DIR) / ZONE_MARK


def test_the_lists_are_written_and_the_answer_waits_for_the_zone_resolver_restart(core_system, zone):
    lists, mark = _paths(core_system)
    with _ZoneRestart(lists, mark) as unit:
        assert zone.route.domains_put(lists=LISTS) is True
    text = lists.read_text()
    assert "gosuslugi.ru" in text and "vpn_base" in text, text
    assert unit.applied == [text], "резолвер зоны перезапускался не ровно один раз"
    assert all(c.cwd == "zone" for c in core_system.calls("dnsmasq")), "проверка списков мимо исполнителя зоны"


def test_the_same_lists_applied_touch_nothing(core_system, zone):
    lists, mark = _paths(core_system)
    with _ZoneRestart(lists, mark) as unit:
        zone.route.domains_put(lists=LISTS)
        before = lists.stat().st_mtime_ns
        assert zone.route.domains_put(lists=LISTS) is False
    assert lists.stat().st_mtime_ns == before and len(unit.applied) == 1


def test_without_the_restart_the_write_is_failed_restart_and_the_file_stays(core_system, zone):
    lists, _mark = _paths(core_system)
    start = time.monotonic()
    with pytest.raises(ApiError) as e:
        zone.route.domains_put(lists=LISTS)
    outcome.assert_refusal(e.value, "failed", "restart")
    assert time.monotonic() - start < LIMIT_S
    assert "gosuslugi.ru" in lists.read_text(), "записанный файл гостя убран"


def test_without_the_mark_directory_the_write_is_failed_restart_at_once(core_system, core_zone):
    core_system.program("dnsmasq", out="dnsmasq: syntax check OK.\n")
    gh = assembly.guest_host(core_system, core_zone)           # зона без юнита перезапуска резолвера
    with pytest.raises(ApiError) as e:
        gh.route.domains_put(lists=LISTS)
    outcome.assert_refusal(e.value, "failed", "restart")
