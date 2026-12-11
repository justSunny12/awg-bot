"""Доводка прежнего основного при стойком отказе (гашение, снятие адреса резолвера): первые повторы — тактом
наблюдения, дальше — не раньше нарастающего срока; предупреждение в журнал — раз на серию для каждого шага; удача
сбрасывает серию. Погашенный процессом повтор не гасит заново; после перезапуска — одно гашение.

Цена ошибки: стойкий отказ (резолвер не принимает правку до починки руками) каждым тактом гасит интерфейс заново,
читает и правит резолвер и пишет строки журнала — часами; серия, не сброшенная удачей, откладывает следующую доводку
на полчаса с первого же отказа; гашение, повторённое каждым тактом, — лишние задания службы хоста при каждом отказе
резолвера.
"""
from __future__ import annotations

import logging

from awgbot.agent.migration._promote import OLD_RETRY_FREE, OLD_RETRY_GAP_S
from awgbot.proto.errors import ApiError

from ._make import DNS, MAIN
from .test_finish import _admin, _moving

_WATCH = "migration.watch"


def _refused(old):
    raise ApiError("unavailable", {"via": "agent"})


def _refuse_retire(w) -> None:
    w.peers.api.reset("iface_retire").refuse("iface_retire", "unavailable", {"via": "core", "code": "busy",
                                                                             "why": "job"})


def _restarted(w) -> None:
    w.rebuild()
    w.start("migration")


def _retires(w) -> int:
    return len(w.peers.api.calls_of("iface_retire"))


def _to_the_gap(w) -> int:
    """Отказов подряд — до первого срока (первый отказ — шаг старта); ответ — число попыток гашения."""
    for _ in range(OLD_RETRY_FREE - 1):
        w.tick(_WATCH)
    return _retires(w)


def test_a_lasting_retire_refusal_is_repeated_by_the_tick_first_and_then_after_growing_gaps(w):
    _moving(w)
    _admin(w, w.migration.finish)
    _refuse_retire(w)
    before = _retires(w)
    _restarted(w)
    n = _to_the_gap(w)
    assert n - before == OLD_RETRY_FREE, "первые повторы — не каждым тактом"
    w.tick(_WATCH)
    assert _retires(w) == n, "после серии отказов повтор идёт каждым тактом"
    for gap in OLD_RETRY_GAP_S[:2]:
        w.clock.shift(seconds=gap - 1)
        w.tick(_WATCH)
        assert _retires(w) == n, f"повтор раньше срока {gap} с"
        w.clock.shift(seconds=1)
        w.tick(_WATCH)
        n += 1
        assert _retires(w) == n, f"повтор не пришёл по сроку {gap} с"
    assert MAIN in w.peers.old


def test_the_gap_does_not_grow_past_the_last_one(w):
    _moving(w)
    _admin(w, w.migration.finish)
    _refuse_retire(w)
    _restarted(w)
    n = _to_the_gap(w)
    last = OLD_RETRY_GAP_S[-1]
    for _ in range(len(OLD_RETRY_GAP_S) + 2):
        w.clock.shift(seconds=last)
        w.tick(_WATCH)
        n += 1
        assert _retires(w) == n, "срок повтора вырос сверх последнего"


def test_a_lasting_dns_refusal_is_repeated_less_often_and_warned_once(w, caplog):
    _moving(w)
    _admin(w, w.migration.finish)
    w.resolver.reset("moving_promote").answer_with("moving_promote", _refused)
    caplog.clear()
    with caplog.at_level(logging.DEBUG, logger="awgbot.agent.migration"):
        _restarted(w)
        calls = len(w.resolver.calls_of("moving_promote"))
        for _ in range(OLD_RETRY_FREE + 3):
            w.tick(_WATCH)
    assert len(w.resolver.calls_of("moving_promote")) - calls == OLD_RETRY_FREE - 1, \
        "после серии отказов резолвер правится каждым тактом"
    # гашение удаётся с первого раза, и предупреждения о прежнем — только от шага резолвера
    warned = [r for r in caplog.records if r.levelno >= logging.WARNING and r.name == "awgbot.agent.migration"
              and isinstance(r.args, tuple) and r.args[:1] == (MAIN,)]
    assert len(warned) == 1, f"стойкий отказ — предупреждение на каждый повтор: {len(warned)}"
    assert MAIN in w.peers.old, "прежний снят, хотя DNS пользователей не переведён"


def test_a_success_resets_the_series(w, caplog):
    _moving(w)
    _admin(w, w.migration.finish)
    _refuse_retire(w)
    _restarted(w)
    _to_the_gap(w)
    w.peers.api.reset("iface_retire").answer_with("iface_retire", w.peers._retire)
    w.clock.shift(seconds=OLD_RETRY_GAP_S[0])
    w.tick(_WATCH)
    assert w.peers.old == [], "стенд: доводка не прошла"
    # следующий переезд вернул то же имя прежним основным: серия — с нуля, гашение и предупреждение — заново
    w.peers.old.append(MAIN)
    w.migration._c.tail.old = True
    _refuse_retire(w)
    n = _retires(w)
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="awgbot.agent.migration"):
        w.tick(_WATCH)
        w.tick(_WATCH)
    assert _retires(w) == n + 2, "удача не сбросила серию: повтор после первого отказа отложен"
    assert [r for r in caplog.records if isinstance(r.args, tuple) and r.args[:1] == (MAIN,)], \
        "новая серия не сказала об отказе"


def test_a_dns_answer_after_the_gap_finishes_the_old_interface(w):
    _moving(w)
    _admin(w, w.migration.finish)
    w.resolver.reset("moving_promote").answer_with("moving_promote", _refused)
    _restarted(w)
    _to_the_gap(w)
    w.resolver.reset("moving_promote").answer("moving_promote", DNS)
    w.tick(_WATCH)
    assert MAIN in w.peers.old, "повтор раньше срока"
    w.clock.shift(seconds=OLD_RETRY_GAP_S[0])
    w.tick(_WATCH)
    assert w.peers.old == [], "повтор по сроку не довёл прежний интерфейс"


def test_a_retired_one_is_not_retired_again_by_the_repeats_and_once_after_a_restart(w):
    _moving(w)
    _admin(w, w.migration.finish)
    w.resolver.reset("moving_promote").answer_with("moving_promote", _refused)
    before = _retires(w)
    _restarted(w)
    for _ in range(OLD_RETRY_FREE + 2):
        w.clock.shift(seconds=OLD_RETRY_GAP_S[-1])
        w.tick(_WATCH)
    assert _retires(w) - before == 1, "повтор доводки гасит погашенный заново"
    _restarted(w)
    assert _retires(w) - before == 2, "после перезапуска гашение не повторено один раз"
    assert MAIN in w.peers.old
