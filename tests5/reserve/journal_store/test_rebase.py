"""Перенос хвоста второй стороны поверх базы держателя (`rebase`): «позднее решение главнее», удалённые и снятые
строки, ссылки, уникальность, маски побитно, приём по классам, отчёт `Report`, одна транзакция вызывающего.

Хвост — настоящие события второй стороны: её база начинается с тех же строк, что у держателя, её решения захвачены
её триггерами, момент решения задаёт тест.

Цена ошибки: более раннее решение хвоста, перетёршее позднее решение держателя, — правка администратора на резерве
пропадает после возврата; позднее решение хвоста, проигравшее, — правка на основе пропадает; правка строки, которую
держатель удалил, возвращает удалённый профиль; строка со ссылкой на снятую строку — сирота в базе; занятое
уникальное, вставленное вторым, — два профиля с одним Telegram; маска, перенесённая заменой, — снятая блокировка
возвращается или поставленная теряется; секрет или данные хоста не от того, кто вправе их писать, — подмена ключа
второй стороной; непереносимое событие без строки в отчёте — правка теряется молча; перенос, не откатившийся с
транзакцией автомата, — хвост перенесён, а отметки «перенесён» нет, и он переносится второй раз.
"""
from __future__ import annotations

import dataclasses
import json

import pytest

from awgbot.agent.reserve.journal.store.model import JrnEvent, Report
from awgbot.proto.types import Moment

from ._make import Jst, holding
from ._make2 import make2, table, when

EARLY = "2000-01-01T00:00:00+00:00"                      # раньше любого решения держателя
LATER = "2998-06-01T00:00:00+00:00"                      # позже любого решения держателя
NOW = Moment("2999-01-01T00:00:00+00:00")


def _seed(j: Jst) -> None:
    """Общие строки обеих баз — до захвата: решений о них ни у кого нет."""
    for sql in ("INSERT INTO toy_dec (id, name) VALUES (1, 'a')",
                "INSERT INTO toy_mask (id, reasons) VALUES (1, 0)",
                "INSERT INTO toy_par (id, name) VALUES (1, 'p')",
                "INSERT INTO toy_kid (id, par_id, code) VALUES (1, 1, 'X')"):
        j.write(sql)


def _two(tmp_path, *, holder_guest: bool, holder_skip: tuple[str, ...] = ()) -> tuple[Jst, Jst]:
    """Держатель и вторая сторона (её события — хвост) над одинаковыми строками."""
    h = make2(tmp_path, "holder", guest=holder_guest, skip=holder_skip)
    d = make2(tmp_path, "donor", guest=not holder_guest)
    for j in (h, d):
        _seed(j)
        holding(j)
    return h, d


@pytest.fixture
def at_base(tmp_path) -> tuple[Jst, Jst]:
    """Держатель — основа, хвост — гостя (С9, возврат)."""
    return _two(tmp_path, holder_guest=False)


def _tail(d: Jst, at: str = EARLY, after: int = 0) -> list[JrnEvent]:
    return [dataclasses.replace(ev, at=at) for ev in d.store.events_after(after, 4096)]


def _rebase(h: Jst, tail: list[JrnEvent], *, from_guest: bool, now: Moment = NOW) -> Report:
    with h.tx() as cur:
        return h.store.rebase(cur, tail, from_guest=from_guest, now=now)


def _name(h: Jst, i: int = 1) -> str | None:
    rows = [r for r in table(h, "toy_dec") if r[0] == i]
    return rows[0][1] if rows else None


def _disputes(r: Report) -> list[tuple[str, str, str]]:
    return sorted((d.kind, d.won, d.table) for d in r.disputed)


# ── колонка ──────────────────────────────────────────────────────────────────

def test_a_column_the_holder_did_not_touch_lands_as_a_holder_event_with_the_tails_moment(at_base):
    h, d = at_base
    d.write("UPDATE toy_dec SET name = 't' WHERE id = 1")
    start = h.store.last_i()
    got = _rebase(h, _tail(d), from_guest=True)
    assert (got.moved, got.skipped, got.disputed) == (1, 0, ()), got
    assert _name(h) == "t"
    (ev,) = h.events(start)
    assert (ev.t, ev.op, ev.e) == ("toy_dec", "U", h.meta().epoch), "перенесённое не стало событием моей эпохи"
    assert ev.c is not None and json.loads(ev.c).get("name") == "t", ev
    assert when(ev.at) == when(EARLY), "момент перенесённого — не момент решения хвоста"


