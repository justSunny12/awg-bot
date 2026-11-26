"""Сторона кандидата своей линии в отъезде: края держателя машины и правил — данные решения после B06t, признак
подтверждения в теле такта, поколение предложенного состава и опроса, строки журнала держателя, пересоздание машины,
отметка «записано, но не на диске»."""
from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest

from awgbot.agent.quorum.model import Take
from awgbot.agent.reserve.fsm.views import BackView, OutView
from awgbot.agent.reserve.quorum.cand_epoch import DiskFirst
from awgbot.agent.reserve.quorum.qback_facts import QBackCore
from awgbot.agent.reserve.quorum.qback_machine import LOG_GONE, LOG_MADE, QBackMachine, need
from awgbot.agent.reserve.quorum.qback_model import QBackData
from awgbot.agent.reserve.res.model import Seen
from awgbot.agent.wire.pair.st import StQuo
from awgbot.agent.wire.quorum.members import MembersForm
from tests5.reserve.qback._make import FORM, NODES, bt, fire, got, row, snap, taken
from tests5.reserve.qback._side import LOGGER, T, codes, make, mid

BOTH = frozenset({1, 2})
OUT = OutView(state="away", step="", episode="", epoch=0, since=None, due=None, kind=None, why=None,
              tg_checked=False)
BACK = BackView(state="idle", episode="", relay_until=None, forced=False, why=None, can_return=False,
                hold_until=None)
CORE = QBackCore(d=QBackData(), paired=True, side="a", out=OUT, back=BACK, jrn_e=4)


def quo(**kw: Any) -> StQuo:
    return replace(StQuo(l="a", g=1, members=FORM.members, active=True, why=(), port=T.port, tm=T.digits()), **kw)


def sync(m: QBackMachine, now: float, *, said: StQuo | None = None, away: bool = True, own: str = "uns") -> None:
    m.sync(CORE, said if said is not None else quo(), None, away, cast(Any, own), BOTH, now)


# ── правила ──────────────────────────────────────────────────────────────────
def test_b06t_changes_only_the_stage_and_the_confirmed() -> None:
    """Строка B06t: стадия `opened` и подтвердившие — шага; номер круга, узлы, эпоха и обязательства — как были.
    Иначе экран и сверка после открытия возврата видели бы другое решение, чем то, что ушло шлюзам."""
    d = taken(nodes=("a1", "a2", "a3"), ok=("a1",), n=9)
    nxt = fire(row(d), bt(Take(NODES)), snap())
    assert d.taking is not None
    assert got(nxt) == replace(d, taking=replace(d.taking, stage="opened", ok=NODES)), got(nxt)


# ── держатель машины ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("g, second", [(2, False), (3, True)])
def test_proposed_is_compared_with_the_generation_of_the_said_members(g: int, second: bool) -> None:
    """Предложенный состав — вторым ансамблем, только пока его поколение больше поколения действующего из своего
    `st`: иначе машина считала бы по составу, который уже действует либо отставший."""
    said = quo(g=2)
    got_need = need(CORE, said, MembersForm("a", g, ("a", "b", "a1", "a2", "a3")), True)
    assert got_need is not None and (got_need.ens[1] is not None) is second, got_need


def test_gone_is_told_only_when_a_machine_goes(caplog: pytest.LogCaptureFixture) -> None:
    """Строка `qback_gone` — раз на снятие машины: сверки без машины журнал не засоряют."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    m = QBackMachine(mid)
    sync(m, 0.0, away=False)
    sync(m, 1.0, away=False)
    assert codes(caplog) == [], codes(caplog)
    sync(m, 2.0)
    sync(m, 3.0, away=False)
    sync(m, 4.0, away=False)
    assert codes(caplog) == [LOG_MADE, LOG_GONE], codes(caplog)


def test_new_digits_make_a_machine_with_the_same_members_and_own_view(caplog: pytest.LogCaptureFixture) -> None:
    """Машина, пересозданная сменой цифр, получает ансамбли и свой взгляд заново, даже если они прежние: иначе
    новая машина считала бы без шлюзов и без своего голоса."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    m = QBackMachine(mid)
    sync(m, 0.0, own="see")
    assert m.seen(0.0) == Seen(y=1, v=3)
    other = quo(tm=replace(T, up_s=T.up_s + 5).digits())
    sync(m, 1.0, said=other, own="see")
    assert codes(caplog) == [LOG_MADE, LOG_MADE], codes(caplog)          # машина новая
    assert m.seen(1.0) == Seen(y=1, v=3), m.seen(1.0)


# ── сторона над настоящими ядром и движком ───────────────────────────────────
def test_tick_in_confirm_keeps_the_decision_while_the_machine_confirms(tmp_path: Path) -> None:
    """Строка B12r не срабатывает, пока машина ведёт подтверждение: такт `reserve.quorum` в стадии `confirm` не
    снимает решение и не шлёт `qrel` шлюзам, которым только что ушло «забираю»."""
    rig = make(tmp_path).decide()
    assert rig.machine.hold.confirming()
    rig.side.tick()
    rig.pump()
    assert "B12r" not in rig.rules(), rig.rules()
    t = rig.data().taking
    assert t is not None and t.stage == "confirm" and rig.gw("qrel") == []


def test_ask_names_the_generation_of_the_latest_said(tmp_path: Path) -> None:
    """`qask.g` — поколение действующего состава по своему слову на эту сверку, а не по первому услышанному."""
    rig = make(tmp_path)
    rig.side.due()
    rig.said = rig.quo(g=2)
    mark = len(rig.gw("qask"))
    rig.run(T.hold_s + 5, until=lambda: len(rig.gw("qask")) > mark)
    later = rig.gw("qask")[mark:]
    assert later and all(w.g == 2 for _, w in later), later


# ── общее «диск до слова» ────────────────────────────────────────────────────
def test_disk_first_forgets_the_unsynced_mark() -> None:
    """Пары больше нет — отметка «записано, но не на диске» снята: следующий `flush` без новой записи диска не
    трогает и слова не держит (у кандидата линии второй стороны `flush` зовут и без `written`)."""

    class Disk:
        calls = 0

        def to_disk(self) -> None:
            Disk.calls += 1
            raise OSError("DUMMY")

    disk = DiskFirst(cast(Any, Disk()), "x_disk")
    disk.written()
    assert disk.flush() is False and Disk.calls == 1
    disk.forget()
    assert disk.flush() is True and Disk.calls == 1, Disk.calls
