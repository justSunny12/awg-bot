"""Сборка роли отдаёт каждому модулю выпускающего с его именем; собранная роль поднимается в строгом режиме.

Очередь сверяет владельца записи каталога на месте выпуска по имени модуля, под которым сборка роли отдала вид
(`Queue.emitter_of`), — значит, имя должно быть ровно именем модуля на проводе.
"""
from __future__ import annotations

from types import ModuleType
from typing import Any

import pytest

from awgbot.agent.kernel.events import KERNEL, EmitError

from ._make import ROLE_MODULES, assemble


def _watch_bases(role: str, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Основания, с которыми функция роли зовёт сборку каждого модуля: имя модуля на проводе → `base`."""
    seen: dict[str, Any] = {}
    for value in vars(ROLE_MODULES[role]).values():
        if not (isinstance(value, ModuleType) and value.__name__.endswith(".build")
                and callable(getattr(value, "build", None))):
            continue
        name = value.__name__.removeprefix("awgbot.agent.").removesuffix(".build")

        def wrapped(base: Any, *args: Any, _real: Any = value.build, _name: str = name, **kw: Any) -> Any:
            seen[_name] = base
            return _real(base, *args, **kw)
        monkeypatch.setattr(value, "build", wrapped)
    return seen


@pytest.mark.parametrize("role", ["server", "gateway"])
def test_each_module_gets_the_emitter_of_its_own_name(tmp_path, monkeypatch, role):
    bases = _watch_bases(role, monkeypatch)
    rig = assemble(tmp_path, monkeypatch, role)
    assert len(bases) >= (20 if role == "server" else 18), "сборки модулей не перехвачены"
    wrong = {name: base.events.owner for name, base in bases.items() if base.events.owner != name}
    assert wrong == {}, "вид выпускающего не по имени модуля"
    assert set(bases) <= {m.name for m in rig.assembled.modules}, "сборка без собранного модуля того же имени"
    assert KERNEL not in bases, "модуль с именем ядра"


@pytest.mark.parametrize("role", ["server", "gateway"])
def test_the_base_the_agent_process_hands_to_the_role_is_the_kernel_view(tmp_path, role):
    from awgbot.agent import main
    from tests5.process._agent import conf_of
    core = main._open(conf_of(tmp_path, str(tmp_path), role))
    try:
        assert core.base.events.owner == KERNEL
    finally:
        core.kernel.close()


@pytest.mark.parametrize("role", ["server", "gateway"])
def test_in_the_strict_assembly_a_module_cannot_emit_a_record_of_another(tmp_path, monkeypatch, role):
    bases = _watch_bases(role, monkeypatch)
    assemble(tmp_path, monkeypatch, role)
    with pytest.raises(EmitError, match="kernel"):
        bases["updates"].events.emit("evt_health_startup_remarks", "", {"remarks": [], "mark": "0"})