def test_the_same_value_on_both_sides_is_no_dispute(at_base):
    h, d = at_base
    h.write("UPDATE toy_dec SET name = 't' WHERE id = 1")
    d.write("UPDATE toy_dec SET name = 't' WHERE id = 1")
    got = _rebase(h, _tail(d, LATER), from_guest=True)
    assert got.disputed == () and _name(h) == "t", got


@pytest.mark.parametrize("tail_at,won,value", [(EARLY, "holder", "h"), (LATER, "tail", "t")])
def test_a_column_changed_on_both_sides_goes_to_the_later_decision(at_base, tail_at, won, value):
    h, d = at_base
    h.write("UPDATE toy_dec SET name = 'h' WHERE id = 1")
    d.write("UPDATE toy_dec SET name = 't' WHERE id = 1")
    got = _rebase(h, _tail(d, tail_at), from_guest=True)
    assert _name(h) == value, "осталось не позднее решение"
    (row,) = got.disputed
    assert (row.kind, row.won, row.table, row.col, row.tail, row.kept) == ("column", won, "toy_dec", "name", "t", "h"), row
    assert got.moved == (1 if won == "tail" else 0), "выигравшее решение хвоста не в счёте перенесённых"


def test_an_acked_holder_decision_still_loses_to_a_later_tail_decision(at_base):
    """Моменты подтверждённых решений остаются после снятия событий — и судят в обе стороны."""
    h, d = at_base
    h.write("UPDATE toy_dec SET name = 'h' WHERE id = 1")
    h.store.acked_put(h.store.last_i())
    assert h.events() == (), "условие: подтверждённые сняты"
    d.write("UPDATE toy_dec SET name = 't' WHERE id = 1")
    got = _rebase(h, _tail(d, LATER), from_guest=True)
    assert _name(h) == "t" and [(r.kind, r.won) for r in got.disputed] == [("column", "tail")], got


def test_the_comparison_takes_the_tails_own_moment_even_later_than_now(at_base):
    """Спор судится моментом события хвоста как он пришёл; `now` ограничивает только момент, которым перенос пишет
    свои события."""
    h, d = at_base
    h.write("UPDATE toy_dec SET name = 'h' WHERE id = 1")
    d.write("UPDATE toy_dec SET name = 't' WHERE id = 1")
    start = h.store.last_i()
    got = _rebase(h, _tail(d, LATER), from_guest=True, now=Moment(EARLY))
    assert _name(h) == "t" and [(r.kind, r.won) for r in got.disputed] == [("column", "tail")], got
    (ev,) = h.events(start)
    assert when(ev.at) == when(EARLY), f"момент перенесённого позже момента переноса: {ev.at}"


def test_a_moved_decision_from_after_now_is_written_with_the_moment_of_now(at_base):
    h, d = at_base
    d.write("UPDATE toy_dec SET name = 't' WHERE id = 1")
    start = h.store.last_i()
    now = Moment("2998-01-01T00:00:00+00:00")
    _rebase(h, _tail(d, LATER), from_guest=True, now=now)
    (ev,) = h.events(start)
    assert when(ev.at) == when(now), f"момент перенесённого позже момента переноса: {ev.at}"


# ── строки: удаление, снятые, ссылки, уникальность ───────────────────────────

@pytest.mark.parametrize("tail_at,won,stays", [(EARLY, "holder", True), (LATER, "tail", False)])
def test_a_removal_of_a_row_the_holder_changed_goes_to_the_later_decision(at_base, tail_at, won, stays):
    h, d = at_base
    h.write("UPDATE toy_dec SET name = 'h' WHERE id = 1")
    d.write("DELETE FROM toy_dec WHERE id = 1")
    got = _rebase(h, _tail(d, tail_at), from_guest=True)
    assert (_name(h) == "h") is stays, "осталось не позднее решение"
    assert [(r.kind, r.won) for r in got.disputed] == [("delete", won)], got


