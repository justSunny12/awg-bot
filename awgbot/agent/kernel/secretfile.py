"""secretfile.py — файл секретов части агента (`agent/secrets.env`): одно место на секрет.

Читает и пишет файл только ядро; модуль-владелец секрета получает от сборки `SecretFile`
аргументом `build` (не через `Conf`) и обращается только к именам своих объявлений
(`Setting(..., secret=True, file="agent/secrets.env")` в своём `model.py`; имя записи —
`Setting.key`). Сейчас владелец один — `slots` (токены ботов слотов `GW_BOT_TOKEN_<N>` и токены, введённые к
заявкам сопряжения, `GW_JOIN_BOT_TOKEN_<N>`); прочие
секреты агента лежат в базе у своих модулей (пароль ящика — `st_mail`, фраза копий —
`st_backups`) и остаются там. Значения в журнал процесса,
данные отказа и хранилище идемпотентности не идут. Форма значений — одна строка печатных знаков
без кавычек и `=`.
"""
from __future__ import annotations

import os
import re
import tempfile
import threading
from pathlib import Path
from typing import Annotated, Final, Protocol, Sequence

from awgbot.proto.types import Max, Min

PATH_IN_PART: Final = "agent/secrets.env"            # путь в каталоге части агента; права 0600, владелец — агент
Name = Annotated[str, Min(1), Max(64)]               # имя записи: [A-Z][A-Z0-9_]*
Secret = Annotated[str, Min(1), Max(512)]


class SecretFile(Protocol):
    """Секреты одного модуля-владельца: имена — только из его объявлений (чужое имя —
    `KeyError`). Запись — атомарная (`fsatomic`), права 0600."""

    def get(self, name: Name) -> Secret | None:
        """Значение; записи нет — `None`. Файл не читается — `OSError`."""
        ...

    def items(self) -> dict[Name, Secret]:
        """Все записи владельца одним чтением файла (имя → значение; пустых и чужих нет): тому, кто сверяет
        несколько имён за проход, — одно состояние файла, а не по чтению на имя. Файл не читается — `OSError`."""
        ...

    def put(self, name: Name, value: Secret) -> None:
        """Записать (заменить). Значение не по форме — `ValueError` без значения в тексте."""

    def drop(self, name: Name) -> bool:
        """Убрать запись; ответ — была ли."""
        ...


# ── исполнение ───────────────────────────────────────────────────────────────

_NAME: Final = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
_VALUE: Final = re.compile(r"[!-~]{1,512}")           # печатные знаки ASCII без пробела …
_BARRED: Final = frozenset("\"'=")                    # … и без кавычек и `=`
_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD: Final = threading.Lock()


def _lock(path: Path) -> threading.Lock:
    """Один замок на файл в процессе: у файла бывает несколько владельцев записей."""
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(str(path), threading.Lock())


def valid(value: str) -> bool:
    """Значение по форме файла секретов."""
    return _VALUE.fullmatch(value) is not None and not (_BARRED & set(value))


def _names(names: Sequence[str]) -> frozenset[str]:
    bad = [n for n in names if _NAME.fullmatch(n) is None]
    if bad:
        raise ValueError(f"имя записи секрета не по форме: {bad[0]}")
    return frozenset(names)


def _form(name: str, value: str) -> None:
    if not valid(value):
        raise ValueError(f"значение записи {name} не по форме: одна строка печатных знаков без кавычек и «=»")


def _value(lines: Sequence[str], name: str) -> str | None:
    for line in lines:
        key, sep, value = line.partition("=")
        if sep and key.strip() == name:
            return value.strip() or None
    return None


def _all(lines: Sequence[str], names: frozenset[str]) -> dict[str, str]:
    """Записи владельца по строкам; у повторённого имени — первая, как у `_value`."""
    out: dict[str, str] = {}
    for line in lines:
        key, sep, value = line.partition("=")
        name = key.strip()
        if sep and name in names and name not in out:
            out[name] = value.strip()
    return {k: v for k, v in out.items() if v}


