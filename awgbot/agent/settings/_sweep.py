"""_sweep.py — сверка файлов настроек с объявлениями: что из файлов принять.

Действует принятое значение. Значение под объявленным ключом принимается, если прошло вид и
пределы объявления и проверку владельца ключа (`Owners.checked`); не прошло — ключ работает на
прежнем принятом значении. У первой сверки процесса прежнее — запись прошлого процесса (`store.py`): она читается один
раз и только для ключей, которым файл ничего не дал, — его ключ не принят или файл не разобран; значение из неё идёт
тем же путём, что значение файла. Нет в ней ключа, нет её самой — умолчание объявления.
Незнакомый ключ (под ним нет объявления) не действует. Файл, не разобранный целиком, не меняет ни
одного своего ключа. Что не принято, названо администратору событием, когда перечень непринятого изменился
(у неразобранного файла — с местом ошибки разбора: другая неудачная починка — другой перечень); файл не
переписывается — что написал человек, остаётся видно и правится руками.

Ключ, который человек убрал из разобранного файла, возвращается к умолчанию объявления — как
прежде, когда чтение без ключа отдавало умолчание; запись принятого его не воскрешает.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, replace
from typing import Callable, Final, Mapping, Sequence

from awgbot.agent.kernel.conf import Table, place
from awgbot.agent.settings import _parse
from awgbot.agent.settings.needs import Owners
from awgbot.agent.settings.model import FlawWhy, Setting
from awgbot.agent.settings.store import Store
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.settings")

_MISS: Final = object()

Memo = tuple[tuple[object, object], frozenset[str]]   # память о ключе: (принятое, файл принятого), где не принято


@dataclass(frozen=True)
class Flaw:
    """Строка события: файл части, ключ (пусто — файл не разобран), почему, что записано; `kept` — действует принятое
    раньше, а не умолчание (у файла — было ли что держать)."""
    file: str
    key: str
    why: FlawWhy
    value: str
    kept: bool = False

    def item(self) -> dict[str, object]:
        return {"file": self.file, "key": self.key, "why": self.why, "value": self.value, "kept": self.kept}


@dataclass(frozen=True)
class Swept:
    """Итог сверки: принятые изменившиеся ключи (с `hot`), не принятое."""
    changed: tuple[str, ...]
    flaws: tuple[Flaw, ...]


class Sweeper:
    """Сверка каталога с объявлениями роли; помнит принятое и не принятое этого процесса, принятое хранит и между
    процессами (`store`)."""

    def __init__(self, decls: Mapping[str, Setting[object]], table: Table, owners: Callable[[], Owners],
                 store: Store) -> None:
        self._decls: Final = decls
        self._table: Final = table
        self._owners: Final = owners
        self._store: Final = store
        self._lock: Final = threading.Lock()
        self._accepted: dict[str, object] = {}         # ключ → принятое из файла (с какого файла — ниже)
        self._from: dict[str, str] = {}                # ключ → файл, где принятое лежало
        self._refused: dict[str, set[str]] = {}     # файл → ключи, чьё значение в нём не принято
        self._broken: frozenset[str] = frozenset()     # файлы, не разобранные последней сверкой
        self._known: set[str] = set()                  # файлы, о которых есть принятое: разобраны или есть запись
        self._swept = False                            # первая сверка процесса прошла
        self._seen: dict[str, dict[str, object]] | None = None   # содержимое файлов, прочитанное последней сверкой

    # ── что помнит процесс ───────────────────────────────────────────────────

    def refused(self, key: str) -> bool:
        """Записанное в файле не действует: значение не принято или файл ключа не разобран целиком."""
        decl = self._decls.get(key)
        with self._lock:
            return any(key in keys for keys in self._refused.values()) or (
                decl is not None and place(decl)[0] in self._broken)

    def written(self, key: str, value: object, file: str) -> None:
        """Записанное операцией — сразу принятое: снимает отметку «не принято». Сохранить — `save`, один раз на
        операцию."""
        with self._lock:
            for keys in self._refused.values():
                keys.discard(key)
            self._accepted[key] = value
            self._from[key] = file

    def save(self) -> None:
        """Сохранить принятое для следующего процесса, если оно изменилось. Не легло (замок базы) — строка журнала:
        принятое уже действует, запись догонит следующая сверка."""
        why = self._store.accepted_put(self._now)
        if why:
            log.warning("настройки: принятые значения не сохранены (%s) — сохранит следующая сверка", why)

    def _now(self) -> dict[str, object]:
        with self._lock:
            return dict(self._accepted)

    def memo(self, key: str) -> Memo:
        """Снимок памяти о ключе — для `revert` (откат записи операцией)."""
        with self._lock:
            refused = frozenset(name for name, keys in self._refused.items() if key in keys)
            return (self._accepted.get(key, _MISS), self._from.get(key, _MISS)), refused

    def revert(self, key: str, memo: Memo) -> None:
        """Память о ключе — как в снимке `memo`: записанное операцией откатилось. Сохраняет сверка, которой кончается
        откат."""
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
        first = not self._swept
        held_before = self._store.accepted() if first else None      # принятое прошлым процессом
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
                if decl is None:
                    flaws.append(Flaw(name, key, "unknown", _clip(held)))
                    continue
                if held is None:
                    continue                             # пустое значение — как ключа нет
                try:
                    parsed[key] = (name, _parse.from_file(decl, held))
                except _parse.Bad as bad:
                    flaws.append(Flaw(name, key, _parse.flaw_of(bad), _clip(held)))
                    refused[name].add(key)
        if held_before is not None:
            # чему файл ничего не дал — принятое раньше: ключи неразобранных файлов и не прошедшие вид и пределы
            for key, decl in self._decls.items():
                name = place(decl)[0]
                if name in broken or key in refused.get(name, ()):
                    before = self._before(held_before, decl)
                    if before is not _MISS:
                        parsed[key] = (name, before)
        plain = {k: v for k, (_, v) in parsed.items() if self._plain(k, v)}
        self._table.accept(plain)
        accepted: dict[str, object] = dict(plain)
        origin: dict[str, str] = {k: parsed[k][0] for k in plain}
        for key, (name, value) in parsed.items():
            if key in plain:
                continue
            final, why = self._owner(self._decls[key], value)
            if why is not None and name in contents and key not in refused[name]:
                flaws.append(Flaw(name, key, why, _clip(contents[name][key])))
                refused[name].add(key)
                before = _MISS if held_before is None else self._before(held_before, self._decls[key])
                if before is not _MISS:                  # не прошло проверку владельца значение файла, а не принятое раньше
                    final, why = self._owner(self._decls[key], before)
            if why is not None:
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
            self._broken, self._swept = frozenset(broken), True
            self._known |= set(contents) if held_before is None else {*contents, *broken}
            kept = tuple(replace(f, kept=f.key in self._accepted if f.key else f.file in self._known) for f in flaws)
            self._seen = _snapshot(contents)
        changed = tuple(k for k, v in accepted.items() if prev.get(k, self._decls[k].default) != v)
        absent: tuple[str, ...] = ()
        if first:
            # Ключ без `hot`, которого в принятом нет, держит умолчание старта против правки руками: иначе первое его
            # появление в файле после старта вступило бы в силу сразу — у читателей настройки новое значение, у того,
            # кто взял её при старте, — прежнее. Запись самой программы (операция,
            # развёртывание) умолчание старта заменяет: её делает тот, кто значение сразу и читает.
            absent = tuple(k for k, d in self._decls.items() if not d.hot and k not in accepted)
        self._table.accept(accepted, absent=absent)
        self.save()
        return Swept(changed, kept)

    def _before(self, held: Mapping[str, object], decl: Setting[object]) -> object:
        """Принятое прошлым процессом — видом нынешнего объявления; ключа в записи нет или объявление сменилось
        и значение его не проходит — `_MISS`."""
        if decl.key not in held:
            return _MISS
        try:
            return _parse.from_file(decl, held[decl.key])
        except _parse.Bad:
            return _MISS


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
