"""Разделы бота для сторожей формы и «диалог жив»: каталог `bot/handlers/<роль>/<раздел>/`, у раздела нескольких
ролей — `bot/handlers/<раздел>/`, и одноимённые `bot/keyboards/<раздел>/`, `render/<раздел>/`. Перебор один на оба сторожа: раздел, который увидел один, видит и
другой."""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

ROLES = frozenset({"admin", "client"})              # каталоги ролей: разделы внутри
SHARED = frozenset({"common", "notify"})            # помощники раздела: не экраны


@dataclass(frozen=True)
class Section:
    role: str                                         # пусто — раздел нескольких ролей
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


def _packs(d: Path) -> list[Path]:
    """Каталоги с модулями: каталог из одного `__pycache__` (след снятого пакета) — не раздел."""
    return sorted(p for p in d.iterdir() if p.is_dir() and p.name != "__pycache__" and any(p.rglob("*.py")))


def _section(root: Path, role: str, d: Path) -> Section:
    where = f"{role}.{d.name}" if role else d.name
    return Section(role, d.name,
                   {"h": d, "k": root / "awgbot/bot/keyboards" / d.name, "r": root / "awgbot/render" / d.name},
                   {"h": f"awgbot.bot.handlers.{where}", "k": f"awgbot.bot.keyboards.{d.name}",
                    "r": f"awgbot.render.{d.name}"})


def sections(root: Path) -> Iterator[Section]:
    top = root / "awgbot/bot/handlers"
    for d in _packs(top):
        if d.name not in ROLES:
            yield _section(root, "", d)
            continue
        for sec in _packs(d):
            yield _section(root, d.name, sec)


def screens_by_name(root: Path) -> dict[str, set[str]]:
    """Экраны раздела по имени — объединением у всех ролей: раздел общий, обработчики — свои у роли."""
    out: dict[str, set[str]] = {}
    for s in sections(root):
        out.setdefault(s.name, set()).update(s.screens)
    return out


__all__ = ["ROLES", "SHARED", "Section", "mods", "screens_by_name", "sections"]
