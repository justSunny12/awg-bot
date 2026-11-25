"""Сторона лидера кворума: шаг машины, чьё событие автомату не прошло, остаётся должным и повторяется ближайшим входом.

Цена ошибки: после отказа писателя роли либо базы в срок лишения сервер пишет без кворума ещё срок лишения, а право
записи после такого же отказа возвращается на срок возврата позже цифр.
"""
from __future__ import annotations

import logging

import pytest

from awgbot.agent.reserve.quorum.lead_table import TL
from awgbot.agent.reserve.quorum.sock_model import POLL_S
from tests5.reserve.qsock import _make as sock_make

from ._make import FENCED, LOGGER, ME, T, UNFENCED, make


# ── заготовки ────────────────────────────────────────────────────────────────
def broken(rig, how="role"):
    """Отказ: `role` — писатель роли (падает только переход, пишущий роль), `send` — само событие такта."""
    if how == "role":
        rig.role_fail = True
    else:
        rig.send_fail.add(TL)


def mend(rig):
    rig.role_fail = False
    rig.send_fail.clear()


def owed_fence(tmp_path, how="role"):
    """Срок лишения пришёл, а событие шага не прошло: лишение должно."""
    rig = make(tmp_path).lead()
    rig.shift(T.yes_window_s)
    rig.side.due()
    rig.shift(T.down_s)
    broken(rig, how)
    with pytest.raises(RuntimeError):
        rig.side.due()
    assert rig.state() == "leading" and rig.roles == []
    assert rig.side.role() == "fenced" and rig.side.wait_s() == 0
    assert rig.see("b", w="uns")[0].r == "fenced"
    return rig


def owed_unfence(tmp_path, how="role"):
    """Кворум продержался срок возврата, а событие шага не прошло: возврат должен."""
    rig = make(tmp_path).lead().lose()
    for _ in range(3):
        rig.see(*rig.voters())
        rig.side.due()
        rig.shift(10)
    rig.see(*rig.voters())
    broken(rig, how)
    with pytest.raises(RuntimeError):
        rig.side.due()
    assert rig.state() == "fenced" and rig.data().fenced is not None
    assert rig.side.role() == "fenced", "журнал записи ещё не даёт: лидером с правом записи ответчик себя не зовёт"
    assert rig.see("b")[0].r == "fenced" and rig.side.wait_s() == 0
    return rig


def _fenced_once(rig, at):
    assert rig.state() == "fenced" and rig.roles == [("fenced", "fence_quorum")]
    assert rig.rules().count("T28") == 1
    said = rig.told(FENCED)
    assert len(said) == 1 and dict(said[0].fields) == {"server": ME, "since": at, "yes": 0, "voters": 3}
    assert rig.side.wait_s() is None


# ── лишение ──────────────────────────────────────────────────────────────────
def test_an_owed_fence_is_done_by_the_first_due_after_the_mend(tmp_path):
    """Цена ошибки: сверка после отказа заводит срок лишения заново, и ограждение встаёт на срок лишения позже."""
    rig = owed_fence(tmp_path)
    rig.shift(2)
    mend(rig)
    at = rig.clock.moment()
    rig.side.due()
    _fenced_once(rig, at)


def test_an_owed_fence_is_done_by_the_first_tick_after_the_mend(tmp_path):
    rig = owed_fence(tmp_path)
    rig.shift(2)
    mend(rig)
    at = rig.clock.moment()
    rig.side.tick()
    _fenced_once(rig, at)


def test_an_owed_fence_survives_a_refusal_of_the_event_itself(tmp_path):
    """Цена ошибки: долг помнится только при отказе писателя роли, а отказ базы шаг теряет."""
    rig = owed_fence(tmp_path, "send")
    rig.shift(2)
    mend(rig)
    at = rig.clock.moment()
    rig.side.due()
    _fenced_once(rig, at)


def test_three_refusals_in_a_row_fence_once(tmp_path):
    """Цена ошибки: второй отказ подряд долг снимает либо повтор огораживает дважды."""
    rig = owed_fence(tmp_path)
    rig.shift(1)
    with pytest.raises(RuntimeError):
        rig.side.due()
    assert rig.side.wait_s() == 0 and rig.state() == "leading"
    rig.shift(1)
    with pytest.raises(RuntimeError):
        rig.side.tick()
    assert rig.side.wait_s() == 0 and rig.state() == "leading"
    mend(rig)
    rig.side.due()
    assert rig.state() == "fenced" and rig.rules().count("T28") == 1 and len(rig.told(FENCED)) == 1


# ── возврат ──────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("entry", ["due", "tick"])
def test_an_owed_unfence_is_done_by_the_first_entry_after_the_mend(tmp_path, entry):
    """Цена ошибки: сверка после отказа ограждает машину заново, и право записи возвращается на срок возврата
    позже."""
    rig = owed_unfence(tmp_path)
    rig.shift(2)
    mend(rig)
    getattr(rig.side, entry)()
    assert rig.state() == "leading" and rig.roles[-1] == ("holder", "unfence_quorum")
    assert len(rig.told(UNFENCED)) == 1 and rig.side.role() == "lead"
    assert rig.side.wait_s() == T.yes_window_s - 2, "срок возврата заново не шёл"


