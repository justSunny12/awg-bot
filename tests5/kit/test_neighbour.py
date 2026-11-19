"""Самопроверка подставного соседа по протоколу договора.

Цена ошибки: подставной сосед, который молча отвечает `None` на незаданный вызов, принимает вызов не
по подписи или отдаёт ответ, которого настоящий сосед по договору не отдал бы, делает тест модуля
зелёным на коде, который упадёт при стыковке.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal, Mapping, Protocol

import pytest

from awgbot.agent.access.model import ADMINS, internal, rule
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.proto.codec import SchemaError
from awgbot.proto.errors import ApiError
from awgbot.proto.ops import act, read
from awgbot.proto.types import Max, Min, Port
from tests5.kit import Unprogrammed, fake
from tests5.kit.neighbour import CallPort, fake_call


@dataclass(frozen=True)
class Peer:
    name: Annotated[str, Max(16)]
    port: Port


class Api(Protocol):
    @read
    def peer(self, n: Annotated[int, Min(1)], full: bool = False) -> Peer:
        """Пир по номеру."""

    @act
    def drop(self, n: Annotated[int, Min(1)]) -> int:
        """Убрать пира; ответ — сколько убрано."""


class Hold(Protocol):
    def held(self, what: str) -> bool:
        """Порт: удержано ли."""


class Finish(Protocol):
    """Вызываемый порт: методов без «_» у него нет."""

    def __call__(self, what: str, how: int = 0) -> None: ...


class Plain(Protocol):
    def other(self) -> None: ...


def test_an_unprogrammed_call_fails_the_test_by_the_name_of_the_operation():
    """Незаданный исход — провал с именем операции, а не тихий `None`."""
    api = fake(Api)
    with pytest.raises(Unprogrammed, match=r"peer\(n=3, full=False\)"):
        api.peer(3)
    assert api.calls_of("peer") == [{"n": 3, "full": False}], "неудавшийся вызов не записан"


def test_answers_go_in_order_and_the_last_one_stays():
    api = fake(Api)
    api.answer("drop", 1).answer("drop", 0)
    assert [api.drop(5), api.drop(5), api.drop(6)] == [1, 0, 0], "порядок исходов не соблюдён"
    assert api.ops() == ["drop", "drop", "drop"]


def test_a_call_is_recorded_with_named_arguments_and_signature_defaults():
    """Тест сверяет аргументы по именам — неважно, позиционно их передал модуль или нет."""
    api = fake(Api)
    api.answer("peer", Peer("a", Port(51820)))
    api.peer(1)
    api.peer(n=2, full=True)
    assert api.calls_of("peer") == [{"n": 1, "full": False}, {"n": 2, "full": True}]


def test_a_call_not_by_the_signature_is_refused_before_the_answer():
    api = fake(Api)
    api.answer("drop", 1)
    with pytest.raises(AssertionError, match="не по подписи"):
        api.drop(1, 2)
    with pytest.raises(AssertionError, match="не по подписи"):
        api.drop(m=1)
    assert api.calls_of("drop") == [], "вызов не по подписи записан как состоявшийся"


def test_arguments_of_a_contract_operation_pass_the_wire_codec():
    """Значение вне пределов договора модуль соседу не передаст — и подставной сосед не примет."""
    api = fake(Api)
    api.answer("drop", 1)
    with pytest.raises(AssertionError, match="аргументы не по договору"):
        api.drop(0)


def test_an_answer_out_of_the_contract_is_refused_when_the_test_writes_it():
    """Ответ, которого сосед по договору не отдал бы (порт вне пределов), — ошибка теста."""
    api = fake(Api)
    with pytest.raises(AssertionError, match="ответ не по договору"):
        api.answer("peer", Peer("a", Port(0)))
    with pytest.raises(AssertionError, match="ответ не по договору"):
        api.answer("drop", "one")


def test_a_refusal_is_an_api_error_with_its_data():
    api = fake(Api)
    api.refuse("drop", "failed", {"why": "busy"})
    with pytest.raises(ApiError) as e:
        api.drop(1)
    assert (e.value.name, e.value.data) == ("failed", {"why": "busy"})


def test_an_answer_by_function_gets_the_named_arguments():
    api = fake(Api)
    api.answer_with("drop", lambda n: n * 10)
    assert api.drop(4) == 40


def test_a_port_method_is_not_a_wire_operation_and_may_raise_its_own_error():
    """У порта нет кодека провода: ответ любой формы, исключение — то, что называет его договор."""
    hold = fake(Hold)
    hold.answer("held", True).raises("held", KeyError("DUMMY"))
    assert hold.held("x") is True
    with pytest.raises(KeyError):
        hold.held("x")


def test_a_name_out_of_the_protocol_is_not_there():
    api = fake(Api)
    with pytest.raises(AttributeError):
        api.peers(1)
    with pytest.raises(AttributeError):
        api.answer("peers", 1)


# ── замена заданных исходов ──────────────────────────────────────────────────

def test_an_outcome_added_later_waits_behind_the_given_ones_and_reset_replaces_them():
    """Без `reset` новый ответ встал бы вторым: тест, сменивший ответ соседа, проверял бы прежний."""
    api = fake(Api)
    api.answer("drop", 1)
    assert api.drop(1) == 1
    api.answer("drop", 2)
    assert api.drop(1) == 1, "добавленный исход взят раньше заданного"
    api.reset("drop").answer("drop", 3)
    assert api.drop(1) == 3, "после reset ответ прежний"
    assert len(api.calls_of("drop")) == 3, "reset стёр журнал вызовов"
    api.reset("drop")
    with pytest.raises(Unprogrammed):
        api.drop(1)


def test_reset_of_a_name_out_of_the_protocol_is_not_there():
    with pytest.raises(AttributeError):
        fake(Api).reset("peers")


def test_programmed_says_whether_an_outcome_is_given():
    """Стенд ставит умолчание только незаданной операции: иначе оно встало бы перед ответом теста."""
    api = fake(Api)
    assert api.programmed("drop") is False
    api.answer("drop", 1)
    assert api.programmed("drop") is True
    api.reset("drop")
    assert api.programmed("drop") is False
    with pytest.raises(AttributeError):
        api.programmed("peers")


# ── вызываемый порт ──────────────────────────────────────────────────────────

def test_a_call_port_answers_in_order_and_keeps_the_last():
    port = CallPort("p").answer(1).answer(2)
    assert [port("a"), port("b"), port("c")] == [1, 2, 2]
    assert port.calls == [("a",), ("b",), ("c",)]


def test_a_call_port_without_an_outcome_fails_the_test():
    with pytest.raises(Unprogrammed):
        CallPort("p")(1)


def test_a_call_port_refuses_raises_and_answers_with_a_function():
    assert CallPort("p").answer_with(lambda x, y: x + y)(2, y=3) == 5
    with pytest.raises(ApiError) as e:
        CallPort("p").refuse("failed", {"why": "target_gone"})()
    assert (e.value.name, e.value.data) == ("failed", {"why": "target_gone"})
    with pytest.raises(KeyError):
        CallPort("p").raises(KeyError("x"))()


def test_reset_of_a_call_port_forgets_the_outcomes_and_keeps_the_calls():
    port = CallPort("p").answer(1)
    port(0)
    port.reset().answer(9)
    assert port(0) == 9 and len(port.calls) == 2
    with pytest.raises(Unprogrammed):
        port.reset()(0)


def test_a_call_port_by_a_protocol_checks_the_signature_and_records_by_it():
    """Порт с протоколом принимает вызов только по подписи `__call__` и пишет аргументы в её порядке."""
    port = fake_call(Finish)
    port.answer(None)
    port("x")
    port(how=2, what="y")
    assert port.calls == [("x", 0), ("y", 2)]
    with pytest.raises(AssertionError, match="не по подписи"):
        port("x", 1, 2)
    assert len(port.calls) == 2, "вызов не по подписи записан как состоявшийся"
    assert "Finish" in repr(port)


def test_a_protocol_without_call_is_not_a_call_port():
    with pytest.raises(TypeError):
        fake_call(Plain)


# ── операция в своём процессе с деревом JSON ─────────────────────────────────

class Words(Protocol):
    @act
    @internal
    def say(self, slot: Annotated[int, Min(1)], body: Mapping[str, Json]) -> bool:
        """Слово каналу: тело — дерево JSON (кодек провода его не передаёт)."""

    @act
    @rule(ADMINS)
    def post(self, body: Mapping[str, Json]) -> bool:
        """То же на проводе: такой подписи у операции с адресатами быть не может."""


def test_an_in_process_operation_with_a_json_tree_is_checked_by_parts():
    """Дерево JSON сверяется формой, прочие аргументы и ответ — кодеком: стенду не нужна обёртка мимо кодека."""
    w = fake(Words)
    w.answer("say", True)
    assert w.say(1, {"id": "a1", "n": [1, None, {"ok": True}]}) is True
    assert w.calls_of("say") == [{"slot": 1, "body": {"id": "a1", "n": [1, None, {"ok": True}]}}]
    with pytest.raises(AssertionError, match="не дерево JSON"):
        w.say(1, {"x": 1.5})
    with pytest.raises(AssertionError, match="не дерево JSON"):
        w.say(1, {"x": object()})
    with pytest.raises(AssertionError, match="не по договору"):
        w.say(0, {"id": "a1"})
    with pytest.raises(AssertionError, match="не по договору"):
        w.answer("say", "yes")


def test_a_json_tree_on_the_wire_is_still_a_schema_error():
    """Операция с адресатами ходит по проводу: подпись, которой кодек не передаёт, — ошибка описания, как прежде."""
    w = fake(Words)
    with pytest.raises(SchemaError):
        w.answer("post", True)


# ── операция в своём процессе с типом, который провод не возит ───────────────

EnvLike = Mapping[Literal["a", "b"], str]


@dataclass(frozen=True)
class SnapLike:
    rev: int
    bundle: Mapping[str, str]


class Plumbing(Protocol):
    @act
    @internal
    def apply(self, env: EnvLike, snap: SnapLike | None) -> bool:
        """Словарь с ключами-перечнем и запись со словарём внутри: провод таких не возит."""


def test_an_in_process_operation_with_a_type_the_wire_does_not_carry_is_checked_by_the_kind_of_value():
    """Документ шлюза и снимок едут между модулями одного процесса: подставной сосед принимает их и сверяет вид
    значения — обёртка мимо сверки стенду не нужна."""
    p = fake(Plumbing)
    p.answer("apply", True)
    assert p.apply({"a": "1"}, SnapLike(rev=1, bundle={"k": "v"})) is True
    assert p.apply({"a": "1"}, None) is True
    with pytest.raises(AssertionError, match="не того вида"):
        p.apply(["a"], None)
    with pytest.raises(AssertionError, match="не того вида"):
        p.apply({"a": "1"}, {"rev": 1})
    with pytest.raises(AssertionError, match="не по договору"):
        p.answer("apply", "yes")
