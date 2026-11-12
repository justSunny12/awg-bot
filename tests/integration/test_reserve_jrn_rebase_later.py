"""Перенос хвоста старой эпохи: спорное разрешает правило «позднее решение главнее»
(util/rsvjrn/rebase.py, util/rsvjrn/moments.py; infra/db/jrn.py — jrn_acked_set, jrn_capture_set).

Мир — тот же, что у test_reserve_jrn_rebase.py: база на точке расхождения копируется в две,
держатель и бывший держатель правят каждый свою, хвост ложится на базу держателя. Моменты
задаются явно: у событий хвоста — полем `at`, у решений держателя — его событиями или записью
моментов подтверждённых решений (`jrn_moments`).

- колонку меняли обе стороны: хвост строго позже — его значение, иначе (позже держатель, моменты
  равны, момент держателя неизвестен или не сравнить) — держателя; запись спорного несёт `won`;
- удаление строки, которую держатель менял: позже хвост — строка удалена, иначе осталась;
- строки нет, значение занято — правка хвоста заменена при любом моменте;
- цепочка правок хвоста по одной колонке: проигравшая первая не мешает выиграть второй;
- ссылки и строки, заведённые хвостом под новым номером, сравниваются и пишутся в номерах
  держателя: выигравшая правка хвоста не ложится на чужую строку;
- маска блокировок — побитно, спора по биту не бывает и при цепочке правок хвоста;
- моменты подтверждённых решений: запись при удалении подтверждённых (позже заменяет, раньше —
  нет), удаление строки снимает её моменты, события без образа и счётчики — мимо, выключение
  захвата чистит, база без таблицы — момент неизвестен без отказа; момент — самый поздний из
  живого события и записи.

Цена ошибки: позднее решение администратора тихо откатывается более ранней правкой второй
стороны (или наоборот); правка хвоста ложится на чужую строку держателя; момент решения,
потерянный при подтверждении, отдаёт спор правке, сделанной раньше.
"""
from __future__ import annotations

import dataclasses
import json

import pytest

from awgbot.util.rsvjrn import moments
from awgbot.util.rsvjrn.rebase import HOLDER, TAIL
from tests.integration.test_reserve_jrn_rebase import BIT_A, BIT_B, BIT_C, Fork, _basic, mk_client, mk_dev

# моменты событий журнала тест выставляет сам, сырым соединением, и сам включает захват: сторож
# эквивалентности журнала включил бы захват с начала теста, и решения подготовки получили бы момент «сейчас»
pytestmark = [pytest.mark.integration,
              pytest.mark.jrn_raw("моменты событий журнала и захват тест ставит сам, сырым соединением")]

EARLY = "2026-11-10T10:00:00.000+00:00"
MID = "2026-11-10T10:30:00.000+00:00"
LATE = "2026-11-10T11:00:00.000+00:00"
LATER = "2026-11-10T11:30:00.000+00:00"


@pytest.fixture()
def world(db, tmp_path):
    made: list[Fork] = []

    def seeded(seed=None):
        got = (seed or _basic)(db)
        f = Fork(db, tmp_path)
        f.seeded = got
        made.append(f)
        return f
    yield seeded
    for f in made:
        f.close()


def _holder_at(f: Fork, at: str) -> None:
    conn = f.holder._connection()
    conn.execute("UPDATE jrn_events SET at = ? WHERE i > ?", (at, f.holder_from))
    conn.commit()


def _tail(f: Fork, *ats: str) -> list:
    """События хвоста с моментами по порядку (последний — всем остальным)."""
    evs = f.events()
    return [dataclasses.replace(ev, at=ats[min(n, len(ats) - 1)]) for n, ev in enumerate(evs)]


def _rebase(f: Fork, tail_at: str, holder_at: str | None):
    if holder_at is not None:
        _holder_at(f, holder_at)
    return f.holder.jrn_rebase(_tail(f, tail_at))


def _won(rpt) -> list[tuple]:
    return [(d["kind"], d["table"], d.get("col"), d.get("won")) for d in rpt.disputed]


