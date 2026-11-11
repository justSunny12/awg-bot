"""Модуль сверки пиров агента: пиры ядра против устройств базы и блокировки
ядра против причин в базе.

Пир пропал — запись убирается только на пороге пропаж подряд; интерфейс с
непрочитанным конфигом — «не знаю», а не «пиров нет»; чужой пир встаёт на
служебный профиль; пропавшие разбираются раньше чужих; в следовании за
вторым сервером ничего не убирается и не заводится, а блокировки — его.

Цена ошибки: сверка, прочитавшая один конфиг на два интерфейса, через порог
сама удаляет всех, кто живёт на соседнем, — молча и необратимо; чужие раньше
пропавших — заведение упирается в адрес уходящей записи, и сверка встаёт
колом насовсем; блокировка, оставленная без пира, закрывает будущего
владельца адреса; ядро, которое не ответило и принято за «блокировок нет»,
— сверка с `prune` снимает их у всех.
"""
from __future__ import annotations

import pytest

from awgbot.agent.devices.model import Removed
from awgbot.agent.peers.model import Swept, Unknown
from awgbot.proto.types import Addr4
from tests.peersstand import MAIN_IF, MIGRATION_IF, THRESHOLD, PeersStand, key, wire

pytestmark = pytest.mark.unit

A, B, C = Addr4("10.8.1.4"), Addr4("10.8.1.5"), Addr4("10.8.1.6")
T = Addr4("10.9.1.4")


def _sweeps(stand: PeersStand, n: int) -> list[Swept]:
    peers = stand.peers()
    return [peers.sweep() for _ in range(n)]


# ── пиры: пропавшие ─────────────────────────────────────────────────────────

def test_a_peer_in_place_resets_its_miss_count_and_stays():
    stand = PeersStand(wires=[wire(1, A)], views={MAIN_IF: {key(1): A}}, misses={1: 1})
    assert _sweeps(stand, 1) == [Swept(gone=[], unknown=[], unread=[])]
    assert stand.did("reset") == [1] and stand.did("bump") == [] and stand.misses[1] == 0


def test_a_missing_peer_is_removed_only_on_the_threshold():
    stand = PeersStand(wires=[wire(1, A)], views={MAIN_IF: {}}, holders={1: 70})
    swept = _sweeps(stand, THRESHOLD)
    assert [s.gone for s in swept[:-1]] == [[]] * (THRESHOLD - 1)
    assert swept[-1].gone == [Removed(device=1, name="Устройство 1", profile=50, holder=70)]
    assert stand.did("bump") == [1] * THRESHOLD and stand.did("lost") == [1]


def test_the_block_of_a_removed_device_is_lifted_and_a_refusal_does_not_stop_the_removal():
    stand = PeersStand(wires=[wire(1, A, blocked=True), wire(2, B)], views={MAIN_IF: {}},
                       refuse={("open", A)}, misses={1: THRESHOLD - 1, 2: THRESHOLD - 1})
    [swept] = _sweeps(stand, 1)
    assert [g.device for g in swept.gone] == [1, 2]
    assert stand.did("open") == [A], "блокировка снимается только у заблокированного"
    names = [n for n, _ in stand.calls]
    assert names.index("open") < names.index("lost")


# ── пиры: интерфейсы ────────────────────────────────────────────────────────

def test_an_unread_interface_is_skipped_whole_and_named():
    stand = PeersStand(wires=[wire(1, A), wire(2, T, MIGRATION_IF)], names=[MAIN_IF, MIGRATION_IF],
                       views={MAIN_IF: {}}, misses={2: 1})
    swept = _sweeps(stand, THRESHOLD + 1)
    assert all(s.unread == [MIGRATION_IF] for s in swept)
    assert 2 not in stand.did("bump") + stand.did("reset") and stand.misses[2] == 1, \
        "по нечитаемому конфигу счёт пропаж не идёт и не сбрасывается"
    assert [g.device for s in swept for g in s.gone] == [1], "соседний интерфейс разобран как обычно"


def test_each_device_is_judged_by_its_own_interface():
    stand = PeersStand(wires=[wire(1, A), wire(2, T, MIGRATION_IF)], names=[MAIN_IF, MIGRATION_IF],
                       views={MAIN_IF: {key(1): A}, MIGRATION_IF: {key(2): T}})
    swept = _sweeps(stand, THRESHOLD + 1)
    assert all(s == Swept(gone=[], unknown=[], unread=[]) for s in swept)
    assert stand.did("bump") == []


