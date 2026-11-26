"""Что сборка называет соседям сторон кандидата: отметку удержания пробе своего голосующего (её ставит держатель
машины кандидата), сроки сторон кандидата ожиданию оборота долгой задачи, оба автомата кандидата движку — по одному
разу."""
from __future__ import annotations

from typing import Any

import pytest

from awgbot.agent.reserve.fsm.machines import TableError
from awgbot.agent.reserve.quorum import cand_table, qback_table
from awgbot.agent.reserve.quorum.sock_model import POLL_S
from awgbot.agent.wire.quorum import probe as probe_wire
from tests5.reserve.qbuild._make import Bench, make, watched
from tests5.reserve.qbuild.test_server_cand import ready, voting

_pw: Any = probe_wire
LIMIT = 120                                      # секунд стенда на взгляд «вижу» своего голосующего


@pytest.fixture(autouse=True)
def _watched(caplog):
    yield from watched(caplog)


def answering(b: Bench) -> list[Any]:
    """Её ответчик отвечает на каждую пробу своего голосующего о её сервере; ответ — перечень ушедших проб."""
    sent: list[Any] = []
    seams = [s for s in b.seams if s.purpose == "quo_probe"]
    assert seams, "сокет своего голосующего о её сервере не открыт"
    for seam in seams:
        queue: list[Any] = []

        def send(data: bytes, to: Any, queue: list[Any] = queue) -> bool:
            p = _pw.Probe.parse(data)
            sent.append(p)
            queue.append((_pw.Reply(p.l, p.g, p.e, "lead", p.s, 1, 3).encode(), to))
            return True

        def recv(timeout: float, queue: list[Any] = queue) -> Any:
            return queue.pop(0) if queue else None

        seam.dgram.reset("send").answer_with("send", send)
        seam.dgram.reset("recv").answer_with("recv", recv)
    return sent


def seeing(b: Bench, sent: list[Any], *, until: Any) -> None:
    for _ in range(LIMIT):
        b.rig.shift(1)
        b.turn()
        b.q.tick()
        if until():
            return
    raise AssertionError(f"за {LIMIT} с не дождались: пробы {[(p.w, p.h) for p in sent[-3:]]}")


# ── отметка удержания ────────────────────────────────────────────────────────
def test_the_own_probe_carries_the_hold_mark_while_the_candidate_holds(tmp_path, caplog):
    """Цена ошибки: свой голосующий видит её бот, а проба идёт без отметки удержания — её лидер огораживается, пока
    я вижу, и голос за неё теряется."""
    b = voting(ready(make(tmp_path)))
    sent = answering(b)
    seeing(b, sent, until=lambda: any(p.w == "see" and p.h for p in sent))
    peer = b.q.peer()
    assert peer is not None and peer.candidate is not None, "машина кандидата есть: отметку ставит её держатель"


def test_without_the_candidate_machine_the_own_probe_has_no_hold_mark(tmp_path, caplog):
    """Цена ошибки: отметка удержания ставится без машины кандидата — её лидер верит обязательству, которого никто
    не держит."""
    b = voting(make(tmp_path))
    sent = answering(b)
    seeing(b, sent, until=lambda: sum(p.w == "see" for p in sent) >= 3)
    assert b.q.peer() is not None and b.q.peer().candidate is None, "её состава нет — машины кандидата нет"
    assert [p.h for p in sent if p.w == "see"] == [False] * sum(p.w == "see" for p in sent)


# ── сроки сторон кандидата ───────────────────────────────────────────────────
def waited(b: Bench) -> float:
    """Сколько оборот долгой задачи прождал на сокете ответчика (ожидание стенда двигает его часы на свой срок)."""
    before = b.mono()
    b.turn()
    return b.mono() - before


@pytest.mark.parametrize("door", ["cand", "qback"])
def test_a_side_deadline_shortens_the_wait_of_the_long_task_turn(tmp_path, caplog, monkeypatch, door):
    """Цена ошибки: срок машины кандидата ждёт шага оборота — решение о переезде опаздывает на каждом сроке."""
    b = make(tmp_path).enable().confirm()                # держатели подтверждены: ответчик слушает
    for _ in range(3):
        b.turn()
    plain = waited(b)
    assert 0.25 < plain <= POLL_S, "без сроков сторон кандидата оборот ждёт дольше их срока"
    monkeypatch.setattr(getattr(b.built, door), "wait_s", lambda: 0.25)
    assert waited(b) == pytest.approx(0.25)
    monkeypatch.setattr(getattr(b.built, door), "wait_s", lambda: None)
    assert waited(b) == pytest.approx(plain), "ждать нечего — прежний срок оборота"


# ── автоматы кандидата у движка ──────────────────────────────────────────────
@pytest.mark.parametrize("table", [cand_table, qback_table], ids=["quorum_cand", "quorum_back"])
def test_the_candidate_machine_is_named_to_the_engine_by_the_build(tmp_path, caplog, table):
    """Цена ошибки: автомат кандидата не назван движку (переход и чтение соседей падают) либо назван дважды."""
    b = make(tmp_path)
    reader: Any = None                                   # факты читаются только переходом
    with pytest.raises(TableError, match="уже зарегистрирован"):
        b.rig.engine.register(table.spec(reader, b.rig.clock.clock), view=table.view)
