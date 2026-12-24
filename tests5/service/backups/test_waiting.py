"""Копии такта, отданные на доставку: запись в базе одной транзакцией с выпуском, нити событий копии, долг
вытесненной, перезапуск.

Цена ошибки: после перезапуска агента до доставки та же месячная копия снимается и шлётся снова (или копия по
отметке шлётся вторым файлом); за время простоя бота копии копятся в очереди десятками; свежая копия вытесняет
ждущую, а месяц или отметка той так и остаются не закрытыми; частичная копия без базы вытесняет полную; выпуск
упал, а запись осталась — копия месяца больше не снимается никогда; запись приехала из копии к пустой очереди и
держит месяц вечно.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from awgbot.agent.backups import _archive
from awgbot.agent.backups._ctx import Live
from awgbot.agent.kernel.events import Ack
from awgbot.proto import events_load
from tests5.kit import FakeClock, kernel_db
from tests5.service.kernel import _make as kernel_make

from ._make import PHRASE

KEY = "backup_waiting"


def done(b) -> list:
    return b.events.of("evt_backup_done")


def month_due(b) -> None:
    b.st.tick("backups.monthly")
    b.st.clock.shift(days=31)


def primed(b) -> None:
    """Полная копия кнопкой снята: дальше изменение — против неё."""
    b.phrase(PHRASE)
    b.api.make()
    b.st.tick("backups.event")


def marked_copy(b, host: str = "vpn2.example.org") -> str:
    """Изменение отмечено и созрело: копия по отметке снята; ответ — момент отметки."""
    b.w.server_host = host
    b.st.tick("backups.event")
    mark = b.api.state().event_at
    assert mark is not None, "изменение не отмечено (тест не про то)"
    b.st.clock.shift(minutes=11)
    b.st.tick("backups.event")
    return str(mark)


def waiting(b) -> dict:
    return b.api._ctx.store.get_json(KEY)


def restart(b) -> None:
    """Память процесса модуля — новая (перезапуск агента): база та же."""
    object.__setattr__(b.api._ctx, "live", Live())


def copies(b) -> int:
    return len(_archive.copies(b.dir))


def ticks(b) -> None:
    for _ in range(3):
        b.st.clock.shift(minutes=6)
        for name in ("backups.catchup", "backups.monthly", "backups.event"):
            b.st.tick(name)


# ── перезапуск до доставки ───────────────────────────────────────────────────

def test_a_waiting_monthly_copy_is_not_made_again_after_a_restart(b):
    b.phrase(PHRASE)
    month_due(b)
    b.st.tick("backups.monthly")
    assert len(done(b)) == 1 and copies(b) == 1
    restart(b)
    ticks(b)
    assert len(done(b)) == 1, "после перезапуска ждущая месячная копия выпущена снова"
    assert copies(b) == 1, "после перезапуска ждущая месячная копия снята снова"
    assert waiting(b)["full"]["month"] == "2026-02"


def test_a_waiting_copy_by_the_mark_is_not_made_again_after_a_restart(b):
    primed(b)
    marked_copy(b)
    assert len(done(b)) == 1 and copies(b) == 2
    restart(b)
    ticks(b)
    assert len(done(b)) == 1, "после перезапуска ждущая копия по отметке выпущена снова"
    assert copies(b) == 2, "после перезапуска ждущая копия по отметке снята снова"


# ── вытеснение и долг вытесненной ────────────────────────────────────────────

def test_a_new_mark_while_the_copy_waits_makes_a_new_copy_that_takes_its_place(b):
    primed(b)
    first_mark = marked_copy(b)
    first = done(b)[0].fields["at"]
    b.st.clock.shift(minutes=1)
    second_mark = marked_copy(b, "vpn3.example.org")
    assert second_mark != first_mark and len(done(b)) == 2, "новая отметка при ждущей копии не сняла новую"
    second = done(b)[1].fields["at"]
    assert waiting(b) == {"full": {"at": second, "mark": second_mark}}
    b.api.delivered(second)
    assert b.api.state().event_at is None and waiting(b) == {}
    b.api.delivered(first)
    assert b.api.state().event_at is None and waiting(b) == {}, "доставка вытесненной что-то изменила"


def test_a_copy_by_the_mark_after_a_waiting_monthly_copy_closes_the_month_too(b):
    primed(b)
    month_due(b)
    b.st.tick("backups.monthly")
    marked_copy(b)
    entry = waiting(b)["full"]
    assert entry["month"] == "2026-02" and entry.get("mark"), "долг вытесненной месячной не унаследован"
    b.api.delivered(done(b)[-1].fields["at"])
    assert b.api.state().last_month == "2026-02", "доставка копии по отметке не закрыла месяц вытесненной"
    assert b.api.state().event_at is None


def _mark_then_month(b) -> str:
    primed(b)
    month_due(b)
    mark = marked_copy(b)
    b.st.tick("backups.monthly")
    assert len(done(b)) == 2, "месячная копия при ждущей копии по отметке не снята"
    assert waiting(b)["full"] == {"at": done(b)[-1].fields["at"], "month": "2026-02", "mark": mark}
    return mark


def test_a_delivered_monthly_copy_closes_the_mark_it_inherited(b):
    _mark_then_month(b)
    b.api.delivered(done(b)[-1].fields["at"])
    assert b.api.state().last_month == "2026-02" and b.api.state().event_at is None


def test_a_refused_monthly_copy_with_an_inherited_mark_closes_both(b):
    _mark_then_month(b)
    b.ack("backups.refused", "evt_backup_done", dict(done(b)[-1].fields))
    assert b.api.state().last_month == "2026-02" and b.api.state().event_at is None
    assert waiting(b) == {}


def test_a_partial_copy_waits_beside_the_full_one_and_carries_its_own_debt(b, monkeypatch):
    primed(b)
    month_due(b)
    b.st.tick("backups.monthly")
    full = done(b)[-1].fields["at"]

    def refuse(path):
        raise OSError(28, "DUMMY: no space left on device")
    monkeypatch.setattr(b.st.kernel, "copy_to", refuse)
    mark = marked_copy(b)
    partial = b.events.of("evt_backup_partial")
    assert len(partial) == 1
    got = waiting(b)
    assert set(got) == {"full", "partial"}, "частичная копия вытеснила полную"
    assert got["partial"] == {"at": partial[0].fields["at"], "mark": mark}
    b.api.delivered(partial[0].fields["at"])
    assert b.api.state().last_month == "2026-01", "доставка частичной закрыла месяц полной"
    b.api.delivered(full)
    assert b.api.state().last_month == "2026-02"


# ── выпуск упал ──────────────────────────────────────────────────────────────

def test_a_failed_emission_leaves_no_record_and_the_next_tick_makes_the_copy(b, monkeypatch):
    b.phrase(PHRASE)
    month_due(b)

    def boom(*a, **kw):
        raise RuntimeError("DUMMY")
    # своя подмена снимается одна: `undo()` снял бы и подмены стенда и автофикстур (дешёвое растяжение ключа)
    with monkeypatch.context() as m:
        m.setattr(b.st.events, "emit", boom)
        with pytest.raises(RuntimeError):
            b.st.tick("backups.monthly")
        assert waiting(b) == {}, "запись копии осталась без её события"
    b.st.tick("backups.monthly")
    assert len(done(b)) == 1 and waiting(b)["full"]["month"] == "2026-02"


# ── очередь: нити копий ──────────────────────────────────────────────────────

TG = "telegram"


def _fields(at: str) -> dict:
    return {"at": at, "names": ["awg-backup-DUMMY.tar.gpg"], "mailed": False, "gateways": [], "labels": [],
            "offline": [], "offline_seen": [], "offline_keep": [], "why": [], "why_slots": [], "why_labels": []}


def test_the_queue_keeps_one_full_and_one_partial_copy_and_acks_the_fresh_one(tmp_path):
    kernel = kernel_db(tmp_path / "a.db")
    try:
        clock = FakeClock()
        q = kernel_make.queue(kernel, clock.clock, catalog=events_load.load_all())
        got: list[str] = []
        q.on_ack("backups.delivered", Ack(lambda row: got.append(str(row.fields["at"]))))
        q.on_ack("backups.refused", Ack(lambda row: None))
        ev = q.emitter_of("backups")
        first, = ev.emit("evt_backup_done", "", _fields("2026-01-15T12:00:00+03:00"))
        second, = ev.emit("evt_backup_done", "", _fields("2026-01-15T12:30:00+03:00"))
        partial, = ev.emit("evt_backup_partial", "", _fields("2026-01-15T12:40:00+03:00"))
        rows, _ = q.waiting(TG, digest=False)
        assert [r.seq for r in rows] == [second, partial], "ждут не одна полная и одна частичная"
        state = {r.seq: r.state for r in q.recent(10)}
        assert state[first] == "replaced"
        assert q.settle(TG, [first], "delivered") == 0 and got == [], "вытесненная строка подтверждена"
        assert q.settle(TG, [second], "delivered") == 1
        assert got == ["2026-01-15T12:30:00+03:00"]
    finally:
        kernel.close()


# ── реестр ───────────────────────────────────────────────────────────────────

def test_the_process_memory_of_waiting_copies_is_gone():
    root = Path(__file__).resolve().parents[3] / "awgbot"
    words = re.compile(r"event_sent|live\.months|live\.events|EVENT_FILE|backup_event_file")
    # опись ключей 4.2.0 и перечень остающихся у программы переноса: прежнее имя в них — факт
    listed = {root / "upgrade42" / "catalog" / "state.py", root / "upgrade42" / "rules" / "st_service.py"}
    found = [str(p.relative_to(root)) for p in root.rglob("*") if p.suffix in (".py", ".toml") and p not in listed
             and words.search(p.read_text(encoding="utf-8"))]
    assert found == [], f"память процесса о ждущих копиях осталась: {found}"
