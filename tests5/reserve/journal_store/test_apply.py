"""Применение событий держателя у следующего (`apply`): две базы, решения держателя его SQL → `events_after` →
`apply` у следующего → те же строки.

Цена ошибки: событие, не легшее у следующего, — после переезда пользователи видят на резерве прежние профили и
устройства; применение, захваченное своими триггерами следующего, — его «решения» едут обратно держателю эхом;
применение, отвергнутое запретом, — следование встаёт на первом же событии; повтор пачки, применённый второй раз, —
счётчики сбрасываются дважды; одно невставшее событие, откатившее остальную пачку или оставившее половину, — база
следующего расходится с держателем молча; отметка применения, пережившая пачку, — следующий пишет решения мимо запрета;
секрет основы или чужая строка хоста, принятые от того, кто не вправе их писать, — подмена ключей и слотов второй
стороной.
"""
from __future__ import annotations

import json

import pytest

from awgbot.agent.kernel.errors import WriteHeld
from awgbot.agent.reserve.journal.store.model import Applied, JrnEvent, Lost

from ._make import Jst
from ._make2 import make2, pair, table

AT = "2026-11-19T10:00:00+00:00"


def _state(j: Jst) -> list[tuple]:
    return table(j, "st_toy", "key, value")


def _journal(j: Jst) -> list[tuple]:
    """События журнала базы с разобранными образами: образ держатель пишет как вышло у триггера, применитель —
    канонически."""
    def obj(img: str | None) -> object:
        return None if img is None else json.loads(img)
    return [(ev.i, ev.e, ev.t, ev.op, obj(ev.k), obj(ev.c), obj(ev.o), ev.at) for ev in j.events()]


def _ship(h: Jst, f: Jst, after: int = 0, *, from_guest: bool = False) -> Applied:
    return f.store.apply(h.store.events_after(after, 4096), from_guest=from_guest)


@pytest.fixture
def base_to_guest(tmp_path) -> tuple[Jst, Jst]:
    """Основа держит эпоху, гостевой экземпляр следует."""
    return pair(make2(tmp_path, "main"), make2(tmp_path, "guest", guest=True))


@pytest.fixture
def guest_to_base(tmp_path) -> tuple[Jst, Jst]:
    """Гость держит эпоху, основа следует."""
    return pair(make2(tmp_path, "guest", guest=True), make2(tmp_path, "main"))


def _decide_everything(h: Jst) -> None:
    """Вставка, правка и удаление по каждой захватываемой таблице держателя и ключ состояния."""
    for sql in (
        "INSERT INTO toy_dec (id, name) VALUES (1, 'a'), (2, 'b')",
        "UPDATE toy_dec SET name = 'a2' WHERE id = 1",
        "DELETE FROM toy_dec WHERE id = 2",
        "INSERT INTO toy_mask (id, reasons, note) VALUES (1, 1, 'x'), (2, 4, 'y')",
        "UPDATE toy_mask SET reasons = 3 WHERE id = 1",
        "DELETE FROM toy_mask WHERE id = 2",
        "INSERT INTO toy_rows (id, provider, subject) VALUES (1, 'telegram', 's1'), (2, 'telegram', 's2')",
        "UPDATE toy_rows SET subject = 's1b' WHERE id = 1",
        "DELETE FROM toy_rows WHERE id = 2",
        "INSERT INTO toy_par (id, name) VALUES (1, 'p')",
        "INSERT INTO toy_kid (id, par_id, code) VALUES (1, 1, 'c1')",
        "INSERT INTO st_toy (key, value, updated_at) VALUES ('toy_choice', 'one', '')",
        "UPDATE st_toy SET value = 'two' WHERE key = 'toy_choice'",
    ):
        h.write(sql)


DECISION_TABLES = ("toy_dec", "toy_mask", "toy_rows", "toy_par", "toy_kid")


