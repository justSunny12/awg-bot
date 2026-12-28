"""Обход шагов старта и сбор замечаний при запуске (`kernel/starts.py`).

Цена ошибки: шаг, которому нужен сокет агента, идёт до его подъёма (клиент не дождётся привета); упавший
нефатальный шаг останавливает старт; замечания приходят администратору россыпью, не в порядке
выпуска 4.2, или приходит пустое сообщение, когда замечать нечего.
"""
from __future__ import annotations

import json

import pytest

from awgbot.agent.kernel import starts
from awgbot.agent.kernel.wiring import Built, Remark, Sifted, Start
from tests5.kit import EventLog

trace: list[str] = []


def step(name: str, *, after_listen: bool = False, fatal: bool = False, fails: bool = False) -> Start:
    def run() -> None:
        trace.append(name)
        if fails:
            raise RuntimeError("DUMMY")
    return Start(name, run, fatal=fatal, after_listen=after_listen)


def mod(name: str, *steps: Start, remarks: tuple[Remark, ...] | None = None) -> Built[object]:
    return Built(name=name, contract=object, api=object(), starts=steps,
                 remarks=(lambda: remarks) if remarks is not None else None)


@pytest.fixture(autouse=True)
def _clean():
    trace.clear()


def test_steps_go_by_layers_and_declaration_within_their_group():
    modules = [mod("settings", step("settings.load"), step("settings.watch", after_listen=True)),
               mod("notify.eventq", step("notify.eventq.channel")),
               mod("updates", step("updates.hello", after_listen=True), step("updates.marks"))]
    starts.run(modules, after_listen=False)
    assert trace == ["settings.load", "notify.eventq.channel", "updates.marks"]
    starts.run(modules, after_listen=True)
    assert trace[3:] == ["settings.watch", "updates.hello"], "шаги после подъёма сокета не в порядке слоёв"


def test_a_failed_step_is_logged_and_the_next_one_runs():
    modules = [mod("a", step("a.one", fails=True), step("a.two")), mod("b", step("b.one"))]
    starts.run(modules, after_listen=False)
    assert trace == ["a.one", "a.two", "b.one"], "нефатальный отказ остановил старт"


def test_a_fatal_step_stops_the_process():
    modules = [mod("a", step("a.one", fatal=True, fails=True), step("a.two"))]
    with pytest.raises(BaseException):                 # отказ поднимается до входа процесса (или выход)
        starts.run(modules, after_listen=False)
    assert trace == ["a.one"], "после фатального отказа шаги продолжились"


def test_remarks_of_all_modules_go_as_one_event_ordered_by_rank():
    log = EventLog("kernel")
    modules = [mod("health", remarks=(Remark("disk_low", 40, {"free_mb": 512}),)),
               mod("settings"),
               mod("updates", remarks=(Remark("update_pending", 10), Remark("rollback_kept", 70)))]
    assert starts.remarks(modules, log) == 3
    assert log.kinds() == [("evt_health_startup_remarks", "")], "замечания не одним событием"
    lines = log.emitted[0].fields["remarks"]
    assert [(r["code"], r["rank"]) for r in lines] == [("update_pending", 10), ("disk_low", 40), ("rollback_kept", 70)]
    assert json.loads(lines[1]["data"]) == {"free_mb": 512}, "данные к словам замечания потеряны"


def test_no_remarks_no_event():
    log = EventLog("kernel")
    assert starts.remarks([mod("health", remarks=()), mod("settings")], log) == 0
    assert log.emitted == [], "пустое сообщение о замечаниях"


def test_muted_remarks_are_left_out_and_nothing_left_is_no_event():
    seen: list[tuple[tuple[str, ...], bool]] = []

    def sift(keys, whole):
        seen.append((keys, whole))
        return Sifted(frozenset({"silent:awg1"}), "m2")
    log = EventLog("kernel")
    modules = [mod("peers", remarks=(Remark("silent", 1, {}, "awg0"), Remark("silent", 1, {}, "awg1"), Remark("filter_off", 2))),
               Built(name="health", contract=object, api=object(), sift=sift)]
    assert starts.remarks(modules, log) == 1 and log.emitted[0].fields["mark"] == "m2" and len(log.emitted[0].fields["remarks"]) == 1
    assert seen == [(("silent:awg0", "silent:awg1", "filter_off"), True)], "один код о разных — разные ключи"
    quiet = Built(name="health", contract=object, api=object(), sift=lambda keys, whole: Sifted(frozenset()))
    assert starts.remarks([modules[0], quiet], log) == 0 and len(log.emitted) == 1


def test_a_failed_collection_is_not_a_whole_one():
    """Модуль не собрал замечаний — заглушённые его забыть нельзя: они не исправлены, а не прочитаны."""
    def broken():
        raise RuntimeError("DUMMY")
    seen: list[bool] = []

    def sift(keys, whole):
        seen.append(whole)
        return Sifted(frozenset(keys))
    starts.remarks([Built(name="a", contract=object, api=object(), remarks=broken), mod("b", remarks=(Remark("x", 1),)),
                    Built(name="health", contract=object, api=object(), sift=sift)], EventLog("kernel"))
    assert seen == [False]


def test_the_run_names_the_steps_that_failed():
    modules = [mod("a", step("a.one", fails=True), step("a.two"), step("a.three", after_listen=True, fails=True))]
    assert starts.run(modules, after_listen=False) == frozenset({"a.one"})
    assert starts.run(modules, after_listen=True) == frozenset({"a.three"})
