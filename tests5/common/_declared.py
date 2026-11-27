"""Все объявленные настройки агента — `SETTINGS` каждого модуля `model` под `awgbot/agent` и
настройки ядра: то же, что собирает `settings.model.collect` у ролей, но без сборки роли (сервер
ещё не собирается целиком, а раскладка — общая для обеих ролей)."""
from __future__ import annotations

import importlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def declared() -> dict[str, object]:
    from awgbot.agent.settings import model as settings_model
    agent = ROOT / "awgbot" / "agent"
    found: dict[str, object] = {}
    paths = sorted([*agent.rglob("model.py"), *agent.rglob("model/__init__.py")])
    assert len(paths) >= 20, "модули model не найдены — обход устарел"
    for path in paths:
        parts = path.relative_to(ROOT).with_suffix("").parts
        mod = importlib.import_module(".".join(parts[:-1] if parts[-1] == "__init__" else parts))
        for decl in getattr(mod, "SETTINGS", ()):
            assert found.get(decl.key, decl) is decl, f"{decl.key}: два разных объявления"
            found[decl.key] = decl
    for decl in settings_model.KERNEL_SETTINGS:
        found.setdefault(decl.key, decl)
    return found
