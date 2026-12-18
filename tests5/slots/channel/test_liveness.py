"""Живость канала (`Channel`, `channel`, `channels`, `channel_alive`, `link_state`; такт
`slots.liveness`): на связи ли шлюз, когда был, каким выпуском; что меняется, когда шлюз замолчал; мёртвые сессии
снимает такт живости; байты канала не идут в счёт трафика пользователей.

Окно живости, серии и переключение — у маршрутизации; у слотов о связи шлюза — только «шлюз молчит» и отбой (своя
проверка — `test_silent.py`).

Цена ошибки: карточка показывает «на связи» шлюз, у которого линк давно без рукопожатия (или «не на связи» —
шлюз, у которого есть сессия, а ядро просто не ответило); «последний раз на связи» обнуляется закрытием сессии —
напоминания и наборы обновлений считают шлюз никогда не виденным; зависшая сессия мёртвого линка держится вечно и
вытесняет новую; маршрутизация видит трафик пользователей там, где ходит только канал, и держит мёртвый шлюз
активным.
"""
from __future__ import annotations

import pytest

from awgbot.agent.slots import model as m
from awgbot.proto.errors import ApiError
from awgbot.proto.release import VERSION
from tests5.slots._gw import again
from tests5.slots._make import moment, why

from ._make import STALE, alive_word, until


def _alive(w, n=1):
    return until(lambda: w.slots.channel_alive(n))


def _gone(w, n=1):
    return until(lambda: not w.slots.channel_alive(n))


# ── чтения канала ────────────────────────────────────────────────────────────

def test_a_slot_never_heard_from_is_offline_and_never_seen(w):
    w.usable_slot(1)
    ch = w.slots.channel(1)
    assert (ch.online, ch.ever, ch.seen_at, ch.since, ch.has_snap) == (False, False, None, None, False)
    assert w.slots.channel_alive(1) is False


def test_an_open_session_with_a_fresh_link_is_online(w):
    w.usable_slot(1)
    w.live(1)
    w.listen()
    w.session(1)
    ch = w.slots.channel(1)
    now = moment(w.clock.now())
    assert (ch.online, ch.link_fresh, ch.ever) == (True, True, True)
    assert ch.since == now and ch.seen_at == now


# Выпуск снимка — не выпуск сборки: иначе тест не отличит выпуск приветствия от выпуска снимка
OLD = "4.8.9"
assert OLD != VERSION


def test_an_open_session_names_the_release_of_its_greeting_and_the_snapshot_the_rest(w):
    gw = w.usable_slot(1)
    w.listen()
    conn, _ = w.session(1)
    conn.send(gw.snap(agent_version=OLD, egress_ok=True))
    assert until(lambda: w.slots.channel(1).has_snap)
    ch = w.slots.channel(1)
    assert (ch.version, ch.egress_ok, ch.snapshot_at) == (VERSION, True, moment(w.clock.now()))


def _snapped_then_gone(w, gw, version):
    """Сессия, снимок с выпуском `version`, сессия закрыта: снимок остаётся у сервера."""
    conn, _ = w.session(1)
    conn.send(gw.snap(agent_version=version))
    assert until(lambda: w.slots.channel(1).has_snap)
    conn.close()
    assert _gone(w), "сессия не закрылась вслед за шлюзом"


def test_the_release_comes_from_the_greeting_of_an_open_session_before_the_next_snapshot(w):
    """Шлюз вернулся другим выпуском: до его нового снимка выпуск — из приветствия, а не из прежнего снимка."""
    gw = w.usable_slot(1)
    w.live(1)
    w.listen()
    _snapped_then_gone(w, gw, OLD)
    w.session(1, again(gw, agent=VERSION))
    assert w.slots.channel(1).version == VERSION, "вернувшемуся шлюзу назван выпуск прежнего снимка"


def test_without_a_session_the_release_comes_from_the_last_snapshot(w):
    gw = w.usable_slot(1)
    w.live(1)
    w.listen()
    _snapped_then_gone(w, gw, OLD)
    assert w.slots.channel(1).version == OLD


def test_before_any_snapshot_the_release_comes_from_the_greeting(w):
    gw = w.usable_slot(1)
    w.live(1)
    w.listen()
    w.session(1)
    ch = w.slots.channel(1)
    assert (ch.has_snap, ch.version) == (False, gw.agent)


def test_a_stale_link_is_not_online_even_with_a_session(w):
    w.usable_slot(1)
    w.live(1, age=STALE)
    w.listen()
    w.session(1)
    ch = w.slots.channel(1)
    assert (ch.online, ch.link_fresh) == (False, False), "шлюз без свежего рукопожатия линка назван «на связи»"


