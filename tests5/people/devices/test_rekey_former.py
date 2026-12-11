"""Перевыпуск ключей и перевод у записи на прежнем основном — после переезда, до гашения интерфейса.

На прежнем основном новые пиры не рождаются (`peers.put` отвечает `failed{no_iface}`), а прежний пир с него не
снимается (`peers.drop` там отвечает `False`): порт `Peering` стенда отвечает так же. Среди интерфейсов, где живут
записи устройств (`Peering.lanes`), прежнего основного нет — перевыпуск отвечает `failed{no_iface}` до первого
вызова порта, и ничего не меняется: ни у одиночной записи, ни у пары «исходная на прежнем, двойник на новом» с
какой бы записи пары ни начать. Перевод — так же, когда он перевыпускает ключи (устройство у держателя); без
перевыпуска перевод идёт как обычно.

Цена ошибки: перевыпуск, начатый с двойника, менял бы его ключи и падал на исходной — отказ `peers` не отказ хоста,
возврат его не ловит, и половина пары оставалась бы с новыми ключами при ответе «не вышло»; а запись новых ключей в
базу до отказа оставила бы устройство с ключами, которых нет ни в одном конфиге.
"""
from __future__ import annotations

import copy
import dataclasses

import pytest

from awgbot.agent.devices.model import Lane
from awgbot.proto.errors import ApiError

from ._make import MAIN, NEXT


def _promote(w, records: int) -> None:
    """Основным стал `NEXT`; прежний основной из интерфейсов записей ушёл. Его пиры отвечают как у `peers`."""
    w.wires.window()
    assert w.devices.iface_promoted(MAIN, NEXT) == records
    w.wires.lanes = [Lane(name=NEXT)]                    # так полосы видит `peers` после переезда
    port = w.wires.port
    port.reset("drop").answer_with("drop", lambda iface, pub: w.wires._drop(iface, pub) if iface != MAIN else False)
    port.reset("put").answer_with("put", _put_or_no_iface(w))


def _put_or_no_iface(w):
    def put(iface, pub, psk, address):
        if iface == MAIN:
            raise ApiError("failed", {"why": "no_iface", "iface": MAIN})
        return w.wires._put(iface, pub, psk, address)
    return put


def _former(w, *, held: bool = False):
    """Одиночная запись профиля `A`, оставшаяся на прежнем основном."""
    d = w.dev(w.user(700, "A"))
    if held:
        w.hand(d, 700, 800)
    _promote(w, 1)
    assert w.devices.get(d).iface == MAIN
    return d


def _pair(w, *, held: bool = False):
    """Пара: исходная на прежнем основном, двойник на новом (после повышения окна, до гашения прежнего)."""
    d = w.dev(w.user(700, "A"))
    if held:
        w.hand(d, 700, 800)
    w.wires.window()
    w.window.open()
    twin = w.devices.twin_add(d, NEXT)
    _promote(w, 2)
    assert [(x.id, x.iface) for x in w.devices.pair(d)] == [(d, MAIN), (twin, NEXT)]
    return d, twin


class _Seen:
    """Что видно по договору до вызова: записи, ключи, конфиги и вызовы порта `Peering`."""

    def __init__(self, w, ids) -> None:
        self.devices = {d: w.devices.get(d) for d in ids}
        self.secrets = {d: w.devices.secret(d) for d in ids}
        self.peers = copy.deepcopy(w.wires.peers)
        self.calls = {op: len(w.wires.port.calls_of(op)) for op in ("put", "drop")}

    def new_calls(self, w, op: str) -> list:
        return list(w.wires.port.calls_of(op))[self.calls[op]:]


def _refused_untouched(w, seen: _Seen, call) -> None:
    with pytest.raises(ApiError) as e:
        call()
    assert (e.value.name, e.value.data) == ("failed", {"why": "no_iface", "iface": MAIN}), e.value
    for d in seen.devices:
        assert w.devices.get(d) == seen.devices[d], "запись изменилась при отказе"
        assert w.devices.secret(d) == seen.secrets[d], "у записи новые ключи при отказе"
    assert w.wires.peers == seen.peers
    assert seen.new_calls(w, "put") == [] and seen.new_calls(w, "drop") == [], "отказ — после вызовов порта"


def test_rekey_of_a_record_on_the_former_main_refuses_no_iface_and_changes_nothing(w):
    d = _former(w)
    _refused_untouched(w, _Seen(w, [d]), lambda: w.devices.rekey(d))


@pytest.mark.parametrize("by", ["original", "twin"])
def test_rekey_of_a_pair_half_on_the_former_main_refuses_no_iface_and_changes_neither(w, by):
    d, twin = _pair(w)
    target = d if by == "original" else twin
    _refused_untouched(w, _Seen(w, [d, twin]), lambda: w.devices.rekey(target))


def test_a_move_that_rekeys_a_record_on_the_former_main_refuses_no_iface_and_changes_nothing(w):
    c = w.user(702, "C")
    d = _former(w, held=True)
    seen = _Seen(w, [d])
    assert seen.devices[d].holder is not None
    _refused_untouched(w, seen, lambda: w.devices.move(d, c))


@pytest.mark.parametrize("by", ["original", "twin"])
def test_a_move_that_rekeys_a_pair_half_on_the_former_main_refuses_no_iface_and_changes_neither(w, by):
    c = w.user(702, "C")
    d, twin = _pair(w, held=True)
    seen = _Seen(w, [d, twin])
    assert seen.devices[d].holder is not None
    target = d if by == "original" else twin
    _refused_untouched(w, seen, lambda: w.devices.move(target, c))


def test_a_move_without_rekey_of_a_record_on_the_former_main_goes_without_the_host(w):
    c = w.user(702, "C")
    d = _former(w)
    seen = _Seen(w, [d])
    moved = w.devices.move(d, c)
    assert (moved.rekeyed, moved.device.profile, moved.device.iface) == (False, c, MAIN)
    assert w.devices.secret(d) == dataclasses.replace(seen.secrets[d], profile=c), "ключи сменились без перевыпуска"
    assert w.wires.peers == seen.peers
    assert seen.new_calls(w, "put") == [] and seen.new_calls(w, "drop") == []
