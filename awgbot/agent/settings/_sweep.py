"""_sweep.py — сверка файлов настроек с объявлениями: что из файлов принять.

Действует принятое значение. Значение под объявленным ключом принимается, если прошло вид и
пределы объявления и проверку владельца ключа (`Owners.checked`); не прошло — ключ работает на
прежнем принятом значении процесса (при первой сверке прежнего нет — на умолчании объявления).
Незнакомый ключ (под ним нет объявления) не действует. Файл, не разобранный целиком, не меняет ни
одного своего ключа. Что не принято, названо администратору событием, когда перечень непринятого изменился
(у неразобранного файла — с местом ошибки разбора: другая неудачная починка — другой перечень); файл не
переписывается — что написал человек, остаётся видно и правится руками.

Ключ, который человек убрал из разобранного файла, возвращается к умолчанию объявления — как
прежде, когда чтение без ключа отдавало умолчание.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Callable, Final, Mapping, Sequence

from awgbot.agent.kernel.conf import Table
from awgbot.agent.settings import _parse
from awgbot.agent.settings.needs import Owners
from awgbot.agent.settings.model import FlawWhy, Setting
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.settings")

_MISS: Final = object()

Memo = tuple[tuple[object, object], frozenset[str]]   # память о ключе: (принятое, файл принятого), где не принято


@dataclass(frozen=True)
class Flaw:
    """Строка события: файл части, ключ (пусто — файл не разобран), почему, что записано."""
    file: str
    key: str
    why: FlawWhy
    value: str

    def item(self) -> dict[str, str]:
        return {"file": self.file, "key": self.key, "why": self.why, "value": self.value}


@dataclass(frozen=True)
class Swept:
    """Итог сверки: принятые изменившиеся ключи (с `hot`), не принятое."""
    changed: tuple[str, ...]
    flaws: tuple[Flaw, ...]


class Sweeper:
    """Сверка каталога с объявлениями роли; помнит принятое и не принятое этого процесса."""

    def __init__(self, decls: Mapping[str, Setting[object]], table: Table, owners: Callable[[], Owners]) -> None:
        self._decls: Final = decls
        self._table: Final = table
        self._owners: Final = owners
        self._lock: Final = threading.Lock()
        self._accepted: dict[str, object] = {}         # ключ → принятое из файла (с какого файла — ниже)
        self._from: dict[str, str] = {}                # ключ → файл, где принятое лежало
        self._refused: dict[str, set[str]] = {}     # файл → ключи, чьё значение в нём не принято
        self._swept = False                            # первая сверка процесса прошла
        self._seen: dict[str, dict[str, object]] | None = None   # содержимое файлов, прочитанное последней сверкой

    # ── что помнит процесс ───────────────────────────────────────────────────

    def refused(self, key: str) -> bool:
        with self._lock:
            return any(key in keys for keys in self._refused.values())

    def written(self, key: str, value: object, file: str) -> None:
        """Записанное операцией — сразу принятое: снимает отметку «не принято»."""
        with self._lock:
            for keys in self._refused.values():
                keys.discard(key)
            self._accepted[key] = value
            self._from[key] = file

    def memo(self, key: str) -> Memo:
        """Снимок памяти о ключе — для `revert` (откат записи операцией)."""
        with self._lock:
            refused = frozenset(name for name, keys in self._refused.items() if key in keys)
            return (self._accepted.get(key, _MISS), self._from.get(key, _MISS)), refused

    def revert(self, key: str, memo: Memo) -> None:
        """Память о ключе — как в снимке `memo`: записанное операцией откатилось."""
        (accepted, origin), refused = memo
        with self._lock:
            if accepted is _MISS or not isinstance(origin, str):
                self._accepted.pop(key, None)
                self._from.pop(key, None)
            else:
                self._accepted[key], self._from[key] = accepted, origin
            for name, keys in self._refused.items():
                keys.discard(key)
            for name in refused:
                self._refused.setdefault(name, set()).add(key)

    # ── проверка одного значения ─────────────────────────────────────────────

    def accept_one(self, decl: Setting[object], held: object) -> tuple[object, FlawWhy | None]:
        """Значение файла под объявленным ключом: (значение вида объявления, причина отказа)."""
        try:
            value = _parse.from_file(decl, held)
        except _parse.Bad as bad:
            return None, _parse.flaw_of(bad)
        return self._owner(decl, value)

    def _owner(self, decl: Setting[object], value: object) -> tuple[object, FlawWhy | None]:
        try:
            checked = self._owners().checked(decl.key, _parse.word_of(value))
        except ApiError:
            return None, "owner"
        except Exception:                                # noqa: BLE001 — проверка владельца не роняет сверку
            log.exception("проверка владельца ключа %s отказала", decl.key)
            return None, "owner"
        return (value if checked is None else checked), None

    def _plain(self, key: str, value: object) -> bool:
        """У ключа нет проверки владельца (`checked` отвечает `None`)."""
        try:
            return self._owners().checked(key, _parse.word_of(value)) is None
        except Exception:                                # noqa: BLE001 — отказ — значит проверка есть
            return False

    # ── сверка ───────────────────────────────────────────────────────────────

    def stale(self) -> bool:
        """Файлы уже не те, что прочла последняя сверка. Сверки ещё не было — нет: её сделает шаг старта."""
        now = _snapshot(self._table.files())
        with self._lock:
            return self._seen is not None and self._seen != now

    def sweep(self) -> Swept:
        """Проверка владельца читает действующие значения соседних ключей (ящик почты — его
        серверы): ключи без проверки принимаются раньше, чем идут проверки владельцев."""
        contents = self._table.files()
        broken = self._table.broken()
        marks = self._table.marks()
        parsed: dict[str, tuple[str, object]] = {}
        flaws: list[Flaw] = []
        refused: dict[str, set[str]] = {}
        for name, keys in contents.items():
            refused[name] = set()
            for key, held in keys.items():
                decl = self._decls.get(key)
                if decl is None or decl.secret:
                    flaws.append(Flaw(name, key, "unknown", _clip(held)))
                    continue
                if held is None:
                    continue                             # пустое значение — как ключа нет
                try:
                    parsed[key] = (name, _parse.from_file(decl, held))
                except _parse.Bad as bad:
                    flaws.append(Flaw(name, key, _parse.flaw_of(bad), _clip(held)))
                    refused[name].add(key)
        plain = {k: v for k, (_, v) in parsed.items() if self._plain(k, v)}
        self._table.accept(plain)
        accepted: dict[str, object] = dict(plain)
        origin: dict[str, str] = {k: parsed[k][0] for k in plain}
        for key, (name, value) in parsed.items():
            if key in plain:
                continue
            final, why = self._owner(self._decls[key], value)
            if why is not None:
                flaws.append(Flaw(name, key, why, _clip(contents[name][key])))
                refused[name].add(key)
                continue
            accepted[key], origin[key] = final, name
        for name in sorted(broken):
            flaws.append(Flaw(name, "", "file", _where(marks.get(name, ()))))
        with self._lock:
            prev = dict(self._accepted)
            for key, file in list(self._from.items()):
                if file in contents and key not in origin and key not in refused[file]:
                    del self._accepted[key], self._from[key]        # убран из разобранного файла —
                    accepted[key] = self._decls[key].default        # работает умолчание
            for key, file in origin.items():
                self._accepted[key], self._from[key] = accepted[key], file
            for name in contents:
                self._refused[name] = refused[name]                  # сломанный файл — прежние отметки
            first, self._swept = not self._swept, True
            self._seen = _snapshot(contents)
        changed = tuple(k for k, v in accepted.items() if prev.get(k, self._decls[k].default) != v)
        absent: tuple[str, ...] = ()
        if first:
            # Ключ без `hot`, которого в принятом нет, держит умолчание старта против правки руками: иначе первое его
            # появление в файле после старта вступило бы в силу сразу — у читателей настройки новое значение, у того,
            # кто взял её при старте (пояс исполнителя расписания), — прежнее. Запись самой программы (операция,
            # развёртывание) умолчание старта заменяет: её делает тот, кто значение сразу и читает.
            absent = tuple(k for k, d in self._decls.items() if not d.hot and not d.secret and k not in accepted)
        self._table.accept(accepted, absent=absent)
        return Swept(changed, tuple(flaws))


def _snapshot(contents: Mapping[str, Mapping[str, object]]) -> dict[str, dict[str, object]]:
    """Неразобранного файла в содержимом нет: сломанный после сверки файл уже отличие."""
    return {name: dict(keys) for name, keys in contents.items()}


def _where(marks: Sequence[tuple[int, int]]) -> str:
    """Место ошибки разбора — «строка:столбец» каждой отметки разборщика (`Table.marks`). Самого текста ошибки в событии
    нет: в нём кусок файла, а файл бывает и с секретами. Отметок нет — пусто, как у события прежнего вида."""
    return ",".join(f"{line}:{col}" for line, col in marks)


def _clip(held: object) -> str:
    text = _parse.word_of(held)
    return text if len(text) <= _parse.VALUE_MAX else text[: _parse.VALUE_MAX - 1] + "…"


def hot_only(decls: Mapping[str, Setting[object]], keys: Sequence[str]) -> tuple[str, ...]:
    """Ключи, правка которых действует без перезапуска."""
    return tuple(k for k in keys if k in decls and decls[k].hot)


__all__ = ["Flaw", "Memo", "Sweeper", "Swept", "hot_only"]
