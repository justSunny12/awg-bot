"""Сторож политики прав: таблица закрыта в обе стороны и сходится с сигнатурами.

- у каждой операции каждого модуля агента с договором (`awgbot/agent/**/api.py`,
  класс `Api`) есть запись в `POLICY`, и записей о несуществующих операциях нет;
- запись с правилом владения или с видом цели называет аргумент, и такой
  параметр есть у операции, с целым типом;
- роли, поставщики и правило владения — из слов договора.

Цена ошибки: операция без записи закрыта всем — модуль, добавивший её, узнаёт об
этом только от людей; запись о снятой операции — права живут дольше операции и
достаются той, что придёт под тем же именем; аргумент цели, которого нет в
сигнатуре или который не номер, — правило владения отказывает всем, кроме
администратора, а журнал пишет действие без цели.
"""
from __future__ import annotations

import importlib
import inspect
import re
import sys
import typing
from pathlib import Path

import pytest

from awgbot.agent.access.model import Owning, RoleName, Via
from awgbot.agent.access.policy import POLICY, Rule
from awgbot.proto.ops import act, ops_of, read
from tests.archkit import PKG, ROOT, module_name

pytestmark = pytest.mark.unit

AGENT = PKG / "agent"
ROLE_WORDS = frozenset(typing.get_args(RoleName))
VIA_WORDS = frozenset(typing.get_args(Via))
OWNING_WORDS = frozenset(typing.get_args(Owning))
_WORD = re.compile(r"[a-z][a-z0-9_]*")              # вид цели — кодовое слово, оно же начало строки журнала


def contracts(root: Path = AGENT, base: Path = ROOT) -> dict[str, type]:
    """Модуль агента (`identity`, `reserve.pair`) → его класс `Api`; ядро — не модуль."""
    out: dict[str, type] = {}
    for path in sorted(root.rglob("api.py")):
        rel = path.parent.relative_to(root).parts
        if not rel or rel[0] == "kernel":
            continue
        api = getattr(importlib.import_module(module_name(path, base)), "Api", None)
        if isinstance(api, type):
            out[".".join(rel)] = api
    return out


def operations(found: dict[str, type]) -> dict[str, typing.Callable[..., object]]:
    return {f"{module}.{name}": fn for module, api in found.items() for name, fn in ops_of(api, module).items()}


def _whole(tp: object) -> bool:
    if typing.get_origin(tp) is typing.Annotated:
        tp = typing.get_args(tp)[0]
    return tp is int


def problems(policy: typing.Mapping[str, Rule], ops: typing.Mapping[str, typing.Callable[..., object]]) -> list[str]:
    out = [f"{name}: операция без записи политики — закрыта всем" for name in sorted(set(ops) - set(policy))]
    out += [f"{name}: запись о несуществующей операции" for name in sorted(set(policy) - set(ops))]
    for name, rule in sorted(policy.items()):
        if not rule.roles <= ROLE_WORDS:
            out.append(f"{name}: роли не из договора {sorted(rule.roles - ROLE_WORDS)}")
        if not rule.via <= VIA_WORDS:
            out.append(f"{name}: поставщики не из договора {sorted(rule.via - VIA_WORDS)}")
        if rule.owning not in OWNING_WORDS:
            out.append(f"{name}: правило владения {rule.owning!r} не из договора")
        if rule.target and _WORD.fullmatch(rule.target) is None:
            out.append(f"{name}: вид цели {rule.target!r} — не слово")
        if rule.owning == "none" and not rule.target:
            continue
        if not rule.arg:
            out.append(f"{name}: правило владения или вид цели без аргумента цели")
            continue
        fn = ops.get(name)
        if fn is None:
            continue
        params = inspect.signature(fn).parameters
        hints = typing.get_type_hints(fn, include_extras=True)
        if rule.arg not in params:
            out.append(f"{name}: аргумента {rule.arg!r} нет в сигнатуре")
        elif not _whole(hints.get(rule.arg)):
            out.append(f"{name}: аргумент {rule.arg!r} — не целое ({hints.get(rule.arg)!r})")
    return out


def test_the_policy_names_every_operation_of_every_agent_contract_and_nothing_else():
    found = contracts()
    assert {"identity", "access"} <= set(found), "сторож не видит договоров агента"
    assert problems(POLICY, operations(found)) == []


# ── сторож видит то, что должен ─────────────────────────────────────────────

class _Api:
    @read
    def show(self, profile: typing.Annotated[int, "x"]) -> int: ...

    @act
    def drop(self, device: int, note: str) -> bool: ...

    @act
    def rename(self, name: str) -> bool: ...


def _ops() -> dict[str, typing.Callable[..., object]]:
    return operations({"things": _Api})


GOOD = {"things.show": Rule(roles=frozenset({"user"}), owning="profile", arg="profile", target="profile"),
        "things.drop": Rule(roles=frozenset({"admin"}), owning="device", arg="device"),
        "things.rename": Rule()}


def test_a_good_policy_passes():
    assert problems(GOOD, _ops()) == []


@pytest.mark.parametrize("edit, word", [
    ({"things.rename": None}, "без записи"),
    ({"things.gone": Rule()}, "несуществующей"),
    ({"things.drop": Rule(owning="device")}, "без аргумента"),
    ({"things.rename": Rule(target="profile")}, "без аргумента"),
    ({"things.drop": Rule(owning="device", arg="dev")}, "нет в сигнатуре"),
    ({"things.drop": Rule(owning="device", arg="note")}, "не целое"),
    ({"things.rename": Rule(owning="profile", arg="name")}, "не целое"),
    ({"things.rename": Rule(roles=frozenset({"root"}))}, "роли"),
    ({"things.rename": Rule(via=frozenset({"ssh"}))}, "поставщики"),
    ({"things.drop": Rule(owning="slot", arg="device")}, "владения"), 
    ({"things.show": Rule(owning="profile", arg="profile", target="профиль")}, "не слово"),
])
def test_the_guard_catches_each_mistake(edit, word):
    policy = dict(GOOD)
    for name, rule in edit.items():
        if rule is None:
            policy.pop(name)
        else:
            policy[name] = rule
    found = problems(policy, _ops())
    assert len(found) == 1 and word in found[0], found


def test_the_scan_finds_nested_contracts_and_skips_the_kernel(tmp_path, monkeypatch):
    root = tmp_path / "pkgx"
    for rel in ("", "agent", "agent/kernel", "agent/one", "agent/two", "agent/two/sub", "agent/three"):
        (root / rel).mkdir(parents=True, exist_ok=True)
        (root / rel / "__init__.py").write_text("")
    for rel in ("agent/kernel", "agent/one", "agent/two/sub"):
        (root / rel / "api.py").write_text("class Api:\n    pass\n")
    (root / "agent/three/api.py").write_text("Api = 1\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    try:
        assert set(contracts(root / "agent", tmp_path)) == {"one", "two.sub"}
    finally:
        for name in [m for m in sys.modules if m == "pkgx" or m.startswith("pkgx.")]:
            del sys.modules[name]