def test_an_unknown_link_is_not_turned_into_a_dead_one(w):
    """Ядро не ответило о линке — `link_fresh` не известен, а «на связи» — по сессии (не узнать ≠ нет)."""
    w.usable_slot(1)
    w.low.peers.reset("show").refuse("show", "unavailable", {"via": "core", "op": "iface.show", "code": "busy",
                                                             "why": "busy", "detail": "DUMMY"})
    w.listen()
    w.session(1)
    ch = w.slots.channel(1)
    assert ch.link_fresh is None, "отказ чтения линка показан как «рукопожатия нет»"
    assert ch.online is True
    assert [c.link_fresh for c in w.slots.channels()] == [None], "перечень каналов отказал вместо «не узнать»"


def test_the_channels_come_in_the_order_of_the_list(w):
    w.usable_slot(1)
    w.usable_slot(2)
    assert [c.slot for c in w.slots.channels()] == [s.id for s in w.slots.list()] == [1, 2]


def test_no_channel_for_a_missing_slot(w):
    w.usable_slot(1)
    with pytest.raises(ApiError) as e:
        w.slots.channel(7)
    assert why(e) == ("failed", m.NO_SLOT)


# ── шлюз замолчал ────────────────────────────────────────────────────────────

def test_a_gateway_gone_keeps_its_last_contact(w):
    w.usable_slot(1)
    w.live(1)
    w.listen()
    conn, _ = w.session(1)
    seen = w.slots.channel(1).seen_at
    w.clock.shift(minutes=3)
    conn.close()
    assert _gone(w), "сессия не закрылась вслед за шлюзом"
    ch = w.slots.channel(1)
    assert (ch.online, ch.ever) == (False, True)
    assert ch.seen_at is not None and ch.seen_at >= seen, "«последний раз на связи» стёрт закрытием сессии"
    assert w.events("slots").kinds() == [], "закрытие сессии само событий не даёт"


def test_the_liveness_tick_takes_down_a_session_of_a_dead_link(w):
    w.usable_slot(1)
    w.live(1)
    w.listen()
    conn, _ = w.session(1)
    w.clock.shift(hours=2)                     # рукопожатие линка теперь двухчасовой давности
    w.tick("slots.liveness")
    assert conn.closed(), "сессия мёртвого линка пережила такт живости"
    assert _gone(w)
    # снятие сессии само событий не даёт: рукопожатие старше 5 минут — «шлюз молчит» того же такта; «у интерфейса
    # сервера I1 нет» — шаг I1 того же такта (у стенда I1 нет нигде)
    assert [k for k in w.events("slots").kinds() if k[0] != "evt_gateway_link_i1_missing"] == [
        ("evt_gateway_silent", "link")]


def test_the_liveness_tick_keeps_a_session_of_a_live_link(w):
    gw = w.usable_slot(1)
    w.live(1)
    w.listen()
    conn, _ = w.session(1)
    w.tick("slots.liveness")
    assert alive_word(w, conn, gw), "такт живости снял сессию живого линка"
    assert w.slots.channel_alive(1)


def test_the_last_contact_moves_on_with_the_liveness_ticks_of_a_live_session(w):
    """Каждые четыре такта живости — сверка доставки живым сессиям и запись `seen`."""
    w.usable_slot(1)
    w.live(1)
    w.listen()
    w.session(1)
    now = w.clock.shift(minutes=10)
    w.live(1)
    for _ in range(4):
        w.tick("slots.liveness")
    assert until(lambda: w.slots.channel(1).seen_at == moment(now)), w.slots.channel(1).seen_at


# ── счёт байт канала ─────────────────────────────────────────────────────────

def test_the_link_state_gives_the_bytes_of_the_channel_beside_the_raw_counters(w):
    """`link_state` — уликам о трафике пользователей: сырые счётчики ядра и порознь байты канала (с накладными) —
    вычесть их из прироста может только тот, кто судит о перезапуске по сырым."""
    gw = w.usable_slot(1)
    total = 1_000_000
    w.live(1, rx=total, tx=total)
    w.listen()
    conn, _ = w.session(1)
    conn.send(gw.snap())
    assert until(lambda: w.slots.snapshot(1) is not None)
    state = w.slots.link_state(1)
    assert (state.rx, state.tx) == (total, total), "счётчики ядра отданы не сырыми"
    assert state.channel_rx >= conn.sent, f"байты канала от шлюза не учтены: {state.channel_rx}"
    assert state.channel_tx >= conn.received, f"байты канала к шлюзу не учтены: {state.channel_tx}"