def test_an_owed_unfence_by_the_first_quorum_after_the_start(tmp_path):
    """Цена ошибки: стартового состояния у машины уже нет, и вместо «сразу» право записи ждёт срок возврата."""
    rig = make(tmp_path).lead()
    rig.restart()
    rig.side.tick()
    rig.see(*rig.voters())
    broken(rig)
    with pytest.raises(RuntimeError):
        rig.side.tick()
    assert rig.state() == "fenced" and rig.side.role() == "fenced" and rig.side.wait_s() == 0
    mend(rig)
    rig.side.due()
    assert rig.state() == "leading"
    assert rig.roles == [("fenced", "fence_start"), ("holder", "unfence_start")]
    assert not rig.told(FENCED) and not rig.told(UNFENCED)


# ── старт новой машины ───────────────────────────────────────────────────────
def test_an_owed_start_fence_is_retried_by_the_term(tmp_path):
    """Цена ошибки: ограждение старта после отказа ждёт такта — срока у новой машины без проб нет."""
    rig = make(tmp_path).up()
    assert rig.side.wait_s() is None
    broken(rig)
    with pytest.raises(RuntimeError):
        rig.side.tick()
    assert rig.state() == "leading" and rig.side.role() == "fenced" and rig.side.wait_s() == 0
    with pytest.raises(RuntimeError):
        rig.side.due()
    mend(rig)
    rig.side.due()
    assert rig.state() == "fenced" and rig.roles == [("fenced", "fence_start")]
    assert rig.rules()[-1] == "T26" and rig.side.wait_s() is None
    rig.side.due()
    rig.side.tick()
    assert rig.rules().count("T26") == 1


def _made_by_a_probe(tmp_path):
    rig = make(tmp_path).up()
    rig.restart(start=False)
    assert rig.see("b")[0] is not None, "машину завела проба"
    return rig


def test_no_step_is_owed_before_the_first_attempt(tmp_path):
    """Цена ошибки: новая машина должна с создания, и ограждение старта ставит оборот, а не такт."""
    rig = _made_by_a_probe(tmp_path)
    assert rig.side.wait_s() is None
    rig.side.due()
    assert rig.roles == [] and "T26" not in rig.rules()


def test_an_owed_start_fence_is_dropped_by_the_first_quorum(tmp_path):
    """Цена ошибки: лидер, набравший большинство за время отказа, после починки огорожен «стартом»."""
    rig = _made_by_a_probe(tmp_path)
    broken(rig, "send")
    with pytest.raises(RuntimeError):
        rig.side.tick()
    assert rig.side.wait_s() == 0
    rig.see(*rig.voters())
    with pytest.raises(RuntimeError):
        rig.side.due()
    assert rig.side.role() == "lead" and rig.side.wait_s() == T.yes_window_s
    mend(rig)
    rig.side.tick()
    assert rig.state() == "leading" and rig.roles == []
    assert not {"T26", "T28", "T29a", "T29b"} & set(rig.rules())


# ── то, что долгом не становится ─────────────────────────────────────────────
def test_a_tie_is_never_owed(tmp_path):
    """Цена ошибки: несказанная ничья даёт нулевой срок, и оборот шлёт событие каждым шагом."""
    rig = make(tmp_path, gateways=(1,)).lead()
    assert rig.voters() == ("b", "a1")
    rig.see("b")
    rig.see("a1", w="uns")
    broken(rig, "send")
    with pytest.raises(RuntimeError):
        rig.side.tick()
    assert rig.data().tie is None and rig.side.wait_s() == T.yes_window_s
    rig.side.due()
    assert rig.data().tie is None
    mend(rig)
    rig.side.tick()
    tie = rig.data().tie
    assert tie is not None and not tie.told and rig.rules()[-1] == "T46s"


def test_without_refusals_the_term_is_never_zero(tmp_path):
    rig = make(tmp_path).lead()
    assert rig.side.wait_s() == T.yes_window_s
    rig.lose()
    assert rig.side.wait_s() is None


# ── оборотами ────────────────────────────────────────────────────────────────
def test_the_turns_retry_an_owed_fence_without_a_hot_loop(tmp_path, caplog):
    """Цена ошибки: должный шаг крутит оборот без ожидания либо после починки ждёт ещё срок лишения."""
    caplog.set_level(logging.DEBUG, logger=LOGGER)
    rig = make(tmp_path).lead()
    sock = sock_make.make(voters=False, lead=rig.side, clock=rig.clock)
    sock.on_recv = lambda t: rig.shift(t) if t > 0 else None         # время идёт, пока шов ждёт пробу
    term = T.yes_window_s + T.down_s
    broken(rig)
    start = rig.clock.monotonic()
    for _ in range(int(4 * term) + 8):
        if rig.clock.monotonic() - start >= term + 2:
            break
        sock.spin()
    assert rig.clock.monotonic() - start >= term + 2, "время стенда не шло"
    assert rig.state() == "leading" and rig.roles == []
    failed = sock_make.lines(caplog, "sock_turn")
    assert len(failed) == 1 and failed[0][1] == "due", "сбой срока назван раз на эпизод"
    assert sock.waits() and set(sock.waits()) == {POLL_S}, "холостого круга нет"
    mend(rig)
    sock.spin()
    assert rig.state() == "fenced" and rig.roles == [("fenced", "fence_quorum")]
    sock.mark()
    for _ in range(3):
        sock.spin()
    assert sock.waits() == [POLL_S] * 3 and len(sock_make.lines(caplog, "sock_turn")) == 1
