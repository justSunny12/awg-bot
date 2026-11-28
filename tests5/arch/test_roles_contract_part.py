"""Сторож договорной части сборки ролей: `agent/roles/__init__.py` не импортирует сборок модулей.

Договорную часть пакета (порядки ролей, объявления модулей, `Site`, `Assembled`) берут провод и ядро агента; сборки
модулей (`<модуль>.build`) — только файлы функций ролей (`server.py`, `gateway.py`). Сторож импортов считает сборкой
каждый файл пакета `roles`, поэтому `__init__` этим правилом не охраняется — охраняет этот сторож.

Цена ошибки: провод или ядро, импортируя договорную часть, тянут исполнение всех модулей обеих ролей; импорт по
кругу (`roles` → сборка модуля → `roles`) всплывает только при старте процесса.
"""
from __future__ import annotations

from pathlib import Path

from tests5.kit.arch import PKG, imports

CONTRACT_PART = PKG / "agent" / "roles" / "__init__.py"


def module_builds(path: Path, src: str | None = None) -> list[str]:
    """Сборки модулей агента, которые файл импортирует: цель `awgbot.agent.….build` или путь внутри неё."""
    return sorted({t for t in (i.target for i in imports(path, src))
                   if t.startswith("awgbot.agent.") and (t.endswith(".build") or ".build." in t)})


def test_the_contract_part_of_the_roles_imports_no_module_build():
    found = module_builds(CONTRACT_PART)
    assert not found, "договорная часть сборки ролей импортирует сборку модуля: " + ", ".join(found)


def test_the_guard_sees_its_file_and_a_planted_build_import():
    src = CONTRACT_PART.read_text(encoding="utf-8")
    assert "awgbot.agent.access.api" in {i.target for i in imports(CONTRACT_PART, src)}, "обход не видит импортов"
    planted = src + ("\nfrom awgbot.agent.slots import build as slots_build\n"
                     "def _late():\n    from awgbot.agent.notify.mail.build import NAME\n    return NAME\n")
    assert module_builds(CONTRACT_PART, planted) == ["awgbot.agent.notify.mail.build", "awgbot.agent.slots.build"]