def _without(lines: Sequence[str], name: str) -> list[str]:
    """Строки без записи `name`; чужие строки, пустые и комментарии — как были."""
    return [ln for ln in lines if ln.partition("=")[0].strip() != name or not ln.partition("=")[1]]


class EnvFile:
    """`SecretFile` одного владельца над файлом `path` (`<каталог агента>/secrets.env`): строки
    `ИМЯ=значение`; чужие строки, пустые и комментарии запись не трогает. `names` — имена записей из
    объявлений владельца; запись не из них — `KeyError` (имя в тексте — не секрет)."""

    def __init__(self, path: str | Path, names: Sequence[str], *, read_only: bool = False) -> None:
        """`read_only` — файл только читается (вход восстановления: секреты результата кладёт раскладка
        слияния рядом с живым файлом): `put`/`drop` — `PermissionError`, файл не тронут."""
        self._path: Final = Path(path)
        self._names: Final = _names(names)
        self._read_only: Final = read_only

    def _check(self, name: str) -> None:
        if name not in self._names:
            raise KeyError(f"запись {name} — не этого владельца")

    def _lines(self) -> list[str]:
        try:
            return self._path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return []

    def get(self, name: Name) -> Secret | None:
        self._check(name)
        return _value(self._lines(), name)

    def items(self) -> dict[Name, Secret]:
        return _all(self._lines(), self._names)

    def put(self, name: Name, value: Secret) -> None:
        self._check(name)
        _form(name, value)
        with _lock(self._path):
            self._store([*_without(self._lines(), name), f"{name}={value}"])

    def drop(self, name: Name) -> bool:
        self._check(name)
        with _lock(self._path):
            lines = self._lines()
            out = _without(lines, name)
            if len(out) == len(lines):
                return False
            self._store(out)
            return True

    def _store(self, lines: Sequence[str]) -> None:
        """Атомарно: свой временный файл рядом (0600 с первого байта), fsync, подмена, fsync каталога."""
        if self._read_only:
            raise PermissionError(f"{self._path.name}: файл секретов открыт только на чтение")
        fd, tmp = tempfile.mkstemp(prefix=f".{self._path.name}.", suffix=".tmp", dir=str(self._path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write("".join(f"{ln}\n" for ln in lines))
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, self._path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        try:
            dirfd = os.open(str(self._path.parent), os.O_RDONLY)
        except OSError:
            return
        try:
            os.fsync(dirfd)
        except OSError:
            pass
        finally:
            os.close(dirfd)


class EnvBytes:
    """`SecretFile` одного владельца над содержимым файла секретов в памяти — шагу слияния копии: файл копии
    или живой читается и правится, не касаясь диска; `data()` — байты результата для раскладки
    (`kernel.merging.Merging.put`). Права и атомарность — забота того, кто кладёт раскладку."""

    def __init__(self, data: bytes, names: Sequence[str]) -> None:
        self._names: Final = _names(names)
        self._lines = data.decode("utf-8").splitlines()

    def _check(self, name: str) -> None:
        if name not in self._names:
            raise KeyError(f"запись {name} — не этого владельца")

    def get(self, name: Name) -> Secret | None:
        self._check(name)
        return _value(self._lines, name)

    def items(self) -> dict[Name, Secret]:
        return _all(self._lines, self._names)

    def put(self, name: Name, value: Secret) -> None:
        self._check(name)
        _form(name, value)
        self._lines = [*_without(self._lines, name), f"{name}={value}"]

    def drop(self, name: Name) -> bool:
        self._check(name)
        out = _without(self._lines, name)
        had, self._lines = len(out) != len(self._lines), out
        return had

    def data(self) -> bytes:
        return "".join(f"{ln}\n" for ln in self._lines).encode("utf-8")


__all__ = ["EnvBytes", "EnvFile", "Name", "PATH_IN_PART", "Secret", "SecretFile", "valid"]