def test_the_follower_ends_with_the_holders_decisions(base_to_guest):
    h, f = base_to_guest
    _decide_everything(h)
    h.write("INSERT INTO toy_host (id, label) VALUES (1, 'h'), (2, 'g')")
    h.write("UPDATE toy_host SET label = 'h2' WHERE id = 1")
    h.write("DELETE FROM toy_host WHERE id = 2")
    evs = h.store.events_after(0, 4096)
    got = f.store.apply(evs, from_guest=False)
    for t in DECISION_TABLES + ("toy_host",):
        assert table(f, t) == table(h, t), f"{t}: у следующего не строки держателя"
    assert _state(f) == _state(h) == [("toy_choice", "two")], "ключ-решение состояния не доехал"
    assert got.last == evs[-1].i and got.done == len(evs) and got.lost == (), got
    assert f.meta().applied == evs[-1].i, "применённое не поднято до последнего номера"


def test_the_guests_secrets_and_histories_land_at_the_base(guest_to_base):
    h, f = guest_to_base
    h.write("INSERT INTO toy_sec (id, name, private_key) VALUES (1, 'dev', 'DUMMY-PRIVATE-KEY')")
    h.write("INSERT INTO toy_hist (id, what, archived_at) VALUES (1, 'removed', '2026-11-19')")
    got = _ship(h, f, from_guest=True)
    assert got.lost == (), got
    assert table(f, "toy_sec") == [(1, "dev", "DUMMY-PRIVATE-KEY")], "ключ устройства гостя не доехал до основы"
    assert table(f, "toy_hist", "what, archived_at") == [("removed", "2026-11-19")], "история гостя не дописана"


def _far(h: Jst) -> None:
    """Номера держателя далеко впереди номеров следующего: событие, захваченное триггерами следующего, легло бы под
    своим номером рядом с событиями держателя, а не под ними."""
    h.store.bump(100)


def test_applying_is_not_captured_by_the_followers_triggers_nor_refused(base_to_guest):
    """Применённое лежит в журнале следующего событиями держателя — его номерами и эпохой, ничего сверх них."""
    h, f = base_to_guest
    _far(h)
    _decide_everything(h)
    got = _ship(h, f)                                     # отказ запрета поднял бы исключение здесь
    assert got.lost == (), f"запрет следующего отверг применение: {got.lost}"
    assert table(f, "toy_dec") == table(h, "toy_dec") and _state(f) == _state(h), "решения держателя не легли"
    assert _journal(f) == _journal(h), "применение захвачено своими триггерами следующего"
    assert f.store.last_i() == h.store.last_i(), "номера держателя у следующего переиспользуются"


def test_a_batch_with_a_gap_in_its_numbers_still_applies_in_their_order(base_to_guest):
    """Подряд ли номера — забота следования: хранилище кладёт пачку по порядку номеров, `applied` — последний."""
    h, f = base_to_guest
    for n in (1, 2, 3):
        h.write("INSERT INTO toy_dec (id, name) VALUES (?, ?)", (n, f"n{n}"))
    evs = h.store.events_after(0, 4096)
    got = f.store.apply([evs[0], evs[2]], from_guest=False)
    assert (got.last, got.done, got.lost) == (evs[2].i, 2, ()), got
    assert table(f, "toy_dec") == [(1, "n1"), (3, "n3")] and f.meta().applied == evs[2].i
    assert f.store.apply([evs[1]], from_guest=False).done == 0, "номер до применённого после разрыва применён"


def test_after_the_batch_the_follower_is_refused_again(base_to_guest):
    """Отметка применения — только внутри транзакции пачки."""
    h, f = base_to_guest
    h.write("INSERT INTO toy_dec (id, name) VALUES (1, 'a')")
    _ship(h, f)
    with pytest.raises(WriteHeld):
        f.write("UPDATE toy_dec SET name = 'mine' WHERE id = 1")
    assert table(f, "toy_dec") == [(1, "a")]


