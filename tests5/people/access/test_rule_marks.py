"""Пометка правила на операции договора и сбор таблицы правил роли (`access.model.rule`, `table`).

Цена ошибки: операция без правила или с правилом, не сходящимся с подписью, попадает на провод с правами,
которых никто не назвал, — действие с пустым входом открывается терминалу, `@internal` с ролью — всем с
этой ролью, цель по несуществующему аргументу не проверяется вовсе. Сборка роли обязана отказать до
старта, а не пустить операцию «как получится».
"""
from __future__ import annotations

from typing import Protocol

import pytest

from awgbot.agent.access.model import (ADMINS, ANY, CHAT, EVERYONE, ON_HOST, TERMINAL, USERS, DeviceId, ProfileId,
                                       Rule, RuleMissing, RuleWrong, internal, rule, rule_of, table)
from awgbot.proto.ops import act, read


def test_the_mark_is_the_rule_of_the_operation_and_the_table_names_it_by_module_and_op():
    class Api(Protocol):
        @act
        @rule(USERS, owning="owned", arg="device", via=CHAT, target="device")
        def rename(self, device: DeviceId, name: str) -> int: ...

        @read
        @rule(ADMINS)
        def state(self) -> int: ...

    want = Rule(roles=USERS, owning="owned", arg="device", via=CHAT, target="device")
    assert rule_of(Api.rename) == want, "пометка дала не то правило"
    assert table({"devices": Api}) == {"devices.rename": want, "devices.state": Rule(roles=ADMINS)}, \
        "таблица называет операцию не «модуль.операция» или теряет её правило"


def test_internal_is_a_rule_with_nobody_and_no_entry():
    class Api(Protocol):
        @act
        @internal
        def tick(self) -> None: ...

    got = table({"toy": Api})["toy.tick"]
    assert got.roles == frozenset() and not got.anyone and got.via == ANY, "«для своих» открыто кому-то с провода"


def test_an_unmarked_operation_is_refused_by_the_table():
    """Операция без пометки — сборка не собирается: открыть операцию, не назвав прав, нельзя."""
    class Api(Protocol):
        @read
        @rule(ADMINS)
        def fine(self) -> int: ...

        @act
        def forgotten(self) -> None: ...

    assert rule_of(Api.forgotten) is None
    with pytest.raises(RuleMissing) as e:
        table({"toy": Api})
    assert "toy.forgotten" in str(e.value), "отказ не называет операцию без правила"


def _wrong(build) -> None:
    with pytest.raises(RuleWrong) as e:
        table({"toy": build()})
    assert "toy." in str(e.value), "отказ не называет «модуль.операция»"


def test_arg_that_is_not_a_parameter_is_wrong():
    def build():
        class Api(Protocol):
            @act
            @rule(USERS, owning="profile", arg="profle", via=CHAT)
            def drop(self, profile: ProfileId) -> None: ...
        return Api
    _wrong(build)


@pytest.mark.parametrize("field", ["owning", "target"])
def test_owning_or_target_without_arg_is_wrong(field):
    def build():
        kw = {"owning": "profile"} if field == "owning" else {"target": "profile"}

        class Api(Protocol):
            @act
            @rule(USERS, via=CHAT, **kw)
            def drop(self, profile: ProfileId) -> None: ...
        return Api
    _wrong(build)


def test_fenced_on_a_read_is_wrong():
    """Чтения ограждение не закрывает — признак «можно при ограждении» на чтении ничего не значит."""
    def build():
        class Api(Protocol):
            @read
            @rule(ADMINS, fenced=True)
            def state(self) -> int: ...
        return Api
    _wrong(build)


def test_anyone_together_with_roles_is_wrong():
    def build():
        class Api(Protocol):
            @act
            @rule(ADMINS, anyone=True, via=CHAT)
            def claim(self) -> None: ...
        return Api
    _wrong(build)


@pytest.mark.parametrize("who", ["roles", "anyone"])
def test_an_action_from_the_wire_with_an_empty_entry_is_wrong(who):
    """Пустой вход у действия — «через любого»: снятие перечней входа открыло бы терминалу действия чата."""
    def build():
        kw = {"anyone": True} if who == "anyone" else {}
        roles = () if who == "anyone" else (USERS,)

        class Api(Protocol):
            @act
            @rule(*roles, **kw)
            def rename(self) -> None: ...
        return Api
    _wrong(build)


@pytest.mark.parametrize("kw", [
    {"via": CHAT}, {"unclaimed": True}, {"fenced": True}, {"owning": "profile", "arg": "profile"},
    {"target": "profile", "arg": "profile"},
], ids=["via", "unclaimed", "fenced", "owning", "target"])
def test_an_internal_operation_with_entry_or_target_is_wrong(kw):
    """«Для своих» без ролей: названный вход или цель значат, что автор хотел открыть её кому-то."""
    def build():
        class Api(Protocol):
            @act
            @rule(**kw)
            def tick(self, profile: ProfileId) -> None: ...
        return Api
    _wrong(build)


def test_unclaimed_on_an_action_without_the_terminal_is_wrong():
    """`unclaimed` открывает операцию терминалу хоста; действие только из чата терминал не слышит."""
    def build():
        class Api(Protocol):
            @act
            @rule(ADMINS, via=CHAT, unclaimed=True)
            def code(self) -> None: ...
        return Api
    _wrong(build)


@pytest.mark.parametrize("via", [TERMINAL, ON_HOST])
def test_unclaimed_on_an_action_with_the_terminal_is_right(via):
    class Api(Protocol):
        @act
        @rule(ADMINS, via=via, unclaimed=True)
        def code(self) -> None: ...

    assert table({"toy": Api})["toy.code"].unclaimed is True


def test_unclaimed_on_a_read_through_anyone_is_right():
    """Пустой вход чтения терминал включает: «назначен ли администратор» — чтение для любого входа."""
    class Api(Protocol):
        @read
        @rule(ADMINS, unclaimed=True)
        def admin(self) -> int: ...

    assert table({"toy": Api})["toy.admin"].unclaimed is True


def test_a_read_with_an_empty_entry_and_a_target_is_right():
    class Api(Protocol):
        @read
        @rule(EVERYONE, owning="self", arg="profile")
        def get(self, profile: ProfileId) -> int: ...

    assert table({"toy": Api})["toy.get"].via == ANY