def test_an_edit_of_a_row_the_holder_removed_is_gone_and_not_brought_back(at_base):
    h, d = at_base
    h.write("DELETE FROM toy_dec WHERE id = 1")
    d.write("UPDATE toy_dec SET name = 't' WHERE id = 1")
    got = _rebase(h, _tail(d, LATER), from_guest=True)
    assert _name(h) is None, "правка хвоста вернула удалённую держателем строку"
    assert [(r.kind, r.won, r.table) for r in got.disputed] == [("gone", "holder", "toy_dec")], got


def test_a_row_pointing_to_a_row_the_holder_removed_is_failed_and_the_rest_commits(at_base):
    h, d = at_base
    h.write("DELETE FROM toy_par WHERE id = 1")           # каскадом снят и ребёнок 1
    d.write("INSERT INTO toy_kid (id, par_id, code) VALUES (9, 1, 'Z')")
    d.write("UPDATE toy_dec SET name = 't' WHERE id = 1")
    got = _rebase(h, _tail(d), from_guest=True)          # фиксация не падает на отложенной проверке ключей
    assert table(h, "toy_kid") == [], "строка-сирота со ссылкой на снятую строку"
    assert [(r.kind, r.table) for r in got.disputed] == [("failed", "toy_kid")], got
    assert _name(h) == "t" and got.moved == 1, "невставшее событие отменило остальной перенос"


def test_an_insert_taking_a_unique_value_of_the_holder_is_a_unique_dispute(at_base):
    h, d = at_base
    h.write("INSERT INTO toy_kid (id, par_id, code) VALUES (6, 1, 'Y')")
    d.write("INSERT INTO toy_kid (id, par_id, code) VALUES (5, 1, 'Y')")
    got = _rebase(h, _tail(d, LATER), from_guest=True)
    assert [r[0] for r in table(h, "toy_kid")] == [1, 6], "второй владелец уникального встал"
    assert [(r.kind, r.won, r.table) for r in got.disputed] == [("unique", "holder", "toy_kid")], got


def test_a_parent_brought_for_its_sole_child_does_not_land_without_it(at_base):
    h, d = at_base
    h.write("INSERT INTO toy_kid (id, par_id, code) VALUES (6, 1, 'Y')")
    d.write("INSERT INTO toy_par (id, name) VALUES (5, 'np')")
    d.write("INSERT INTO toy_kid (id, par_id, code) VALUES (7, 5, 'Y')")
    got = _rebase(h, _tail(d, LATER), from_guest=True)
    assert [r[0] for r in table(h, "toy_par")] == [1], "родитель встал без единственного ребёнка"
    assert ("unique", "toy_kid") in [(r.kind, r.table) for r in got.disputed], got


# ── маски ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("tail_at", [EARLY, LATER])
def test_a_mask_edit_of_both_sides_merges_bit_by_bit_without_a_dispute(at_base, tail_at):
    h, d = at_base
    h.write("UPDATE toy_mask SET reasons = 1 WHERE id = 1")
    d.write("UPDATE toy_mask SET reasons = 2 WHERE id = 1")
    got = _rebase(h, _tail(d, tail_at), from_guest=True)
    assert table(h, "toy_mask", "id, reasons") == [(1, 3)], "маска перенесена заменой, а не побитно"
    assert got.disputed == (), got


def test_a_mask_insert_over_an_existing_key_is_an_edit_not_a_unique_dispute(at_base):
    """Маска без своего номера строки (ключ — строка-владелец): обе стороны завели строку под одним ключом."""
    h, d = at_base
    h.write("INSERT INTO toy_mkey (owner, reasons) VALUES (2, 1)")
    d.write("INSERT INTO toy_mkey (owner, reasons) VALUES (2, 2)")
    got = _rebase(h, _tail(d, LATER), from_guest=True)
    assert table(h, "toy_mkey") == [(2, 3)], "вставка маски по существующему ключу не слита"
    assert got.disputed == (), got


# ── приём, пропуски, отчёт ───────────────────────────────────────────────────

