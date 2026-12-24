"""Подсеть прежнего основного (`peers.former`) занята, пока его строка стоит, — и когда его конфига в каталоге AWG
уже нет (погашен, записи на нём ещё не сняты): подготовка следующего переезда её не берёт.

Цена ошибки: окно нового переезда встаёт в подсеть, где ещё живут записи прежнего, — адреса двоятся.
"""
from __future__ import annotations

from awgbot.agent.migration.store import Store
from tests5.kit import refused

OLD = "awg7"                       # имя вне перечня подсетей стенда — подсеть 203.0.113.0/24


def _hide_config(w) -> None:
    heads = w.peers._heads
    w.peers.api.reset("heads").answer_with("heads", lambda: [h for h in heads() if str(h.name) != OLD])


def test_the_subnet_of_the_former_main_is_busy_while_its_row_stands(w):
    w.peers.old.append(OLD)
    _hide_config(w)
    with w.admin_as():
        e = refused(lambda: w.migration.prepare(None, "203.0.113"))
    assert (e.name, e.data.get("why")) == ("failed", "subnet"), "подсеть прежнего взята подготовкой"
    w.peers.old.remove(OLD)
    with w.admin_as():
        got = w.migration.prepare(None, "203.0.113")
    assert got.subnet_prefix == "203.0.113", "стенд: подсеть занята и без прежнего"


def test_a_prepare_mark_on_the_name_of_the_former_main_is_dropped_without_raising_it(w):
    """Имя начатого подъёма совпало с прежним основным, чей конфиг ещё лежит: сверка видит его строку и снимает
    отметку, а не доводит его конфиг как окно переезда."""
    w.peers.old.append(OLD)
    Store(w.kernel).prep_put(OLD)
    with w.admin_as():
        w.migration.prepare(None, "")
    assert OLD not in [c["iface"] for c in w.peers.api.calls_of("iface_define")], "прежний основной поднят окном"
    assert Store(w.kernel).prep()[0] != OLD