# ── колонка ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("tail_at, holder_at, won", [(LATE, EARLY, TAIL), (EARLY, LATE, HOLDER), (MID, MID, HOLDER)])
def test_a_column_both_sides_changed_goes_to_the_later_decision(world, tail_at, holder_at, won):
    f = world()
    f.holder.update_client_fields(f.seeded["a"], name="Держатель")
    f.tail.update_client_fields(f.seeded["a"], name="Хвост", device_limit=5)
    rpt = _rebase(f, tail_at, holder_at)
    name, limit = f.q("SELECT name, device_limit FROM clients WHERE id = ?", (f.seeded["a"],))[0]
    assert name == ("Хвост" if won == TAIL else "Держатель"), (name, won)
    assert limit == 5, "колонку без спора хвост не перенёс"
    (d,) = rpt.disputed
    assert (d["kind"], d["col"], d["won"], d["tail"], d["kept"]) == ("column", "name", won, "Хвост", "Держатель"), d
    assert rpt.moved == 1, "событие хвоста с выигравшей или неспорной колонкой — перенесённое"


def test_a_won_column_becomes_a_holder_event_that_goes_to_the_other_side(world):
    f = world()
    f.holder.update_client_fields(f.seeded["a"], name="Держатель")
    f.tail.update_client_fields(f.seeded["a"], name="Хвост")
    _rebase(f, LATE, EARLY)
    mine = [(e.t, e.op, (e.c or {}).get("name")) for e in f.holder_events()]
    assert ("clients", "U", "Хвост") in mine, f"выигравшая правка хвоста не стала событием держателя: {mine}"


@pytest.mark.parametrize("holder_at", ["2026-11-10T09:00:00.000", "вчера"])
def test_moments_that_cannot_be_compared_keep_the_holders_value(world, holder_at):
    """Пояс только у одной стороны или момент не разобрать — «не сравнить»: строками не сравнивается."""
    f = world()
    f.holder.update_client_fields(f.seeded["a"], name="Держатель")
    f.tail.update_client_fields(f.seeded["a"], name="Хвост")
    rpt = _rebase(f, LATE, holder_at)
    assert f.holder.get_client(f.seeded["a"]).name == "Держатель"
    assert _won(rpt) == [("column", "clients", "name", HOLDER)], rpt.disputed


def test_an_unknown_holder_moment_keeps_the_holders_value(world):
    """Значение держателя есть, а решения о нём нет ни событием, ни записью момента
    (база разошлась не его решением) — держатель."""
    f = world()
    f.holder.update_client_fields(f.seeded["a"], name="Держатель")
    conn = f.holder._connection()
    conn.execute("DELETE FROM jrn_events WHERE i > ?", (f.holder_from,))
    conn.commit()
    f.tail.update_client_fields(f.seeded["a"], name="Хвост")
    rpt = _rebase(f, LATER, None)
    assert f.holder.get_client(f.seeded["a"]).name == "Держатель"
    assert _won(rpt) == [("column", "clients", "name", HOLDER)], rpt.disputed


def test_the_holder_moment_is_by_the_same_column_not_by_the_row(world):
    """Держатель позже менял другую колонку той же строки — на спор по имени это не влияет."""
    f = world()
    f.holder.update_client_fields(f.seeded["a"], name="Держатель")
    _holder_at(f, EARLY)
    f.holder.update_client_fields(f.seeded["a"], device_limit=7)
    conn = f.holder._connection()
    conn.execute("UPDATE jrn_events SET at = ? WHERE i = (SELECT MAX(i) FROM jrn_events)", (LATER,))
    conn.commit()
    f.tail.update_client_fields(f.seeded["a"], name="Хвост")
    rpt = f.holder.jrn_rebase(_tail(f, LATE))
    assert f.holder.get_client(f.seeded["a"]).name == "Хвост"
    assert _won(rpt) == [("column", "clients", "name", TAIL)], rpt.disputed


# ── цепочка правок хвоста ───────────────────────────────────────────────────

def test_a_lost_first_tail_edit_does_not_stop_a_later_second_one(world):
    f = world()
    f.holder.update_client_fields(f.seeded["a"], name="Держатель")
    f.tail.update_client_fields(f.seeded["a"], name="Хвост 1")
    f.tail.update_client_fields(f.seeded["a"], name="Хвост 2")
    _holder_at(f, MID)
    rpt = f.holder.jrn_rebase(_tail(f, EARLY, LATE))
    assert f.holder.get_client(f.seeded["a"]).name == "Хвост 2"
    assert [d["won"] for d in rpt.disputed] == [HOLDER, TAIL], rpt.disputed
    assert rpt.moved == 1


