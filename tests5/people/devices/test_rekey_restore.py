"""Возврат прежних ключей, когда перевод или перевыпуск сорвался уже после смены ключей.

Перевод устройства, бывшего у держателя, перевыпускает ключи до своей транзакции: хост ею не откатывается.
Сорвался перевод после перевыпуска — запись и пир у службы хоста возвращаются на прежние ключи; сорвался
второй пир пары при перевыпуске — прежние ключи возвращаются и первому.

Цена ошибки: у человека в конфиге прежний закрытый ключ, а у записи и у пира на хосте — новый, которого нет
ни у кого: устройство молча теряет связь после сбоя, о котором человек и не знает, — перевода ведь не было.
Отказ самого возврата не должен подменять исходный отказ и оставлять запись на новых ключах: запись
остаётся с прежними, расхождение с хостом увидит сверка пиров.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.proto.errors import ApiError, HostRefusal

from ..users._make import why
from ._make import MAIN, NEXT


def _held(w, *, window=False):
    """Устройство профиля A у держателя; профиль C с одним местом, уже занятым."""
    if window:
        w.wires.window()
        w.window.open()
    a, c = w.user(700, "A"), w.user(702, "C", limit=1)
    w.dev(c)
    d = w.dev(a)
    w.hand(d, 700, 800)
    return a, c, d


def _keys(w, d):
    """Ключи всех записей пары устройства — как их выдаст сборка конфига."""
    return {x.id: (s.public_key, s.private_key, s.preshared_key, s.address)
            for x in w.devices.pair(d) for s in [w.devices.secret(x.id)]}


def _peers(w):
    return {MAIN: dict(w.wires.peers[MAIN]), NEXT: dict(w.wires.peers[NEXT])}


def _refuse_nth(w, op, n):
    """Вызов `op` номер `n` (с единицы, считая от этой минуты) отказывает, как служба хоста; прочие идут как прежде."""
    real = {"put": w.wires._put, "drop": w.wires._drop}[op]
    seen = [0]

    def once(**kw):
        seen[0] += 1
        if seen[0] == n:
            raise HostRefused(HostRefusal(op=f"peers.{op}", code="failed", why="exit", detail="DUMMY"))
        return real(**kw)
    w.wires.port.reset(op).answer_with(op, once)


def _new_keys_were_put(w, before, puts_from):
    """Перевыпуск и правда был: службе хоста ставили пир с ключом, которого у записей прежде не было."""
    old = {k[0] for k in before.values()}
    return any(str(c["pub"]) not in old for c in w.wires.port.calls_of("put")[puts_from:])


@pytest.mark.parametrize("window", [False, True], ids=["record", "pair"])
def test_a_move_that_fails_after_the_rekey_puts_the_old_keys_back_in_the_record_and_on_the_host(w, window):
    """Перевод третьему профилю срывается шагом места (`limit_raise`) уже в транзакции перевода — после
    перевыпуска. Каждая запись пары — с прежними ключами, пиры службы хоста — ровно прежние, устройство
    у прежнего владельца и держателя: конфиг человека снова связывается."""
    a, c, d = _held(w, window=window)
    before, peers, holder = _keys(w, d), _peers(w), w.devices.get(d).holder
    puts = len(w.wires.port.calls_of("put"))
    w.ports["devices.users"].broken.add("limit_raise")
    with pytest.raises(ApiError) as e:
        w.devices.move(d, c, add_slot=True)
    assert why(e) == ("unavailable", "DUMMY"), "наверх ушёл не отказ шага места"
    assert _new_keys_were_put(w, before, puts), "перевод сорвался до перевыпуска — сценарий не тот"
    assert _keys(w, d) == before, "перевод не удался, а запись осталась на новых ключах"
    assert _peers(w) == peers, "у службы хоста не прежние пиры устройства"
    dev = w.devices.get(d)
    assert (dev.profile, dev.holder) == (a, holder), "непереведённое устройство сменило владельца или держателя"


@pytest.mark.parametrize("op", ["put", "drop"])
def test_a_refused_return_of_the_old_peer_keeps_the_record_on_the_old_keys_and_the_first_refusal(w, op, caplog):
    """Перевод срывается после перевыпуска, а служба хоста отказывает и в возврате прежнего пира (снять новый
    или поставить прежний). Обещание возврата: запись всё равно на прежних ключах, строка журнала с номером
    устройства, наверх — исходный отказ перевода, а не отказ возврата."""
    _, c, d = _held(w)
    before = _keys(w, d)
    w.ports["devices.users"].broken.add("limit_raise")
    _refuse_nth(w, op, 2)                                 # первый — перевыпуска, второй — возврата
    with caplog.at_level(logging.WARNING, logger="awgbot.agent"), pytest.raises(ApiError) as e:
        w.devices.move(d, c, add_slot=True)
    assert why(e) == ("unavailable", "DUMMY"), "отказ возврата подменил исходный отказ перевода"
    assert _keys(w, d) == before, "возврат пира не удался — и запись осталась на новых ключах"
    said = [r for r in caplog.records if r.name == "awgbot.agent" and r.levelno == logging.WARNING
            and r.args and r.args[0] == d]
    assert len(said) == 1, "о невернувшемся пире устройства в журнале не одна строка"


def test_a_refused_second_peer_of_the_pair_gives_the_old_keys_back_to_the_first(w):
    """Перевыпуск пары в окне переезда: новый пир первой записи встал, второй служба хоста не приняла. Обе
    записи и пиры на обоих интерфейсах — прежние, наверх — отказ службы хоста."""
    w.wires.window()
    w.window.open()
    d = w.dev(w.user(700))
    before, peers = _keys(w, d), _peers(w)
    assert len(before) == 2, "в окне переезда устройство не парой"
    _refuse_nth(w, "put", 2)
    with pytest.raises(HostRefused):
        w.devices.rekey(d)
    assert _keys(w, d) == before, "вторая запись не встала, а первая осталась на новых ключах"
    assert _peers(w) == peers, "у службы хоста не прежние пиры пары"