def test_a_repeated_batch_is_skipped_and_changes_nothing(base_to_guest):
    h, f = base_to_guest
    _decide_everything(h)
    evs = h.store.events_after(0, 4096)
    f.store.apply(evs, from_guest=False)
    before = {t: table(f, t) for t in DECISION_TABLES}, _state(f), f.meta()
    again = f.store.apply(evs, from_guest=False)
    assert again.done == 0 and again.lost == (), "повтор пачки применён второй раз"
    assert ({t: table(f, t) for t in DECISION_TABLES}, _state(f), f.meta()) == before, "повтор изменил базу"


def test_a_batch_overlapping_the_applied_takes_only_the_new_numbers(base_to_guest):
    h, f = base_to_guest
    h.write("INSERT INTO toy_dec (id, name) VALUES (1, 'a')")
    h.write("INSERT INTO toy_dec (id, name) VALUES (2, 'b')")
    first = h.store.events_after(0, 4096)
    f.store.apply(first[:1], from_guest=False)
    h.write("UPDATE toy_dec SET name = 'b2' WHERE id = 2")
    got = f.store.apply(h.store.events_after(0, 4096), from_guest=False)
    assert got.done == 2, "уже применённый номер применён ещё раз или новый пропущен"
    assert table(f, "toy_dec") == [(1, "a"), (2, "b2")]


@pytest.mark.parametrize("op,args", [("period", {"profile": 3}), ("tmerge", {"source": 4, "target": 5}),
                                     ("month", {"month": "2026"})])
def test_a_counter_operation_with_arguments_not_of_its_form_is_refused_by_admission(base_to_guest, op, args):
    """Аргументы операции — имена провода (`client_id`, `src`/`dst`, месяц «ГГГГ-ММ»): иные — отказ приёма одного
    события, порт не зовётся, номер не теряется."""
    h, f = base_to_guest
    with h.tx() as cur:
        h.store.counter_op(cur, op, args)
    h.write("INSERT INTO toy_dec (id, name) VALUES (1, 'a')")
    evs = h.store.events_after(0, 4096)
    got = f.store.apply(evs, from_guest=False)
    assert [(x.i, x.why) for x in got.lost] == [(evs[0].i, "admit")], got
    assert f.counters.calls == [] and table(f, "toy_dec") == [(1, "a")]
    assert f.meta().applied == evs[-1].i


def test_counter_operations_go_to_the_counters_port_in_the_batch_order(base_to_guest):
    h, f = base_to_guest
    with h.tx() as cur:
        h.store.counter_op(cur, "month", {"month": "2026-11"})
    h.write("INSERT INTO toy_dec (id, name) VALUES (1, 'a')")
    with h.tx() as cur:
        h.store.counter_op(cur, "tmerge", {"src": 4, "dst": 5})
        h.store.counter_op(cur, "period", {"client_id": 3})
    for op in ("month_replay", "period_replay", "merge"):
        f.counters.answer(op, None)
    got = _ship(h, f)
    assert f.counters.ops() == ["month_replay", "merge", "period_replay"], "операции над счётчиками не в порядке пачки"
    assert f.counters.calls_of("month_replay") == [{"month": "2026-11"}]
    assert f.counters.calls_of("merge") == [{"source": 4, "target": 5}]
    assert f.counters.calls_of("period_replay") == [{"profile": 3}]
    assert got.lost == () and table(f, "toy_dec") == [(1, "a")], got


def test_a_counter_operation_echoed_by_the_counters_while_applying_is_neither_refused_nor_an_event(base_to_guest):
    """Сброс, повторённый счётчиками у следующего, зовёт обратно `month_reset` — под применением это не решение."""
    h, f = base_to_guest
    _far(h)
    with h.tx() as cur:
        h.store.counter_op(cur, "month", {"month": "2026-11"})
    f.counters.answer_with("month_replay",
                           lambda month: f.store.counter_op(f.kernel.conn().cursor(), "month", {"month": month}))
    got = _ship(h, f)
    assert got.done == 1 and got.lost == (), got
    assert _journal(f) == _journal(h), "сброс, повторённый под применением, стал событием следующего"


