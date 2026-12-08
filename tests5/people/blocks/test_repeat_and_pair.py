"""Повторная ручная блокировка той же причиной, уход половины пары переезда, правило показа приостановки.

Цена ошибки: уже закрытому той же причиной второй раз приходит «заблокировано»; финал переезда пишет в историю
«снято» по устройству, которое живёт дальше двойником (по строке на каждое закрытое устройство за переезд);
подписки и блокировки по-разному решают, видна ли приостановка администратора под тихой блокировкой.
"""
from __future__ import annotations

import pytest

BLOCKED = "evt_profile_blocked"


def _history(w) -> list[tuple[int, str]]:
    return [(int(r[0]), str(r[1])) for r in
            w.kernel.conn().execute("SELECT device_id, close_reason FROM device_block_histories ORDER BY id")]


# ── повторная блокировка ─────────────────────────────────────────────────────

def test_a_second_device_block_by_the_same_reason_says_nothing(w):
    w.admin(1)
    p = w.user(700)
    d = w.dev(p)
    with w.as_(1):
        first = w.blocks.device_block(d, "admin_notified")
        second = w.blocks.device_block(d, "admin_notified")
    assert first.changed is True and second.changed is False
    assert len(w.events("blocks").of(BLOCKED)) == 1, "о той же блокировке сказано второй раз"


def test_a_second_profile_block_by_the_same_reason_says_nothing(w):
    p = w.user(700)
    d = w.dev(p)
    w.hand(d, 700, 800)
    w.blocks.profile_block(p, "admin_notified")
    w.events("blocks").clear()
    got = w.blocks.profile_block(p, "admin_notified")
    assert got.changed is False and got.reasons == ["admin_notified"]
    assert w.events("blocks").emitted == [], "о той же блокировке профиля сказано второй раз"


def test_a_new_reason_on_a_closed_device_is_still_told(w):
    w.admin(1)
    p = w.user(700)
    d = w.dev(p)
    w.blocks.device_put(d, "expiry", True)
    with w.as_(1):
        w.blocks.device_block(d, "admin_notified")
    assert len(w.events("blocks").of(BLOCKED)) == 1


# ── уход половины пары ───────────────────────────────────────────────────────

def _pair(w):
    w.wires.window()
    w.window.open()
    p = w.user(700)
    d = w.dev(p)
    w.blocks.device_put(d, "user", True)
    pair = w.devices.pair(d)
    assert len(pair) == 2, "двойник не родился — тест ничего не проверяет"
    first = next(x.id for x in pair if x.twin_of is None)
    twin = next(x.id for x in pair if x.twin_of is not None)
    return first, twin


def test_the_final_of_a_move_writes_no_removal_history(w):
    first, twin = _pair(w)
    w.devices.twin_keep(first)
    assert w.reasons(twin) == ["user"]
    assert _history(w) == [], "уход первой записи пары записан как снятие устройства"


def test_the_cancel_of_a_move_writes_no_removal_history(w):
    first, twin = _pair(w)
    w.devices.twin_drop(first)
    assert w.reasons(first) == ["user"]
    assert _history(w) == []


@pytest.mark.parametrize("by", ["first", "twin"])
def test_a_device_removed_in_the_window_writes_one_history_row(w, by):
    """Снятие устройства целиком в окне — не уход половины пары: одна строка «снято» на устройство,
    какой бы записью пары его ни сняли."""
    first, twin = _pair(w)
    w.devices.remove(first if by == "first" else twin)
    assert _history(w) == [(int(first), "deleted")], "снятие устройства в окне переезда не оставило истории"


def test_a_removed_closed_device_still_writes_its_history(w):
    p = w.user(700)
    d = w.dev(p)
    w.blocks.device_put(d, "user", True)
    w.devices.remove(d)
    assert _history(w) == [(int(d), "deleted")]


# ── правило показа приостановки ──────────────────────────────────────────────

def test_pause_shown_follows_the_rule_of_shown(w):
    p = w.user(700)
    assert w.blocks.pause_shown(p) is False, "приостановки нет, а она «видна»"
    w.blocks.profile_put(p, "paused", True)
    assert w.blocks.pause_shown(p) is True
    w.ports["pauses"].admin.add(int(p))
    assert w.blocks.pause_shown(p) is True, "пауза администратора без тихой блокировки скрыта"
    w.blocks.profile_put(p, "admin_silent", True)
    assert w.blocks.pause_shown(p) is False, "пауза администратора выдаёт тихую блокировку"
    w.blocks.profile_put(p, "admin_notified", True)
    assert w.blocks.pause_shown(p) is True
    assert "paused" in w.blocks.profile(p).shown


def test_pause_shown_of_a_missing_profile_refuses(w):
    from awgbot.proto.errors import ApiError
    with pytest.raises(ApiError) as e:
        w.blocks.pause_shown(9999)
    assert (e.value.name, e.value.data.get("why")) == ("failed", "no_profile")
