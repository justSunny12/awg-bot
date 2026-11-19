"""Исполнитель действия `GuestSay` движка: вызов стороны гостя по имени метода и аргументам; исход —
`effect:guest_<op>` (у `tg` тело — `GuestTold`), гость не ответил — исхода нет (действие остаётся в очереди)."""
from __future__ import annotations

import pytest

from awgbot.agent.reserve.fsm.table import Event, GuestSay
from awgbot.agent.reserve.guest.ctl.api import GuestSide
from awgbot.agent.reserve.right.model import GuestTold
from tests5.kit import fake

from ._make import HOSTED, link, over, say_executor


def _guest() -> object:
    side = fake(GuestSide)
    for op in ("state", "tg", "take_tg", "tg_retake", "blocks", "quorum", "takeover", "jrn", "stop"):
        side.answer(op, None)
    return side


def test_tg_said_to_the_guest_is_the_outcome_with_what_was_said() -> None:
    """Цена ошибки: автомат `right` не получает исход `effect:guest_tg` с тем, что сказано, — повторяет `tg{go}` без
    конца или считает, что гостю сказали «не здесь», когда сказали «можно ставить»."""
    side = _guest()
    run = say_executor(over(side))
    out = run(GuestSay(op="tg", args={"go": True, "foreign": False}), "right:ep1:3:0")
    assert side.calls_of("tg") == [{"go": True, "foreign": False}], "гостю сказано не то, что в действии"
    assert isinstance(out, Event), f"исход не событием: {out!r}"
    assert out.kind == "effect:guest_tg", f"имя исхода не то: {out.kind!r}"
    assert out.body == GuestTold(go=True, foreign=False), f"тело исхода не то: {out.body!r}"


def test_tg_foreign_is_told_back_in_the_outcome() -> None:
    """Цена ошибки: «вебхук не здесь» (`foreign`) теряется в исходе — строка `right` думает, что гостю разрешено
    ставить вебхук на чужой адрес."""
    side = _guest()
    out = say_executor(over(side))(GuestSay(op="tg", args={"go": False, "foreign": True}), "right:ep1:4:0")
    assert out is not None and out.body == GuestTold(go=False, foreign=True), f"тело исхода не то: {out!r}"


@pytest.mark.parametrize(("op", "args"), [("take_tg", {}), ("tg_retake", {}), ("stop", {}),
                                          ("takeover", {"rearm": True}), ("state", {"s": HOSTED})])
def test_other_words_give_effect_guest_op_with_the_method_answer(op: str, args: dict[str, object]) -> None:
    """Цена ошибки: исход действия носит не то имя — автомат-владелец не узнаёт, что слово гостю ушло, и действие
    повторяется по расписанию движка вечно."""
    side = _guest()
    out = say_executor(over(side))(GuestSay(op=op, args=args), f"in:ep1:{op}:0")
    assert len(side.calls_of(op)) == 1, f"гостю не сказано {op!r} ровно один раз"
    assert out is not None and out.kind == f"effect:guest_{op}", f"имя исхода не то: {out!r}"
    assert out.body is None, f"тело исхода не ответ метода (None): {out.body!r}"


@pytest.mark.parametrize("error", [ConnectionError("нет связи"), BrokenPipeError("закрыт")])
def test_no_answer_from_the_guest_is_no_outcome(error: BaseException) -> None:
    """Цена ошибки: при недоступном госте исполнитель отдаёт исход — движок закрывает действие, `tg{go}` гостю больше
    не повторяется, и после переподключения гость вебхук не ставит."""
    side = _guest()
    side.reset("tg").raises("tg", error)
    out = say_executor(over(side))(GuestSay(op="tg", args={"go": True, "foreign": False}), "right:ep1:5:0")
    assert out is None, f"при недоступном госте есть исход: {out!r}"


def test_over_a_closed_channel_there_is_no_outcome_and_nothing_reaches_the_guest() -> None:
    """Цена ошибки: то же через настоящий конец канала: гость ушёл, а действие закрыто исходом."""
    ln = link()
    ln.guest_conn.close()
    out = say_executor(ln.host_end)(GuestSay(op="take_tg", args={}), "in:ep1:7:0")
    assert out is None, f"при закрытом канале есть исход: {out!r}"
    assert ln.guest.calls == []


def test_over_a_live_channel_the_word_reaches_the_guest_and_the_outcome_is_given() -> None:
    """Цена ошибки: исполнитель отдаёт исход, а слово до гостя не доходит (сказано мимо канала)."""
    ln = link()
    out = say_executor(ln.host_end)(GuestSay(op="tg", args={"go": True, "foreign": False}), "right:ep2:1:0")
    ln.pump_guest()
    assert ln.guest.calls == [("tg", {"go": True, "foreign": False})], f"гостю дошло не то: {ln.guest.calls}"
    assert out is not None and out.kind == "effect:guest_tg"