def test_two_won_edits_of_one_row_both_land(world):
    """Обе правки хвоста по строке позже решения держателя — обе ложатся: запись переноса первой
    (событие держателя с моментом «сейчас») не становится его решением против второй."""
    f = world()
    f.holder.update_client_fields(f.seeded["a"], name="Держатель", device_limit=7)
    f.tail.update_client_fields(f.seeded["a"], name="Хвост")
    f.tail.update_client_fields(f.seeded["a"], device_limit=9)
    _holder_at(f, EARLY)
    rpt = f.holder.jrn_rebase(_tail(f, MID, LATE))
    got = f.q("SELECT name, device_limit FROM clients WHERE id = ?", (f.seeded["a"],))
    assert got == [("Хвост", 9)], got
    assert [d["won"] for d in rpt.disputed] == [TAIL, TAIL], rpt.disputed


# ── удаление ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("tail_at, holder_at, won", [(LATE, EARLY, TAIL), (EARLY, LATE, HOLDER)])
def test_a_removal_of_a_row_the_holder_changed_goes_to_the_later_decision(world, tail_at, holder_at, won):
    f = world()
    f.holder.update_device_fields(f.seeded["da"], name="Телефон Ани")
    f.tail.delete_device(f.seeded["da"])
    rpt = _rebase(f, tail_at, holder_at)
    left = f.q("SELECT COUNT(*) FROM devices WHERE id = ?", (f.seeded["da"],))[0][0]
    assert left == (0 if won == TAIL else 1), (left, won)
    assert ("delete", "devices", "name", won) in _won(rpt), rpt.disputed
    # удаление строки счётчиков устройства — без спора; выигравшее удаление устройства — ещё одно
    assert rpt.moved == (2 if won == TAIL else 1), rpt


# ── не применимо: время не сравнивается ─────────────────────────────────────

def test_an_edit_of_a_removed_row_is_replaced_whatever_its_moment(world):
    f = world()
    f.holder.delete_device(f.seeded["da"])
    f.tail.update_device_fields(f.seeded["da"], name="Переименован")
    rpt = _rebase(f, LATER, EARLY)
    assert f.q("SELECT COUNT(*) FROM devices WHERE id = ?", (f.seeded["da"],)) == [(0,)]
    assert _won(rpt) == [("gone", "devices", "", HOLDER)], rpt.disputed


def test_a_taken_address_is_replaced_whatever_its_moment(world):
    f = world()
    mk_dev(f.holder, f.seeded["a"], "Держатель", "10.8.1.40")
    mk_dev(f.tail, f.seeded["b"], "Хвост", "10.8.1.40", pub="DUMMY-pub-tail")
    rpt = _rebase(f, LATER, EARLY)
    assert ("unique", "devices", "address", HOLDER) in _won(rpt), rpt.disputed
    assert f.q("SELECT name FROM devices WHERE address = '10.8.1.40'") == [("Держатель",)]


# ── номера держателя ────────────────────────────────────────────────────────

def test_a_won_reference_lands_in_the_holders_numbers(world):
    """Хвост перенёс устройство к своему новому профилю (у держателя его номер занят — профиль
    хвоста получает новый), держатель — к другому профилю раньше: выигравшая ссылка — на новый
    номер профиля хвоста, а не на чужой профиль держателя с тем же номером."""
    f = world()
    hc = mk_client(f.holder, "Держатель-новый", 2100)
    tc = mk_client(f.tail, "Хвост-новый", 2200)
    assert hc == tc, "условие: оба новых профиля — под одним номером"
    for side, owner in ((f.holder, f.seeded["b"]), (f.tail, tc)):
        conn = side._connection()
        conn.execute("UPDATE devices SET client_id = ? WHERE id = ?", (owner, f.seeded["da"]))
        conn.commit()
    _holder_at(f, EARLY)
    rpt = f.holder.jrn_rebase(_tail(f, LATE))
    new_c = f.q("SELECT id FROM clients WHERE name = 'Хвост-новый'")[0][0]
    assert new_c != hc
    assert f.q("SELECT client_id FROM devices WHERE id = ?", (f.seeded["da"],)) == [(new_c,)], \
        "выигравшая ссылка хвоста — на чужой профиль держателя"
    assert ("column", "devices", "client_id", TAIL) in _won(rpt), rpt.disputed


