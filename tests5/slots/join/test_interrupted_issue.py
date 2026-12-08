"""Выдача команды, прерванная между шагом `link.slot_join(stage)` и записью заявки, и уборка хвостов против идущей
выдачи.

Цена ошибки: агент упал посреди скрипта — линк живого шлюза на ключах токена со штампом сопряжения, записи нет:
обычная сессия запрещена штампом, такт сроков её не видит, слот молча лежит без связи. Исключение не вида
«отказ службы хоста» после `stage` оставляет то же. Такт хвостов, прочитавший «номер свободен» до записи заявки,
снимает линк только что выданной команды — команда выдана, а шлюзу подключаться некуда.
"""
from __future__ import annotations

import logging
import threading

import pytest

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.slots import _tails
from awgbot.core.model import Ran
from awgbot.proto.errors import HostRefusal

from .._make import FIRST_LINK, link_name, link_of
from ._make import UNDO_NEW_FIRST, UNDO_NEW_NEXT, UNDO_REPLACE, link_steps


def _ctx(w):
    return w.built.api._ctx


def _start_links(w) -> None:
    """Шаг старта `slots.links` (как его исполнит ядро после перезапуска агента)."""
    step = next(s for s in w.built.starts if s.name == "slots.links")
    step.run()


def _stamp(w, n: int) -> str:
    link, port, cidr = link_of(n)
    w.low.head(link, port, cidr, joining=True)
    return link


# ── штамп сопряжения без заявки ──────────────────────────────────────────────

def test_a_stamped_link_of_a_slot_without_a_join_gets_its_keys_back_at_start(w):
    w.slot(1)
    link = _stamp(w, 1)
    w.trail.clear()
    _start_links(w)
    assert link_steps(w, link) == [UNDO_REPLACE], "линк слота остался на ключах токена"


def test_the_links_tick_also_returns_a_stamped_link(w):
    w.slot(1)
    link = _stamp(w, 1)
    w.trail.clear()
    w.tick("slots.links")
    assert link_steps(w, link) == [UNDO_REPLACE]


def test_a_stamped_base_link_without_a_row_gets_new_keys(w):
    link = _stamp(w, 1)
    assert link == FIRST_LINK
    w.trail.clear()
    _start_links(w)
    assert link_steps(w, link) == [UNDO_NEW_FIRST], "линк обвязки нового первого слота не сброшен"


def test_a_stamped_link_of_an_open_join_is_not_touched(w):
    w.slot(1)
    w.issue("replace", 1)
    w.trail.clear()
    _start_links(w)
    assert link_steps(w, link_name(1)) == [], "линк живой заявки возвращён тактом"
    assert w.slots.join(1).state == "waiting"


def test_a_link_without_a_stamp_is_not_touched(w):
    w.slot(1)
    w.trail.clear()
    _start_links(w)
    assert link_steps(w, link_name(1)) == []


def test_a_revert_that_had_nothing_to_put_back_is_not_told_as_done(w, caplog):
    """Отложенных конфигов нет: возврат отвечает «нечего» удачей, штамп на месте — предупреждение, не «возвращён»;
    строки слота у линка есть — новых ключей ему не ставят."""
    w.slot(1)
    link = _stamp(w, 1)
    w.host_answer("link.slot_join", lambda **a: Ran(end="ok", how="nothing"))
    w.trail.clear()
    with caplog.at_level(logging.INFO, logger="awgbot.agent.slots"):
        w.tick("slots.links")
    assert link_steps(w, link) == [UNDO_REPLACE], "линку со строкой поставлены новые ключи"
    told = [r.levelno for r in caplog.records if r.funcName == "_unstamp"]
    assert told == [logging.WARNING], "штамп, оставшийся на линке, назван снятым"


def test_a_sweep_reads_the_awg_catalogue_once(w):
    w.slot(1)
    reads: list[int] = []
    w.low.peers.reset("heads").answer_with("heads", lambda: reads.append(1) or list(w.low.heads))
    _tails.sweep(_ctx(w))
    assert len(reads) == 1, "каталог AWG прочитан за ход уборки не один раз"


# ── исключение после `stage` ─────────────────────────────────────────────────

def _boom(**_a):
    raise RuntimeError("DUMMY")


def test_an_exception_after_the_stage_takes_the_link_back(w):
    w.host_answer("link.slot_side", _boom)
    with pytest.raises(Exception):
        w.issue()
    assert link_steps(w, link_name(1)) == [("link.slot_join", "stage"), UNDO_NEW_FIRST], \
        "линк на ключах токена без заявки остался"
    assert w.slots.joins() == []


