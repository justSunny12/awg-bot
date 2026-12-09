"""_ui.py — часть интерфейса, ждущая бота: из восстановленной копии.

Содержимое части — формат бота: агент его не читает и не разбирает, только держит файлом своего
каталога (`ui-wait/<отпечаток>`, `0600`), отдаёт боту дескриптором и убирает, когда бот её принял
или отверг. Хранилище бота пишет только бот. Отпечаток — от содержимого: им бот подтверждает приём.
Прежняя ждущая часть заменяется. Бот на связи — часть отдаётся ему сразу.
"""
from __future__ import annotations

import hashlib
import logging
import os
import tempfile
from pathlib import Path
from typing import Final

from awgbot.agent.channels.telegram.api import Ui
from awgbot.agent.channels.telegram.model import NO_ADAPTER, NO_PART, UiLoaded, UiPart
from awgbot.agent.channels.telegram.store import UI, Store
from awgbot.agent.kernel.wiring import Plug
from awgbot.proto.errors import ApiError
from awgbot.proto.types import SHAPES, Fd, UiPrint

log = logging.getLogger("awgbot.agent.telegram")

PART_MAX: Final = 64 * 1024 * 1024
PRINT_LEN: Final = 32


def read_fd(fd: int, limit: int = PART_MAX) -> bytes:
    """Содержимое дескриптора вызывающего (свой дубль: чужой дескриптор не закрывается)."""
    with os.fdopen(os.dup(fd), "rb") as f:
        try:
            f.seek(0)
        except OSError:
            pass                                         # канал, а не файл: читаем с текущего места
        data = f.read(limit + 1)
    if len(data) > limit:
        raise ApiError("limit", {"why": "size", "max": limit})
    return data


def fd_of(data: bytes) -> Fd:
    """Дескриптор безымянного файла с содержимым, с начала."""
    with tempfile.TemporaryFile() as tmp:
        tmp.write(data)
        tmp.flush()
        tmp.seek(0)
        return Fd(os.dup(tmp.fileno()))


class Parts:
    def __init__(self, *, store: Store, ui: Plug[Ui], root: Path | None) -> None:
        self._store: Final = store
        self._ui: Final = ui
        self._root: Final = root

    def _parts(self) -> list[UiPart]:
        out: list[UiPart] = []
        raw = self._store.get(UI).get("parts")
        for one in raw if isinstance(raw, list) else []:
            if isinstance(one, dict) and isinstance(one.get("print"), str):
                out.append(UiPart(print=UiPrint(str(one["print"]))))
        return out

    def _keep(self, parts: list[UiPart]) -> None:
        self._store.put(UI, {"parts": [{"print": p.print} for p in parts]})

    def _path(self, print: str) -> Path | None:
        # отпечаток — имя файла в каталоге агента: не по форме — пути нет вовсе, иначе `../bot.db` или абсолютный путь
        # вывели бы операцию за пределы каталога ждущих частей. Форма — словаря провода: с провода её уже сверил кодек,
        # но сюда приходят и отпечатки из своей записи, которых кодек не видел
        if self._root is None or not SHAPES[UiPrint](print):
            return None
        return self._root / print

    # ── операции ─────────────────────────────────────────────────────────────

    def pending(self) -> UiPart | None:
        for part in self._parts():
            path = self._path(part.print)
            if path is not None and path.is_file():
                return part
        return None

    def take(self, print: UiPrint) -> Fd:
        path = self._path(print)
        if path is None or print not in {p.print for p in self._parts()} or not path.is_file():
            raise ApiError("failed", {"why": NO_PART})
        return fd_of(path.read_bytes())

    def taken(self, print: UiPrint, loaded: UiLoaded) -> None:
        # убирается только часть из перечня ждущих: отпечаток приходит от бота, а файл удаляется правами агента;
        # чужой или уже убранный — ничего не трогать (повтор приёма той же части — не ошибка)
        if print not in {p.print for p in self._parts()}:
            return
        if loaded.why:
            log.warning("часть интерфейса %s отвергнута ботом (%s) — убрана", print, loaded.why)
        self._drop(print)

    def put(self, part: Fd) -> UiPart:
        data = read_fd(part)
        print = UiPrint(hashlib.sha256(data).hexdigest()[:PRINT_LEN])
        got = UiPart(print=print)
        if self._import(data):
            # бот взял часть сразу: прежние ждущие части сняты — иначе после перезапуска бот накатил бы более старую
            # поверх этой
            old = self._parts()
            if old:
                self._keep([])
                for p in old:
                    self._unlink(p.print)
            return got
        if self._root is None:
            raise ApiError("failed", {"why": NO_PART})
        self._write(print, data)
        old = [p for p in self._parts() if p.print != print]
        self._keep([got])
        for p in old:
            self._unlink(p.print)
        return got

    def export(self, adapter_on: bool) -> Fd:
        if not adapter_on:
            raise ApiError("failed", {"why": NO_ADAPTER})
        try:
            return self._ui.get().ui_export()
        except ApiError:
            raise ApiError("failed", {"why": NO_ADAPTER}) from None

    # ── файлы ────────────────────────────────────────────────────────────────

    def _import(self, data: bytes) -> bool:
        """Бот на связи — отдать сразу; не принял или его нет — часть ждёт."""
        fd = fd_of(data)
        try:
            loaded = self._ui.get().ui_import(fd)
        except ApiError:
            return False
        finally:
            os.close(fd)
        if loaded.why:
            log.warning("часть интерфейса отвергнута ботом (%s)", loaded.why)
        return True

    def _write(self, print: str, data: bytes) -> None:
        assert self._root is not None
        self._root.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(self._root), prefix=f".{print}.")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self._root / print)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def _drop(self, print: str) -> None:
        self._keep([p for p in self._parts() if p.print != print])
        self._unlink(print)

    def _unlink(self, print: str) -> None:
        path = self._path(print)
        if path is None:
            return
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError as e:
            log.warning("файл части интерфейса %s не убран: %s", print, e)


__all__ = ["Parts", "fd_of", "read_fd"]
