"""Строка эпохи хранилища журнала: `meta`, `line`, `load`, `save`.

Цена ошибки: `save` движка перетирает роль, эпоху или держателя тем, что лежало в строке автомата, — база, уже
уступившая эпоху второй стороне, снова считает себя держателем, и два писателя пишут решения под одним номером;
`load` отдаёт автомату не ту роль, что записана, — автомат журнала принимает решения по чужому состоянию; чтение
строки эпохи пишет в базу — каждый экран и такт кворума стоит коммита и будит чужие такты; база без таблиц журнала
роняет чтение вместо признака `absent` — процесс открытия не отличает «не размечено» от поломки.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from awgbot.agent.reserve.fsm.table import Due, Row
from awgbot.agent.reserve.journal.model import JrnData
from awgbot.proto.types import Moment

from ._make import following, holding, make

AT = Moment("2026-11-19T10:00:00+03:00")


def _row(**kw: object) -> Row:
    base = Row(machine="jrn_meta", state="following", step="send", episode="", epoch=99, rev=5, entered=AT,
               due=Due(at=Moment("2026-11-19T10:05:00+03:00"), mono=12.5, boot="boot-1"), tries=2, why="lag",
               data=JrnData(holder="peer", fence=("quorum",), applied=77, acked=66, capture=False, dropped_e=9,
                            dropped_n=4, keep_told=True, dropped_told=3))
    return replace(base, **kw)  # type: ignore[arg-type]


# ── meta ─────────────────────────────────────────────────────────────────────

def test_a_fresh_base_holds_its_own_epoch_without_fences(main):
    """Восстановленная или новая база стартует держателем: иначе сервер без пары не пишет ни одного решения."""
    m = main.meta()
    assert (m.holder, m.role, m.fence, m.absent) == ("self", "holder", (), False), m


def test_meta_with_the_callers_cursor_reads_the_same_row(main):
    holding(main)
    with main.tx() as cur:
        inside = main.store.meta(cur)
    assert inside == main.meta(), "строка эпохи в транзакции вызывающего и чтением ядра разошлись"


def test_reading_the_epoch_row_commits_nothing(main):
    """Чтение строки эпохи — на каждом такте и экране: коммит на чтение будил бы чужие такты."""
    holding(main)
    before = main.kernel.commits
    main.meta()
    main.store.line()
    with main.kernel.snapshot():
        main.meta()
    assert main.kernel.commits == before, "чтение строки эпохи закоммитило запись"


def test_a_base_without_journal_tables_is_absent_not_an_error(tmp_path):
    """Признак — по сверке `sqlite_master`, а не по тексту ошибки базы."""
    j = make(tmp_path, "bare", journal=False)
    m = j.meta()
    assert m.absent is True, m


def test_the_line_is_stable_and_survives_a_rebuild(tmp_path):
    """Линия помечает события, пачки и слова журнала: смена её между вызовами — записи второй стороны не откроются."""
    from awgbot.agent.reserve.journal.store import build as store_build

    from ._make import registry

    j = make(tmp_path, "main")
    first = j.store.line()
    assert isinstance(first, str) and len(first) <= 16, repr(first)
    assert j.store.line() == first, "линия сменилась между двумя чтениями"
    again = store_build.build(j.kernel, registry(), j.counters, str(j.keep_dir), guest=False)
    assert again.line() == first, "пересборка над той же базой сменила линию"


# ── load / save ──────────────────────────────────────────────────────────────

def test_load_of_another_machine_key_is_none(main):
    with main.tx() as cur:
        assert main.store.load(cur, "out") is None
        assert main.store.load(cur, "quorum_lead") is None


def test_load_before_the_first_save_is_none(main):
    """Строки автомата ещё нет (движок заводит начальную своим `save`), даже если строка эпохи уже есть."""
    holding(main)
    with main.tx() as cur:
        assert main.store.load(cur, "jrn_meta") is None


def test_load_gives_the_role_and_epoch_as_written(main):
    """Движок видит состояние автомата журнала ровно как роль журнала в строке эпохи — и после смены роли."""
    with main.tx() as cur:
        main.store.save(cur, _row())
    following(main)
    m = main.meta()
    with main.tx() as cur:
        row = main.store.load(cur, "jrn_meta")
    assert row is not None and row.machine == "jrn_meta"
    assert (row.state, row.epoch) == (m.role, m.epoch), (row, m)


def test_save_keeps_its_own_fields_and_never_touches_role_epoch_holder_or_fence(main):
    """Строка автомата несёт чужую роль, эпоху, держателя и причины — `save` их не пишет, `load` отдаёт записанное."""
    holding(main)
    m = main.meta()
    with main.tx() as cur:
        main.store.save(cur, _row())
    assert main.meta() == m, "save изменил строку эпохи"
    with main.tx() as cur:
        row = main.store.load(cur, "jrn_meta")
    assert row is not None
    assert (row.state, row.epoch) == (m.role, m.epoch), "save записал роль или эпоху из строки автомата"
    assert (row.step, row.rev, row.entered, row.due, row.tries, row.why) == (
        "send", 5, AT, Due(at=Moment("2026-11-19T10:05:00+03:00"), mono=12.5, boot="boot-1"), 2, "lag"), row
    data = row.data
    assert isinstance(data, JrnData), type(data)
    assert (data.keep_told, data.dropped_told) == (True, 3), "свои поля автомата не сохранились"
    assert (data.holder, data.fence, data.applied, data.acked, data.capture) == (
        m.holder, m.fence, m.applied, m.acked, m.capture), "поля строки эпохи в данных — не из строки эпохи"
    assert (data.dropped_e, data.dropped_n, data.cut) == (m.dropped_e, m.dropped_n, m.cut)


def test_save_without_due_clears_the_due(main):
    with main.tx() as cur:
        main.store.save(cur, _row())
    with main.tx() as cur:
        main.store.save(cur, _row(due=None, step=""))
    with main.tx() as cur:
        row = main.store.load(cur, "jrn_meta")
    assert row is not None and (row.due, row.step) == (None, ""), row


def test_save_rolls_back_with_the_callers_transaction(main):
    """Переход автомата атомарен: откат транзакции перехода оставляет прежнюю строку."""
    with main.tx() as cur:
        main.store.save(cur, _row(step="one"))
    with pytest.raises(RuntimeError):
        with main.tx() as cur:
            main.store.save(cur, _row(step="two", rev=6))
            raise RuntimeError("переход сорвался")
    with main.tx() as cur:
        row = main.store.load(cur, "jrn_meta")
    assert row is not None and (row.step, row.rev) == ("one", 5), row