def test_one_event_that_does_not_land_is_lost_and_the_rest_of_the_batch_applies(base_to_guest):
    """Отказ одного события — в `lost` его номером и причиной; остальная пачка ложится, половин нет."""
    h, f = base_to_guest
    h.write("INSERT INTO toy_dec (id, name) VALUES (1, 'a')")
    e = h.meta().epoch
    good = h.store.events_after(0, 4096)
    orphan = JrnEvent(i=good[-1].i + 1, e=e, t="toy_kid", op="I", k='{"id": 9}',
                      c='{"par_id": 77, "code": "orphan"}', at=AT)
    after = JrnEvent(i=orphan.i + 1, e=e, t="toy_dec", op="I", k='{"id": 2}', c='{"name": "b"}', at=AT)
    got = f.store.apply(list(good) + [orphan, after], from_guest=False)
    assert got.lost == (Lost(i=orphan.i, t="toy_kid", why="foreign_key"),), got
    assert got.last == after.i and f.meta().applied == after.i, "номер невставшего события потерян"
    assert table(f, "toy_kid") == [], "невставшее событие оставило строку"
    assert table(f, "toy_dec") == [(1, "a"), (2, "b")], "события вокруг невставшего не легли"


def test_a_table_the_follower_does_not_have_is_lost_as_no_table(tmp_path):
    h, f = pair(make2(tmp_path, "main"), make2(tmp_path, "guest", guest=True, skip=("toy_extra",)))
    h.write("INSERT INTO toy_extra (id, v) VALUES (1, 'x')")
    h.write("INSERT INTO toy_dec (id, name) VALUES (1, 'a')")
    evs = h.store.events_after(0, 4096)
    got = f.store.apply(evs, from_guest=False)
    assert got.lost == (Lost(i=evs[0].i, t="toy_extra", why="no_table"),), got
    assert table(f, "toy_dec") == [(1, "a")] and f.meta().applied == evs[-1].i


def test_a_column_the_follower_does_not_have_is_dropped_from_the_event(tmp_path):
    h, f = pair(make2(tmp_path, "main"), make2(tmp_path, "guest", guest=True, narrow=True))
    h.write("INSERT INTO toy_wide (id, name, extra) VALUES (1, 'w', 'more')")
    got = _ship(h, f)
    assert got.lost == (), "колонка, которой у следующего нет, сорвала событие"
    assert table(f, "toy_wide") == [(1, "w")]


def test_a_delete_of_a_row_already_gone_by_a_cascade_of_the_same_batch_is_no_dispute(base_to_guest):
    h, f = base_to_guest
    h.write("INSERT INTO toy_par (id, name) VALUES (1, 'p')")
    h.write("INSERT INTO toy_kid (id, par_id, code) VALUES (1, 1, 'c1'), (2, 1, 'c2')")
    _ship(h, f)
    start = h.store.last_i()
    h.write("DELETE FROM toy_par WHERE id = 1")
    got = _ship(h, f, start)
    assert got.lost == (), "удаление строки, снятой каскадом той же пачки, — спор"
    assert table(f, "toy_par") == [] and table(f, "toy_kid") == []


def test_a_local_row_holding_the_number_of_a_holders_row_gives_the_number_up(base_to_guest):
    """Строка не общая для пары (`cli`) заняла у следующего номер, который держатель дал общей строке."""
    h, f = base_to_guest
    f.write("INSERT INTO toy_rows (id, provider, subject) VALUES (1, 'cli', 'root')")
    h.write("INSERT INTO toy_rows (id, provider, subject) VALUES (1, 'telegram', 's1')")
    got = _ship(h, f)
    assert got.lost == (), got
    rows = table(f, "toy_rows")
    assert (1, "telegram", "s1") in rows, "строка держателя не встала под своим номером"
    assert [r for r in rows if r[1] == "cli"] and all(r[0] != 1 for r in rows if r[1] == "cli"), \
        f"местная строка пропала или не уступила номер: {rows}"