def test_an_exception_after_the_stage_of_a_replace_reverts_it(w):
    w.slot(1)
    w.trail.clear()
    w.host_answer("link.slot_side", _boom)
    with pytest.raises(Exception):
        w.issue("replace", 1)
    assert link_steps(w, link_name(1)) == [("link.slot_join", "stage"), UNDO_REPLACE]


# ── отказ «исход неизвестен» на `stage` ──────────────────────────────────────

def _stage_then_refused(w, code: str, why: str):
    """Шаг `stage` исполнен (штамп на линке), а ответ — отказ."""
    stage = w._join_step

    def answer(**a):
        got = stage(**a)
        if a["step"] == "stage":
            raise HostRefused(HostRefusal(op="link.slot_join", code=code, why=why))
        return got
    return answer


@pytest.mark.parametrize("code, why", [("timeout", ""), ("unavailable", "io"), ("unavailable", "closed")])
def test_an_unknown_outcome_of_the_stage_takes_the_link_back(w, code, why):
    w.host_answer("link.slot_join", _stage_then_refused(w, code, why))
    with pytest.raises(Exception):
        w.issue()
    assert link_steps(w, link_name(1)) == [("link.slot_join", "stage"), UNDO_NEW_FIRST], \
        "линк со штампом без заявки остался до такта"
    assert w.slots.joins() == []


def test_an_unknown_outcome_of_the_stage_of_a_replace_reverts_it(w):
    w.slot(1)
    w.trail.clear()
    w.host_answer("link.slot_join", _stage_then_refused(w, "timeout", ""))
    with pytest.raises(Exception):
        w.issue("replace", 1)
    assert link_steps(w, link_name(1)) == [("link.slot_join", "stage"), UNDO_REPLACE]


def test_a_plain_refusal_of_the_stage_takes_nothing_back(w):
    w.host_refuse("link.slot_join", "failed", why="exit")
    with pytest.raises(Exception):
        w.issue()
    assert link_steps(w, link_name(1)) == [("link.slot_join", "stage")], "отказ без исполнения шага — возврат"


# ── уборка хвостов против идущей выдачи ──────────────────────────────────────

class _Spy:
    """Замок переходов, сообщающий, что поток уборки дошёл до него."""

    def __init__(self, inner, sweeper: list[int], *hits: threading.Event) -> None:
        self.inner, self.sweeper, self.hits = inner, sweeper, hits

    def acquire(self, *a, **k):
        if self.sweeper and threading.get_ident() == self.sweeper[0]:
            for hit in self.hits:
                hit.set()
        return self.inner.acquire(*a, **k)

    def release(self) -> None:
        self.inner.release()

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *exc) -> None:
        self.release()


def test_the_tail_sweep_does_not_take_the_link_of_a_command_being_issued(w, monkeypatch):
    """Служба хоста держит `stage` (линк со штампом уже лежит, записи заявки ещё нет), такт хвостов идёт в другом
    потоке: он ждёт замок выдачи, а под замком видит заявку — линк команды цел."""
    w.slot(1)
    ctx = _ctx(w)
    sweeper: list[int] = []
    progressed = threading.Event()                        # дошёл до замка либо кончил ход
    spied = threading.Event()                             # дошёл именно до замка
    monkeypatch.setattr(ctx.live, "lock", _Spy(ctx.live.lock, sweeper, progressed, spied))
    stage = w._join_step
    errors: list[BaseException] = []

    def sweep() -> None:
        sweeper.append(threading.get_ident())
        try:
            _tails.sweep(ctx)
        except BaseException as e:                       # noqa: BLE001 — сказать тесту
            errors.append(e)
        finally:
            progressed.set()

    threads: list[threading.Thread] = []

    def held(**a):
        got = stage(**a)
        if a["step"] == "stage":
            t = threading.Thread(target=sweep, daemon=True)
            threads.append(t)
            t.start()
            assert progressed.wait(10), "поток уборки не двинулся"
        return got

    w.host_answer("link.slot_join", held)
    issued = w.issue()
    assert threads and issued.join.slot == 2
    assert spied.is_set(), "уборка кончила ход, не дойдя до замка выдачи (тест не про то)"
    threads[0].join(10)
    assert not threads[0].is_alive() and errors == []
    assert UNDO_NEW_NEXT not in link_steps(w, link_name(2)), "уборка сняла линк выдаваемой команды"
    assert w.slots.join(2).state == "waiting"
    assert w.slots.join_command(2, issued.join.id) == issued.command
