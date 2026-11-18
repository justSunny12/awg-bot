"""desired.py — принятое желаемое состояние ресурсов хоста.

Команда, несущая полный образ ресурса и его поколение, проходит здесь один и
тот же путь. Тот же образ — хост не трогается, ответ `changed: false`. Новый —
применяется и после успеха записывается. Поколение не новее принятого при
другом образе — отказ `stale`: вызывающий перечитывает состояние и повторяет.
Применение сорвалось — запись остаётся прежней: принятым считается только то,
что встало на хост.

Образы лежат файлами в каталоге службы хоста (на хосте — `/var/lib/awg-core/desired/`):
по ним служба хоста после перезапуска поднимает ограждающие ресурсы, а такт сверяет
хост с принятым. Сборка гостевой зоны без каталога держит образы в памяти процесса
(`Desired(None)`): правила те же, после перезапуска гостя образов нет — следующая
команда с полным образом применит его заново. Образ — значение провода (то, что прошло
кодек команды): объекты, списки, строки, числа; сравнение — по каноническому JSON.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Final, Iterator

from awgbot.core.os.gate import Gate
from awgbot.proto.errors import ApiError
from awgbot.proto.types import INT_MAX, Applied

log = logging.getLogger("awgbot.core")

_NAME: Final = re.compile(r"[a-z0-9][a-z0-9_.:@-]{0,95}")


@dataclass(frozen=True)
class Image:
    """Принятый образ ресурса."""
    gen: int
    body: Any
    digest: str


def digest(body: Any) -> str:
    """Отпечаток образа: sha256 канонического JSON."""
    text = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class Desired:
    """Хранилище принятых образов: файл на ресурс, запись — подменой файла."""

    def __init__(self, root: Path | None) -> None:
        """`root` — каталог образов; `None` — образы в памяти процесса."""
        self._root: Final = root
        self.root: Final = root
        self._guard: Final = threading.Lock()
        self._locks: dict[str, Gate] = {}
        self._memory: dict[str, tuple[int, Any]] = {}

    def open(self) -> None:
        """Каталог образов: свой, закрытый для остальных."""
        if self._root is None:
            return
        self._root.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self._root, 0o700)
        for left in self._root.glob(".*.tmp"):                   # недописанное прежним процессом
            try:
                left.unlink()
            except OSError:
                pass

    def _lock(self, resource: str) -> Gate:
        with self._guard:
            return self._locks.setdefault(resource, Gate(resource))

    @contextlib.contextmanager
    def hold(self, resource: str) -> Iterator[bool]:
        """Замок ресурса — такту, который сверяет хост с принятым: пока он держит
        замок, команда тому же ресурсу ждёт (в счёт своего срока), и сверка не
        вернёт на хост образ, который команда только что сменила. Замок занят
        командой — в блок входит с `False`: такт обязан выйти, ничего не тронув.
        Внутри `put` не звать."""
        self._path(resource)
        with self._lock(resource).idle() as free:
            yield free

    def _path(self, resource: str) -> Path | None:
        if _NAME.fullmatch(resource) is None:
            raise ValueError(f"имя ресурса {resource!r} не по форме")
        return None if self._root is None else self._root / f"{resource}.json"

    def names(self) -> tuple[str, ...]:
        """Ресурсы, у которых есть принятый образ."""
        if self._root is None:
            with self._guard:
                return tuple(sorted(self._memory))
        found = (p.name[:-5] for p in self._root.glob("*.json"))
        return tuple(sorted(name for name in found if _NAME.fullmatch(name) is not None))

    def get(self, resource: str, *, strict: bool = False) -> Image | None:
        """Принятый образ ресурса; нет файла или он не читается — образа нет
        (следующая команда с полным образом применит его заново). `strict` — для чтения,
        которое отдаёт образ наружу: файл есть, а не читается — исключение чтения наружу
        (`OSError`, `ValueError` и подобные), «не прочитать» — не «нет»."""
        path = self._path(resource)
        if path is None:
            with self._guard:
                held = self._memory.get(resource)
            if held is None:
                return None
            body = json.loads(json.dumps(held[1], ensure_ascii=False))   # своя копия, как при чтении файла
            return Image(held[0], body, digest(body))
        try:
            raw = json.loads(path.read_bytes())
            gen, body = raw["gen"], raw["body"]
            if type(gen) is not int or not 0 <= gen <= INT_MAX:
                raise ValueError("поколение")
            return Image(gen, body, digest(body))                # образ, который не записать обратно, — тоже битый
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError, RecursionError) as e:
            if strict:
                raise
            log.error("принятый образ %s не читается (%s): считается отсутствующим", resource, type(e).__name__)
            return None

    def put(self, resource: str, body: Any, gen: int, apply: Callable[[Image | None], None]) -> Applied:
        """Принять образ. `apply(прежний)` приводит хост к `body`; зовётся
        только для нового образа и под замком ресурса — две команды одному
        ресурсу идут по очереди. Отказ `apply` (любое исключение) запись не
        меняет."""
        if type(gen) is not int:
            raise ApiError("invalid", {"path": "$.gen", "why": "shape", "want": "int"})
        if not 0 <= gen <= INT_MAX:
            raise ApiError("invalid", {"path": "$.gen", "why": "range"})
        path = self._path(resource)
        mark = digest(body)
        with self._lock(resource):
            held = self.get(resource)
            if held is not None:
                if gen < held.gen or (gen == held.gen and mark != held.digest):
                    raise ApiError("stale", {"gen": held.gen})
                if mark == held.digest:
                    if gen > held.gen:
                        self._write(resource, path, body, gen)             # образ тот же — хост не трогаем, поколение запоминаем
                    return Applied(False, gen)
            apply(held)
            self._write(resource, path, body, gen)
            return Applied(True, gen)

    def drop(self, resource: str) -> bool:
        """Ресурса больше нет (интерфейс удалён, зона отдана): образ снят."""
        path = self._path(resource)
        with self._lock(resource):
            if path is None:
                with self._guard:
                    return self._memory.pop(resource, None) is not None
            try:
                path.unlink()
            except FileNotFoundError:
                return False
            self._sync_dir()
            return True

    def _write(self, resource: str, path: Path | None, body: Any, gen: int) -> None:
        if path is None:
            # копия через JSON: образ в памяти не делит списков и словарей с вызывающим
            kept = json.loads(json.dumps(body, ensure_ascii=False, allow_nan=False))
            with self._guard:
                self._memory[resource] = (gen, kept)
            return
        text = json.dumps({"gen": gen, "body": body}, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False).encode("utf-8")
        staged = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "wb") as out:
                os.fchmod(out.fileno(), 0o600)                   # права — свои, umask не вмешивается
                out.write(text)
                out.flush()
                os.fsync(out.fileno())
            os.replace(staged, path)
        except BaseException:
            try:
                os.unlink(staged)
            except OSError:
                pass
            raise
        self._sync_dir()

    def _sync_dir(self) -> None:
        if self._root is None:
            return
        fd = os.open(self._root, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
