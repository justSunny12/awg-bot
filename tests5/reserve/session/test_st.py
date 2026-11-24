"""Слово `st`: сборка из частей `StParts` одной функцией, «по смене любой части и первым словом сессии», «сказать
заново» (`st_changed`) ровно один раз на смену, приём `st` второй стороны (`peer_st`, событие автомату `session`)."""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.zone.model import Shortage
from awgbot.agent.wire.pair.st import StExposed, StPkg, StRfp

from ._make import ADMIN, OWN, VERSION, about, moves, peer_st, wait


def _sts(got: list) -> list:
    return [g for g in got if g.kind == "st"]


def test_the_first_st_is_assembled_from_the_parts(inviter):
    """Цена ошибки: вторая сторона судит о готовности, памяти зоны, РФ-доступе и ключах по не тем полям — переезд
    идёт туда, где пользователям не хватит места, или не идёт вовсе."""
    p = inviter.parts
    inviter.set(p, "about", about(name="Alpha", online=9, mem_free=777, gw=False, tg_path=True, admin_opened=True))
    inviter.set(p, "moves", moves(out="away", inn="idle", ep="0123456789abcdef", healthy=False, can_return=False))
    inviter.set(p, "pkg", StPkg(gen=4, fp="ab" * 32))
    inviter.set(p, "rfp", StRfp(offer=False, why="no_gw", use=""))
    inviter.set(p, "exposed", StExposed(share=2))
    inviter.set(p, "zone", Shortage(why="memory", need_mb=600, free_mb=300))
    inviter.run()
    _, _, mine = inviter.open()
    st = mine.word
    assert (st.name, st.online, st.mem_free, st.gw, st.tg_path, st.admin_opened) == ("Alpha", 9, 777, False, True, True)
    assert st.host == OWN and st.admin == ADMIN and st.ready is True and st.gen == 2 and st.ports == (51820,)
    assert (st.out, st.inn, st.ep, st.healthy, st.can_return) == ("away", "idle", "0123456789abcdef", False, False)
    assert st.pkg == StPkg(gen=4, fp="ab" * 32)
    assert st.rfp == StRfp(offer=False, why="no_gw", use="")
    assert st.exposed == StExposed(share=2)
    assert (st.zone, st.zone_need, st.zone_free) == ("memory", 600, 300), "нехватка зоны не легла в st кодом"
    assert st.version == VERSION, "выпуск в st не свой"
    assert st.jrn is None and st.quo is None


def test_a_missing_shortage_leaves_the_zone_fields_empty(inviter):
    """Цена ошибки: «не хватает памяти» без причины — вторая сторона считает зону неготовой навсегда."""
    inviter.run()
    _, _, mine = inviter.open()
    assert (mine.word.zone, mine.word.zone_need, mine.word.zone_free) == (None, None, None)


def test_unchanged_parts_say_no_st_again(inviter):
    """Цена ошибки: `st` каждые 5 секунд — лишний трафик пары и перерисовка всех строк автоматов второй стороны."""
    inviter.run()
    peer, side, _ = inviter.open()
    for _ in range(6):
        inviter.live_tick(5, grow=True)
    assert _sts(inviter.drain(peer, side)) == [], "st повторился без смены частей"


def test_a_changed_part_says_st_once_on_the_next_tick(inviter):
    """Цена ошибки: вторая сторона не узнаёт, что здесь выключили «Готов быть резервом» или кончилась память, —
    переезд идёт по устаревшему `st`."""
    inviter.run()
    peer, side, _ = inviter.open()
    inviter.set(inviter.parts, "about", about(ready=False))
    inviter.live_tick(5, grow=True)
    inviter.live_tick(5, grow=True)
    inviter.live_tick(5, grow=True)
    sts = _sts(inviter.drain(peer, side))
    assert len(sts) == 1, f"смена части сказана {len(sts)} раз"
    assert sts[0].word.ready is False


def test_st_changed_says_st_again_exactly_once(inviter):
    """Цена ошибки: смена согласия РФ-доступа или отметок ключей (не видная по частям) не доходит до второй стороны —
    либо, наоборот, `st` уходит на каждом такте."""
    inviter.run()
    peer, side, _ = inviter.open()
    inviter.session.st_changed()
    inviter.live_tick(5, grow=True)
    inviter.live_tick(5, grow=True)
    assert len(_sts(inviter.drain(peer, side))) == 1