def test_a_later_edit_of_a_row_born_in_the_tail_does_not_land_on_the_holders_row(world):
    f = world()
    hc = mk_client(f.holder, "Держатель-новый", 2100)
    hd = mk_dev(f.holder, hc, "Держатель-устройство", "10.8.1.10")
    f.holder.update_device_fields(hd, traffic_limit=111)
    tc = mk_client(f.tail, "Хвост-новый", 2200)
    td = mk_dev(f.tail, tc, "Хвост-устройство", "10.8.1.20")
    assert hd == td, "условие: оба новых устройства — под одним номером"
    f.tail.update_device_fields(td, traffic_limit=777)
    _holder_at(f, EARLY)
    f.holder.jrn_rebase(_tail(f, LATE))
    new_d = f.q("SELECT id FROM devices WHERE name = 'Хвост-устройство'")[0][0]
    assert f.q("SELECT traffic_limit FROM device_traffic WHERE device_id = ?", (new_d,)) == [(777,)]
    assert f.q("SELECT traffic_limit FROM device_traffic WHERE device_id = ?", (hd,)) == [(111,)], \
        "правка хвоста легла на устройство держателя с тем же номером"


# ── маска ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("tail_at, holder_at", [(LATE, EARLY), (EARLY, LATE)])
def test_a_mask_stays_bitwise_and_undisputed_whoever_is_later(world, tail_at, holder_at):
    """Бит, который меняли обе стороны, меняли одинаково (у бита два значения), поэтому спора
    по маске не бывает и при цепочке правок хвоста: биты хвоста — его, биты держателя — его."""
    def seed(db):
        cid = mk_client(db, "Аня", 2001)
        conn = db._connection()
        conn.execute("UPDATE clients SET block_reason = ? WHERE id = ?", (BIT_A, cid))
        conn.commit()
        return {"c": cid}
    f = world(seed)
    for side, masks in ((f.holder, (BIT_C,)), (f.tail, (BIT_A | BIT_B, BIT_B))):
        conn = side._connection()
        for mask in masks:
            conn.execute("UPDATE clients SET block_reason = ? WHERE id = ?", (mask, f.seeded["c"]))
            conn.commit()
    rpt = _rebase(f, tail_at, holder_at)
    assert f.q("SELECT block_reason FROM clients WHERE id = ?", (f.seeded["c"],)) == [(BIT_B | BIT_C,)]
    assert rpt.disputed == [], rpt.disputed


# ── моменты подтверждённых решений ──────────────────────────────────────────

def _moments(db) -> list[tuple]:
    return [tuple(r) for r in db._connection().execute("SELECT t, k, col, at FROM jrn_moments ORDER BY t, k, col")]


@pytest.mark.parametrize("tail_at, won", [(LATE, TAIL), (EARLY, HOLDER)])
def test_an_acked_and_dropped_holder_decision_still_judges_the_tail(world, tail_at, won):
    f = world()
    f.holder.update_client_fields(f.seeded["a"], name="Держатель")
    _holder_at(f, MID)
    f.holder.jrn_acked_set(f.holder.jrn_last_i())
    assert not f.holder_events(), "условие: подтверждённые события удалены"
    key = moments.canon({"id": f.seeded["a"]})
    assert ("clients", key, "name", MID) in _moments(f.holder), _moments(f.holder)
    f.tail.update_client_fields(f.seeded["a"], name="Хвост")
    rpt = f.holder.jrn_rebase(_tail(f, tail_at))
    assert f.holder.get_client(f.seeded["a"]).name == ("Хвост" if won == TAIL else "Держатель")
    assert _won(rpt) == [("column", "clients", "name", won)], rpt.disputed


