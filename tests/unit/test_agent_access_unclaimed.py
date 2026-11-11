"""Права: установка без администратора — код администратора выпускает терминал сервера.

До назначения администратора у привязки терминала (`cli:root`) нет участника, а
значит и роли: без особого правила первый код администратора не мог бы выпустить
никто, и установка без администратора оставалась бы такой навсегда.

Цена ошибки: правило шире, чем нужно, — код администратора выпускает кто-то,
кроме root сервера, либо root без роли при уже назначенном администраторе.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from awgbot.agent.access.ops import Access
from awgbot.agent.access.policy import POLICY, Rule
from awgbot.agent.identity.model import BindingRef
from awgbot.agent.identity.ops import Identity
from awgbot.agent.kernel import tables
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.proto.errors import ApiError
from tests.accessstand import SESSION, Owners, op

pytestmark = pytest.mark.unit


@pytest.fixture
def world(tmp_path: Path):
    kernel = Kernel(tmp_path / "k.db")
    with kernel.tx():
        tables.ensure_identity(kernel.conn())
    ident = Identity(kernel, clock=Clock(), actor=lambda: "cli:root", completes={})
    access = Access(identity=ident, owners=Owners(), snapshot=kernel.snapshot)
    yield ident, access
    kernel.close()


def _why(access: Access, name: str, actor: str | None) -> str | None:
    try:
        access.authorize(SESSION, actor, op(name))
    except ApiError as e:
        return str(e.data["why"])
    return None


def test_the_rule_is_on_the_admin_code_only():
    assert [name for name, rule in POLICY.items() if rule.unclaimed] == ["identity.admin_code"]
    assert Rule().unclaimed is False


def test_the_terminal_issues_the_first_admin_code_while_nobody_is_the_admin(world):
    ident, access = world
    assert ident.admin() is None
    assert _why(access, "identity.admin_code", "cli:root") is None
    for actor in ("telegram:1", "apikey:k7f2aa01", "cli:other", "guest:x", None):
        assert _why(access, "identity.admin_code", actor) == "role", actor
    # прочим операциям терминала правило не помогает: без администратора ключи API не выпускают
    assert _why(access, "identity.apikey_issue", "cli:root") == "role"


def test_once_there_is_an_admin_the_terminal_needs_the_role_like_anyone(world):
    ident, access = world
    ident.admin_put([BindingRef(provider="telegram", subject="1", label="", handle="")])
    assert _why(access, "identity.admin_code", "cli:root") is None        # терминал — привязка администратора
    with ident._store.tx():                                               # терминал ничей: данные со стороны
        ident._store.unbind("cli", "root")
    assert _why(access, "identity.admin_code", "cli:root") == "role"