def test_two_st_changed_before_one_tick_are_one_st(inviter):
    """Цена ошибки: каждая отметка подпакета даёт своё `st` — пачка одинаковых слов на одну смену."""
    inviter.run()
    peer, side, _ = inviter.open()
    inviter.session.st_changed()
    inviter.session.st_changed()
    inviter.live_tick(5, grow=True)
    assert len(_sts(inviter.drain(peer, side))) == 1


def test_a_new_session_starts_with_st_again(acceptor):
    """Цена ошибки: после обрыва сессии вторая сторона не получает `st` до первой смены частей — её автоматы живут
    устаревшим `st` часами (отпечаток сказанного — память сессии)."""
    acceptor.run()
    peer, side, _ = acceptor.open()
    peer.close()
    assert wait(lambda: acceptor.view().up is False)
    acceptor.redial(2)                                   # шаг переподключения истёк
    _, _, mine = acceptor.open()
    assert mine.kind == "st", "новая сессия началась не с st"


def test_the_peer_st_is_kept_and_reaches_its_route_once(acceptor):
    """Цена ошибки: подпакеты (`package`, `rfpeer`, `zone`, `take`) не видят, что сказала вторая сторона."""
    acceptor.run()
    st = peer_st(online=5, ready=False)
    acceptor.open(st=st)
    assert acceptor.session.peer_st() == st
    view = acceptor.view()
    assert view.peer_st == st and view.peer_st_at is not None
    assert wait(lambda: acceptor.routes["st"].calls == [st]), "st второй стороны не дошёл до приёмника один раз"


def test_a_later_peer_st_replaces_the_former(inviter):
    """Цена ошибки: решения второй стороны («не готова», «уехали») остаются невидимыми после первого `st`."""
    inviter.run()
    peer, side, _ = inviter.open(st=peer_st(ready=True))
    later = peer_st(ready=False, online=11)
    peer.send(side.word(later))
    assert wait(lambda: inviter.session.peer_st() == later), "новое st второй стороны не заменило прежнее"


def test_no_peer_st_before_the_peer_spoke(inviter):
    """Цена ошибки: «вторая сторона готова» по пустому месту — переезд к серверу, который ещё ничего не сказал."""
    assert inviter.session.peer_st() is None
    assert inviter.view().peer_st is None


def test_the_peer_st_survives_a_restart(inviter):
    """Цена ошибки: после перезапуска агента сервер забывает, где пользователи второй стороны, — автомат приёма
    начинает с пустого места."""
    inviter.run()
    st = peer_st(online=4)
    inviter.open(st=st)
    inviter.halt()
    inviter.rebuild()
    assert inviter.session.peer_st() == st, "последнее st второй стороны не пережило перезапуск"
    assert inviter.session.alive() is False
    assert inviter.view().up is False, "после старта строка session осталась «up» (шаг start:session_reset)"


def test_st_is_not_said_without_a_session(inviter):
    """Цена ошибки: `st` копится без сессии и уходит пачкой в новую."""
    inviter.run()
    inviter.session.st_changed()
    inviter.live_tick(5, grow=True)
    peer, side, mine = inviter.open()
    assert mine.kind == "st"
    assert _sts(inviter.drain(peer, side)) == [], "st, сказанный без сессии, ушёл в новую вторым"


@pytest.mark.parametrize("role", ["inviter", "acceptor"])
def test_the_route_of_st_reads_the_new_projection_at_the_moment_of_the_call(request, role):
    """Цена ошибки: приёмник `st` (сопряжение считает направления по проекции) видит прежнее `st` второй стороны —
    решение принимается по слову, которого уже нет, и не пересчитывается до следующего `st`."""
    rig = request.getfixturevalue(role)
    seen: list = []
    rig.routes["st"].hook = lambda word: seen.append((word, rig.view().peer_st, rig.session.peer_st(),
                                                      rig.view().peer_st_at is not None))
    rig.run()
    first = peer_st(online=1)
    peer, side, _ = rig.open(st=first)                   # первое `st` сессии: у клиента и у слушателя — свой путь
    assert wait(lambda: len(seen) == 1), "первое st не дошло до приёмника"
    later = peer_st(ready=False, online=11)
    peer.send(side.word(later))
    assert wait(lambda: len(seen) == 2), "следующее st не дошло до приёмника"
    assert seen == [(first, first, first, True), (later, later, later, True)], "приёмник позван до записи st в строку"
