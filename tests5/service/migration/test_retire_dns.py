"""DNS пользователей не переведён на финале — переезд не доведён: прежний основной интерфейс и записи на нём не
снимаются, повтор тактом наблюдения переводит DNS и доснимает их.

Цена ошибки: адрес резолвера прежней подсети остаётся у людей, а интерфейс с его записями уже снят — повторить
перевод больше нечем (резолвер ищет прежний среди интерфейсов), и DNS пользователей сломан до вмешательства руками.
"""
from __future__ import annotations

import base64

from awgbot.proto.errors import ApiError

from ._make import DNS, MAIN


def _refused(old):
    raise ApiError("unavailable", {"via": "agent"})


def _quarantined(w) -> int:
    """Запись, которая останется на прежнем основном (без закрытого ключа у сервера — двойника не получит)."""
    key = base64.b64encode(b"\xab" * 32).decode()
    got = w.devices.quarantine(key, key, "192.0.2.77", MAIN)
    assert got is not None
    return int(got)


def _finished_and_restarted(w) -> int:
    p = w.user(700, "Ann")
    w.dev(p, "Dev0")
    q = _quarantined(w)
    w.started()
    w.resolver.reset("moving_promote").answer_with("moving_promote", _refused)
    with w.admin_as():
        w.migration.finish()
    w.rebuild()
    w.start("migration")
    return q


def _ids(w) -> set[int]:
    return {int(d.id) for d in w.devices.all()}


def test_a_refused_dns_switch_keeps_the_old_interface_and_its_records(w):
    q = _finished_and_restarted(w)
    assert len(w.mig_events.of("evt_migration_promoted")) == 1, "стенд: повышение не состоялось"
    assert MAIN in w.peers.retired, "стенд: прежний основной не погашен"
    assert MAIN in w.peers.old, "прежний интерфейс снят, хотя DNS пользователей не переведён"
    assert w.peers.api.calls_of("iface_drop") == []
    assert q in _ids(w), "запись прежнего интерфейса снята, хотя DNS пользователей не переведён"


def test_the_watch_tick_switches_the_dns_and_drops_the_old_interface(w):
    q = _finished_and_restarted(w)
    w.tick("migration.watch")
    assert MAIN in w.peers.old and q in _ids(w), "отказ резолвера на повторе снял прежний интерфейс"
    w.resolver.reset("moving_promote").answer("moving_promote", DNS)
    w.tick("migration.watch")
    assert w.resolver.calls_of("moving_promote")[-1] == {"old": MAIN}, "повтор не перевёл DNS пользователей"
    assert w.peers.old == [], "повтор не доснял прежний интерфейс после перевода DNS"
    assert q not in _ids(w), "повтор не доснял запись прежнего интерфейса"