# ── приём по классам: кто что вправе писать ──────────────────────────────────

def test_a_local_table_event_is_refused_by_admission_and_keeps_its_number(base_to_guest):
    h, f = base_to_guest
    e = h.meta().epoch
    evs = [JrnEvent(i=1, e=e, t="toy_loc", op="I", k='{"id": 1}', c='{"v": "x"}', at=AT),
           JrnEvent(i=2, e=e, t="toy_dec", op="I", k='{"id": 1}', c='{"name": "a"}', at=AT)]
    got = f.store.apply(evs, from_guest=False)
    assert got.lost == (Lost(i=1, t="toy_loc", why="admit"),), got
    assert table(f, "toy_loc") == [] and table(f, "toy_dec") == [(1, "a")]
    assert f.meta().applied == 2, "номер отвергнутого события потерян"


def test_a_secret_from_the_base_never_lands(base_to_guest):
    h, f = base_to_guest
    ev = JrnEvent(i=1, e=h.meta().epoch, t="toy_sec", op="I", k='{"id": 1}',
                  c=json.dumps({"name": "dev", "private_key": "DUMMY-FORGED"}), at=AT)
    f.store.apply([ev], from_guest=False)
    assert all(r[2] != "DUMMY-FORGED" for r in table(f, "toy_sec")), "секрет принят не от гостя"


def test_history_from_the_base_never_lands(base_to_guest):
    h, f = base_to_guest
    ev = JrnEvent(i=1, e=h.meta().epoch, t="toy_hist", op="I", k='{"id": 1}',
                  c='{"what": "removed", "archived_at": "2026-11-19"}', at=AT)
    f.store.apply([ev], from_guest=False)
    assert table(f, "toy_hist") == [], "история принята не от гостя"


@pytest.mark.parametrize("op", ["U", "D"])
def test_history_from_the_guest_is_only_an_append(guest_to_base, op):
    h, f = guest_to_base
    f.write("INSERT INTO toy_hist (id, what, archived_at) VALUES (1, 'mine', '2026-11-18')")
    c = '{"what": "rewritten"}' if op == "U" else None
    ev = JrnEvent(i=1, e=h.meta().epoch, t="toy_hist", op=op, k='{"id": 1}', c=c, at=AT)
    got = f.store.apply([ev], from_guest=True)
    assert got.lost == (Lost(i=1, t="toy_hist", why="admit"),), got
    assert table(f, "toy_hist") == [(1, "mine", "2026-11-18")], "правка или чистка истории событием легла"


def test_host_data_from_the_guest_is_refused(guest_to_base):
    h, f = guest_to_base
    ev = JrnEvent(i=1, e=h.meta().epoch, t="toy_host", op="I", k='{"id": 1}', c='{"label": "forged"}', at=AT)
    got = f.store.apply([ev], from_guest=True)
    assert got.lost == (Lost(i=1, t="toy_host", why="admit"),), got
    assert table(f, "toy_host") == []


# ── точка расхождения и применение ───────────────────────────────────────────

def test_after_a_repoint_the_events_up_to_the_new_point_are_skipped(base_to_guest):
    h, f = base_to_guest
    for n in range(1, 5):
        h.write("INSERT INTO toy_dec (id, name) VALUES (?, ?)", (n, f"n{n}"))
    with f.tx() as cur:
        assert f.store.repoint(cur, 3, why="fresh_st") is True
    got = _ship(h, f)
    assert got.done == 1 and table(f, "toy_dec") == [(4, "n4")], "события до новой точки применены"
    with f.tx() as cur:
        assert f.store.repoint(cur, 2, why="fresh_st") is False, "точка переставлена поверх применённого"
    assert f.meta().fork == 3 and f.meta().applied == 4
