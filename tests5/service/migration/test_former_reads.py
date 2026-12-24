"""Подсеть прежнего основного (`peers.former`) занята, пока его строка стоит, — и когда его конфига в каталоге AWG
уже нет (погашен, записи на нём ещё не сняты): подготовка следующего переезда её не берёт.

Цена ошибки: окно нового переезда встаёт в подсеть, где ещё живут записи прежнего, — адреса двоятся.
"""
from __future__ import annotations

from awgbot.agent.migration.store import Store
from awgbot.agent.peers.model import Iface
from awgbot.proto.types import Net4
from tests5.kit import refused

OLD = "awg7"                       # имя вне перечня подсетей стенда
OLD_NET = "10.77.7"                # подсеть прежнего — частная: публичную подготовка отвергла бы и без него


def _hide_config(w) -> None:
    heads = w.peers._heads
    w.peers.api.reset("heads").answer_with("heads", lambda: [h for h in heads() if str(h.name) != OLD])


def _former_private(w) -> None:
    old = Iface(name=OLD, role="old", subnet=Net4(f"{OLD_NET}.0/24"), port=None, declared=None)  # type: ignore[arg-type]
    w.peers.api.reset("former").answer_with("former", lambda: [old] if OLD in w.peers.old else [])


def test_the_subnet_of_the_former_main_is_busy_while_its_row_stands(w):
    w.peers.old.append(OLD)
    _hide_config(w)
    _former_private(w)
    with w.admin_as():
        e = refused(lambda: w.migration.prepare(None, OLD_NET))
    assert (e.name, e.data.get("why")) == ("failed", "subnet"), "подсеть прежнего взята подготовкой"
    w.peers.old.remove(OLD)
    with w.admin_as():
        got = w.migration.prepare(None, OLD_NET)
    assert got.subnet_prefix == OLD_NET, "стенд: подсеть занята и без прежнего"


def test_a_prepare_mark_on_the_name_of_the_former_main_is_dropped_without_raising_it(w):
    """Имя начатого подъёма совпало с прежним основным, чей конфиг ещё лежит: сверка видит его строку и снимает
    отметку, а не доводит его конфиг как окно переезда."""
    w.peers.old.append(OLD)
    Store(w.kernel).prep_put(OLD)
    with w.admin_as():
        w.migration.prepare(None, "")
    assert OLD not in [c["iface"] for c in w.peers.api.calls_of("iface_define")], "прежний основной поднят окном"
    assert Store(w.kernel).prep()[0] != OLD
