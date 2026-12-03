"""Разделы бота для сторожей формы и «диалог жив»: каталог `bot/handlers/<роль>/<раздел>/` и одноимённые
`bot/keyboards/<раздел>/`, `render/<раздел>/`. Перебор один на оба сторожа: раздел, который увидел один, видит и
другой."""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

SHARED = frozenset({"common", "notify"})            # помощники раздела: не экраны


@dataclass(frozen=True)
class Section:
    role: str
    name: str
    packs: dict[str, Path]                            # h — обработчики, k — клавиатуры, r — слова
    prefix: dict[str, str]

    @property
    def handlers(self) -> set[str]:
        return {f.stem for f in mods(self.packs["h"])}

    @property
    def screens(self) -> set[str]:
        return self.handlers - SHARED


def mods(d: Path) -> list[Path]:
    """Модули пакета без `__init__`; пакета нет — пусто."""
    return sorted(f for f in d.glob("*.py") if f.stem != "__init__") if d.is_dir() else []


def sections(root: Path) -> Iterator[Section]:
    top = root / "awgbot/bot/handlers"
    for role in sorted(p for p in top.iterdir() if p.is_dir() and p.name != "__pycache__"):
        for sec in sorted(p for p in role.iterdir() if p.is_dir() and p.name != "__pycache__"):
            yield Section(role.name, sec.name,
                          {"h": sec, "k": root / "awgbot/bot/keyboards" / sec.name, "r": root / "awgbot/render" / sec.name},
                          {"h": f"awgbot.bot.handlers.{role.name}.{sec.name}", "k": f"awgbot.bot.keyboards.{sec.name}",
                           "r": f"awgbot.render.{sec.name}"})


def screens_by_name(root: Path) -> dict[str, set[str]]:
    """Экраны раздела по имени — объединением у всех ролей: раздел общий, обработчики — свои у роли."""
    out: dict[str, set[str]] = {}
    for s in sections(root):
        out.setdefault(s.name, set()).update(s.screens)
    return out


__all__ = ["SHARED", "Section", "mods", "screens_by_name", "sections"]