def test_host_data_counter_resets_local_and_missing_tables_are_skipped(tmp_path):
    h, d = _two(tmp_path, holder_guest=True, holder_skip=("toy_extra",))
    d.write("INSERT INTO toy_gw (slot, label) VALUES (1, 'base')")
    d.write("INSERT INTO toy_extra (id, v) VALUES (1, 'x')")
    with d.tx() as cur:
        d.store.counter_op(cur, "month", {"month": "2026-11"})
        d.store.counter_op(cur, "period", {"client_id": 3})
    tail = _tail(d)
    tail.append(JrnEvent(i=tail[-1].i + 1, e=tail[-1].e, t="toy_loc", op="I", k='{"id": 1}', c='{"v": "x"}', at=EARLY))
    start = h.store.last_i()
    got = _rebase(h, tail, from_guest=False)
    assert (got.moved, got.skipped, got.disputed) == (0, 5, ()), got
    assert table(h, "toy_gw") == [] and table(h, "toy_loc") == [], "непереносимое легло"
    assert h.counters.calls == [], "сброс из хвоста повторён счётчиками"
    assert h.events(start) == (), "пропущенное стало событием держателя"


def test_nothing_that_does_not_move_is_lost_silently(at_base):
    h, d = at_base
    for j in (h, d):                                      # второй родитель есть у обеих сторон
        j.write("INSERT INTO toy_par (id, name) VALUES (2, 'q')")
    start = d.store.last_i()
    h.write("DELETE FROM toy_dec WHERE id = 1")
    h.write("DELETE FROM toy_par WHERE id = 1")
    h.write("INSERT INTO toy_kid (id, par_id, code) VALUES (6, 2, 'Y')")
    d.write("UPDATE toy_dec SET name = 't' WHERE id = 1")                        # gone
    d.write("INSERT INTO toy_kid (id, par_id, code) VALUES (9, 1, 'Z')")          # failed
    d.write("INSERT INTO toy_dec (id, name) VALUES (4, 'new')")                   # moved
    d.write("INSERT INTO toy_kid (id, par_id, code) VALUES (5, 2, 'Y')")          # unique
    tail = _tail(d, LATER, start)
    tail.append(JrnEvent(i=tail[-1].i + 1, e=tail[-1].e, t="toy_loc", op="I", k='{"id": 1}', c='{"v": "x"}',
                         at=LATER))                                                 # skipped
    got = _rebase(h, tail, from_guest=True)
    kinds = sorted(r.kind for r in got.disputed)
    assert kinds == ["failed", "gone", "unique"], got
    assert got.moved + got.skipped + len(got.disputed) == len(tail), f"непереносимое пропало без следа: {got}"


def test_the_guests_secret_lands_and_the_bases_does_not(tmp_path):
    h, d = _two(tmp_path, holder_guest=False)
    d.write("INSERT INTO toy_sec (id, name, private_key) VALUES (7, 'dev', 'DUMMY-GUEST-KEY')")
    got = _rebase(h, _tail(d), from_guest=True)
    assert table(h, "toy_sec") == [(7, "dev", "DUMMY-GUEST-KEY")], got
    h2 = make2(tmp_path, "holder2")
    _seed(h2)
    holding(h2)
    _rebase(h2, _tail(d), from_guest=False)
    assert all(r[2] != "DUMMY-GUEST-KEY" for r in table(h2, "toy_sec")), "секрет принят от того, кто не вправе"


def test_the_whole_rebase_rolls_back_with_the_callers_transaction(at_base):
    h, d = at_base
    d.write("UPDATE toy_dec SET name = 't' WHERE id = 1")
    d.write("INSERT INTO toy_dec (id, name) VALUES (2, 'n')")
    start = h.store.last_i()
    with pytest.raises(RuntimeError):
        with h.tx() as cur:
            got = h.store.rebase(cur, _tail(d), from_guest=True, now=NOW)
            assert got.moved == 2, "условие: перенос состоялся"
            raise RuntimeError("шаг автомата сорвался")
    assert table(h, "toy_dec") == [(1, "a")], "перенос пережил откат"
    assert h.events(start) == () and h.store.last_i() == start, "события перенесённого пережили откат"