# ── пиры: чужие ─────────────────────────────────────────────────────────────

def test_a_foreign_peer_goes_to_quarantine_with_its_interface_and_the_server_psk():
    stand = PeersStand(names=[MAIN_IF, MIGRATION_IF], views={MAIN_IF: {}, MIGRATION_IF: {key(9): T}})
    [swept] = _sweeps(stand, 1)
    assert stand.did("quarantine") == [(key(9), "DUMMY-PSK", T, MIGRATION_IF)]
    assert swept.unknown == [Unknown(device=101, address=T, iface=MIGRATION_IF)]


def test_a_foreign_peer_without_server_parameters_is_quarantined_with_an_empty_psk():
    stand = PeersStand(views={MAIN_IF: {key(9): A}}, psk_value=None)
    _sweeps(stand, 1)
    assert stand.did("quarantine") == [(key(9), "", A, MAIN_IF)]


def test_a_foreign_peer_on_a_busy_address_waits_for_the_next_sweep():
    stand = PeersStand(views={MAIN_IF: {key(9): A, key(8): B}}, busy={A})
    [swept] = _sweeps(stand, 1)
    assert [u.address for u in swept.unknown] == [B], "занятый адрес пропускает только свой пир"


def test_the_missing_are_handled_before_the_foreign():
    """Сторонний инструмент выдал новому пиру освободившийся адрес уходящей
    записи: та же сверка, что убирает запись, заводит и новый пир."""
    stand = PeersStand(wires=[wire(1, A)], views={MAIN_IF: {key(9): A}}, misses={1: THRESHOLD - 1})
    [swept] = _sweeps(stand, 1)
    assert [g.device for g in swept.gone] == [1] and [u.address for u in swept.unknown] == [A]
    names = [n for n, _ in stand.calls]
    assert names.index("lost") < names.index("quarantine")


# ── пиры: следование ────────────────────────────────────────────────────────

def test_while_following_the_sweep_removes_and_adds_nothing():
    stand = PeersStand(wires=[wire(1, A)], views={MAIN_IF: {key(9): B}}, misses={1: THRESHOLD - 1},
                       following=True)
    assert _sweeps(stand, 2) == [Swept(gone=[], unknown=[], unread=[])] * 2
    assert {n for n, _ in stand.calls} == {"following"}


# ── блокировки ───────────────────────────────────────────────────────────────

def test_every_blocked_address_is_closed_and_the_count_says_how_many():
    stand = PeersStand(wires=[wire(1, A, blocked=True), wire(2, B, blocked=True), wire(3, C)], present={A})
    assert stand.peers().blocks_sync() == 1
    assert stand.did("close") == [B] and stand.did("open") == []


@pytest.mark.parametrize("prune, opened", [(False, []), (True, [B])])
def test_prune_lifts_a_block_of_a_device_without_reasons(prune, opened):
    stand = PeersStand(wires=[wire(1, A, blocked=True), wire(2, B), wire(3, C, gateway=True)],
                       present={A, B, C, Addr4("10.8.1.200")})
    assert stand.peers().blocks_sync(prune) == len(opened)
    assert stand.did("open") == opened, "шлюз и адреса не из базы не трогаются"


def test_a_core_that_did_not_answer_only_closes():
    stand = PeersStand(wires=[wire(1, A, blocked=True), wire(2, B)], present=None, counts=None)
    assert stand.peers().blocks_sync(True) == 1
    assert stand.did("close") == [A] and stand.did("open") == []


def test_duplicates_are_reduced_to_one():
    stand = PeersStand(wires=[wire(1, A, blocked=True)], present={A}, counts={A: 3})
    assert stand.peers().blocks_sync() == 1
    assert [(n, a) for n, a in stand.calls if n in ("open", "close")] == [("open", A), ("close", A)]


def test_a_refused_close_is_not_counted():
    stand = PeersStand(wires=[wire(1, A, blocked=True), wire(2, B, blocked=True)], refuse={("close", A)})
    assert stand.peers().blocks_sync() == 1
    assert stand.did("close") == [A, B]


def test_while_following_the_blocks_are_the_holder_s_not_the_base_s():
    stand = PeersStand(wires=[wire(1, A, blocked=True), wire(2, B)], present={A}, held=[B])
    assert stand.peers().blocks_sync(True) == 2
    assert stand.did("close") == [B] and stand.did("open") == [A]
