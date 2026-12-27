"""Учёт трафика через шлюзы: таблица учёта службы хоста, дельта по поколению, отказ чтения — не «нет».

Цена ошибки: таблица, пересозданная с нуля, даёт отрицательный или двойной прирост; отказ чтения таблицы,
принятый за «счётчиков нет», обнуляет базы и ставит таблицу вслепую поверх живой; строки трафика через
шлюзы показываются, когда доступ выключен, или прячутся, хотя в месяце такой трафик был.
"""
from __future__ import annotations

import pytest

from awgbot.agent.health.model import Boot
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.traffic.model import delta
from awgbot.core.fw.model import AcctImage
from awgbot.proto.errors import HostRefusal

from ..blocks._make import BOOT_AT


@pytest.mark.parametrize("prev_gen, gen, prev, cur, want", [
    ("g1", "g1", 100, 160, 60),                          # то же поколение — разница
    ("g1", "g1", 160, 100, 100),                         # то же поколение, показание упало (обнулён) — всё текущее
    ("g1", "g2", 500, 70, 70),                           # таблица пересоздана — всё текущее
    ("g1", "g1", None, 70, 70),                          # прежнего показания нет — всё текущее
    ("", "g1", None, 70, 0),                             # первое чтение таблицы — только база
    ("", "g1", None, 0, 0),
])
def test_the_delta_rule(prev_gen, gen, prev, cur, want):
    assert delta(prev_gen, gen, prev, cur) == want


def _image(handle: int, counters: dict[str, int], addrs: dict[str, str]) -> AcctImage:
    return AcctImage(handle=handle, rules=4, counters=counters, up={a: f"{n}_up" for a, n in addrs.items()},
                     dn={a: f"{n}_dn" for a, n in addrs.items()})


def test_without_links_there_is_no_accounting_and_nothing_to_show(w):
    p = w.user(700)
    w.dev(p)
    w.poll()
    shown = w.traffic.rf_state()
    assert (shown.enabled, shown.fault) == (False, None)
    assert [(m.rf_month.rx, m.rf_month.tx) for m in w.traffic.months()] == [(0, 0)]


def test_with_links_the_composition_is_put_after_the_poll(w):
    w.links.links = ["awglink"]
    p = w.user(700)
    d = w.dev(p)
    w.poll()
    puts = w.acct.calls_of("fw.acct_put")
    assert puts, "состав учёта не поставлен"
    last = puts[-1]
    assert tuple(last["links"]) == ("awglink",)
    addr = str(w.devices.get(d).address)
    assert (d, addr) in {(x.id, str(x.addr)) for x in last["devices"]}, "устройство не в составе учёта"


def test_an_unread_table_is_a_fault_not_zero_and_is_not_set_blindly(w):
    w.links.links = ["awglink"]
    p = w.user(700)
    w.dev(p)
    w.acct.reset("fw.acct_get").refuse("fw.acct_get", "failed", why="exit", detail="DUMMY")
    puts = len(w.acct.calls_of("fw.acct_put"))
    w.poll()                                              # такт не срывается
    fault = w.traffic.rf_state().fault
    assert fault is not None and fault.code == "read", "отказ чтения таблицы не назван"
    assert len(w.acct.calls_of("fw.acct_put")) == puts, "таблица поставлена вслепую после отказа чтения"


def test_rf_counters_go_into_the_device_month_by_generation(w):
    w.links.links = ["awglink"]
    p = w.user(700)
    d = w.dev(p)
    addr = str(w.devices.get(d).address)
    name = f"d{d}"
    w.acct.reset("fw.acct_get").answer("fw.acct_get", _image(1, {f"{name}_up": 100, f"{name}_dn": 50}, {addr: name}))
    w.poll()
    rf = w.traffic.of_device(d).rf_month
    assert (rf.rx, rf.tx) == (0, 0), "первое чтение таблицы посчитано в месяц, а не положено базой"
    w.acct.reset("fw.acct_get").answer("fw.acct_get", _image(1, {f"{name}_up": 150, f"{name}_dn": 70}, {addr: name}))
    w.poll()
    rf = w.traffic.of_device(d).rf_month
    assert (rf.rx, rf.tx) == (50, 20), "счётчик ↑ устройства — не rx, ↓ — не tx"
    w.acct.reset("fw.acct_get").answer("fw.acct_get", _image(2, {f"{name}_up": 30, f"{name}_dn": 0}, {addr: name}))
    w.poll()
    rf = w.traffic.of_device(d).rf_month
    assert (rf.rx, rf.tx) == (80, 20), "пересозданная таблица посчитана разницей с прежним поколением"
    assert [(m.profile, m.rf_month.rx, m.rf_month.tx) for m in w.traffic.months()] == [(p, 80, 20)]
    total = w.traffic.month_total()
    assert (total.rf_devices.rx, total.rf_devices.tx) == (80, 20), "трафик через шлюзы не дошёл до итога месяца"
    assert w.traffic.rf_state().enabled is True


def test_an_unread_boot_skips_the_accounting_tick_and_adds_nothing(w):
    """Номер загрузки хоста не прочитан при живой таблице учёта: поколение таблицы не назвать — такт учёта
    пропускается, показания в месяц не ложатся ни в этот такт, ни когда номер вернётся."""
    w.links.links = ["awglink"]
    d = w.dev(w.user(700))
    addr = str(w.devices.get(d).address)
    name = f"d{d}"
    w.acct.reset("fw.acct_get").answer("fw.acct_get", _image(1, {f"{name}_up": 100, f"{name}_dn": 50}, {addr: name}))
    w.poll()
    w.acct.reset("fw.acct_get").answer("fw.acct_get", _image(1, {f"{name}_up": 150, f"{name}_dn": 70}, {addr: name}))
    w.poll()
    answer = w.health.api.reset("boot")
    answer.raises("boot", HostRefused(HostRefusal(op="host.boot", code="failed", why="read", detail="DUMMY")))
    w.acct.reset("fw.acct_get").answer("fw.acct_get", _image(1, {f"{name}_up": 190, f"{name}_dn": 75}, {addr: name}))
    w.poll()
    rf = w.traffic.of_device(d).rf_month
    assert (rf.rx, rf.tx) == (50, 20), "при непрочитанной загрузке хоста в месяц легло всё показание счётчика"
    w.health.api.reset("boot").answer_with("boot", lambda: Boot(id=f"boot-{w.health.n}", at=BOOT_AT))
    w.poll()
    rf = w.traffic.of_device(d).rf_month
    assert (rf.rx, rf.tx) == (90, 25), "после возврата номера загрузки прирост посчитан не разницей с базой"