def test_the_later_of_a_live_event_and_a_kept_moment_judges(world):
    f = world()
    f.holder.update_client_fields(f.seeded["a"], name="Держатель 1")
    _holder_at(f, LATE)
    f.holder.jrn_acked_set(f.holder.jrn_last_i())
    f.holder_from = f.holder.jrn_last_i()
    f.holder.update_client_fields(f.seeded["a"], name="Держатель 2")
    _holder_at(f, EARLY)                                     # живое событие — раньше записи момента
    f.tail.update_client_fields(f.seeded["a"], name="Хвост")
    rpt = f.holder.jrn_rebase(_tail(f, MID))
    assert f.holder.get_client(f.seeded["a"]).name == "Держатель 2", "взят ранний из двух моментов держателя"
    assert _won(rpt) == [("column", "clients", "name", HOLDER)], rpt.disputed


def _event(db, i: int, t: str, op: str, k: dict, c: dict | None, at: str) -> None:
    conn = db._connection()
    conn.execute("INSERT INTO jrn_events (i, e, t, op, k, c, o, at) VALUES (?, 1, ?, ?, ?, ?, NULL, ?)",
                 (i, t, op, json.dumps(k), json.dumps(c) if c is not None else None, at))
    conn.commit()


def test_kept_moments_are_replaced_only_by_later_ones_and_a_removal_drops_the_row(db):
    key = {"id": 7}
    _event(db, 1, "clients", "U", key, {"name": "a", "device_limit": 1}, LATE)
    db.jrn_acked_set(1)
    _event(db, 2, "clients", "U", key, {"name": "b"}, EARLY)       # раньше записанного — не заменяет
    _event(db, 3, "clients", "U", key, {"device_limit": 2}, LATER)  # позже — заменяет
    db.jrn_acked_set(3)
    k = moments.canon(key)
    assert _moments(db) == [("clients", k, "device_limit", LATER), ("clients", k, "name", LATE)], _moments(db)
    _event(db, 4, "clients", "D", key, None, LATER)
    _event(db, 5, "clients", "U", {"id": 8}, {"name": "c"}, MID)
    db.jrn_acked_set(5)
    assert _moments(db) == [("clients", moments.canon({"id": 8}), "name", MID)], "моменты удалённой строки остались"


def test_events_without_a_row_image_and_counters_keep_no_moments(db):
    _event(db, 1, "", "U", {"id": 1}, {"x": 1}, LATE)
    _event(db, 2, "device_traffic", "month", {}, None, LATE)
    _event(db, 3, "device_traffic", "U", {"device_id": 4}, {"traffic_limit": 5}, LATE)
    db.jrn_acked_set(3)
    assert _moments(db) == [] and db.jrn_events_after(0) == []


def test_the_key_of_a_kept_moment_is_canonical_whatever_the_order_written(db):
    conn = db._connection()
    conn.execute("INSERT INTO jrn_events (i, e, t, op, k, c, at) VALUES (1, 1, 'x', 'U', '{\"b\":2,\"a\":1}', "
                 "'{\"v\":1}', ?)", (LATE,))
    conn.commit()
    db.jrn_acked_set(1)
    assert _moments(db) == [("x", '{"a": 1, "b": 2}', "v", LATE)], _moments(db)


def test_not_dropping_the_acked_keeps_no_moments_and_capture_off_clears_them(db):
    _event(db, 1, "clients", "U", {"id": 7}, {"name": "a"}, LATE)
    db.jrn_acked_set(1, drop=False)
    assert _moments(db) == [], "события на месте — моменты не нужны"
    db.jrn_acked_set(1)
    assert _moments(db)
    db.jrn_capture_set(True)
    db.jrn_capture_set(False)
    assert _moments(db) == [], "выключение захвата не сняло моменты"


def test_a_base_without_the_moments_table_rebases_with_the_holder_moment_unknown(world):
    """База старше таблицы (копия прежнего выпуска до шага схемы): подтверждение не падает, перенос
    тоже, а момент держателя — только из живых событий."""
    f = world()
    conn = f.holder._connection()
    conn.execute("DROP TABLE jrn_moments")
    conn.commit()
    f.holder.update_client_fields(f.seeded["a"], name="Держатель")
    _holder_at(f, EARLY)
    f.holder.jrn_acked_set(f.holder.jrn_last_i())
    f.tail.update_client_fields(f.seeded["a"], name="Хвост")
    rpt = f.holder.jrn_rebase(_tail(f, LATE))
    assert f.holder.get_client(f.seeded["a"]).name == "Держатель", "без момента держателя хвост выиграл"
    assert _won(rpt) == [("column", "clients", "name", HOLDER)], rpt.disputed
