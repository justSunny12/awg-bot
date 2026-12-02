"""Установщик на хосте шлюза для стенда экранов: занятость установки (`update.state`), приём поставки
(`update.apply`) и итог сторожа обновления — метками в каталоге данных агента, как их кладёт установщик.

    installer = Installer(data=<каталог роли> / "data")
    installer.attach(agent.host)              # к подставной службе хоста роли (она переживает перезапуск агента)
    …                                         # агент отдал ступень: `installer.taken`, установка идёт
    installer.rolled_back(prev, at)           # сторож вернул прежнюю версию: метка отката, установка кончилась
    installer.version                         # выпуск на хосте: на нём служба хоста поднимает роль

Поставка проверяется по sha256, который назвал агент: ключей подписи в поставке стенда нет, и служба хоста так и
отвечает (`signed=False`). Версию принятого архива служба читает из него самого — первой строкой (`archive`), как
настоящая читает файл версии поставки; чужая сумма или архив без версии — отказ `denied` с кодом проверки.
Установленный выпуск (`version`) — то, на чём служба хоста поднимает роль после перезапуска. Итог сторожа (новый
процесс не отметился за окно) приходит меткой отката и возвращает на хост прежний выпуск; сторож к этому моменту
снят.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.updates._host.marks import GUARD, ROLLED
from awgbot.agent.updates.model import GUARD_MINUTES
from awgbot.core.update.model import ARCHIVE_MAX, Accepted, UpdateState
from awgbot.proto.errors import HostRefusal
from tests5.kit.host import FakeHost

from .agent import VERSION

HEAD = "awg-bot "                              # первая строка архива: «awg-bot <версия>»

# операции службы хоста, на которые модель отвечает (имя «модуль.операция» → метод модели)
UPDATE_ANSWERS: dict[str, str] = {"update.state": "state", "update.apply": "apply"}


def archive(version: str) -> bytes:
    """Архив поставки выпуска `version`: версия — первой строкой, тело — заглушка."""
    return f"{HEAD}{version}\nDUMMY archive body\n".encode()


def _version(data: bytes) -> str:
    first = data.split(b"\n", 1)[0].decode("ascii", "replace")
    return first[len(HEAD):] if first.startswith(HEAD) else ""


def _denied(why: str) -> HostRefused:
    return HostRefused(HostRefusal(op="update.apply", code="denied", why=why, detail="", path=""))


@dataclass
class Installer:
    """Установщик хоста роли. `data` — каталог данных агента (метки); `busy` — установка идёт (замок держит
    установщик); `taken` — принятые поставки по порядку: (версия, шаг набора); `version` — выпуск, который стоит
    на хосте."""
    data: Path
    version: str = VERSION
    busy: bool = False
    taken: list[tuple[str, str]] = field(default_factory=list)

    def attach(self, host: FakeHost) -> None:
        for op, method in UPDATE_ANSWERS.items():
            host.answer_with(op, getattr(self, method))

    # ── ответы ──────────────────────────────────────────────────────────────
    def state(self) -> UpdateState:
        return UpdateState(busy=self.busy)

    def apply(self, archive: int, sig: str, hold: str, sha256: str) -> Accepted:
        """`update.apply`: архив читается с начала своей копией дескриптора; принят — установщик пошёл (замок
        занят до его итога)."""
        if self.busy:
            raise HostRefused(HostRefusal(op="update.apply", code="busy", why="update", detail="", path=""))
        with os.fdopen(os.dup(archive), "rb") as f:
            f.seek(0)
            data = f.read(ARCHIVE_MAX + 1)
        got = hashlib.sha256(data).hexdigest()
        if got != sha256:
            raise _denied("sha_mismatch")
        version = _version(data)
        if not version:
            raise _denied("no_version")
        self.busy = True
        self.taken.append((version, hold))
        return Accepted(version=version, sha256=got, signed=False)

    # ── итоги установщика (мир) ──────────────────────────────────────────────
    def rolled_back(self, prev: str, at: str, minutes: int = int(GUARD_MINUTES.default)) -> None:
        """Сторож вернул `prev`: новая версия последней поставки не отметилась за окно `minutes` минут. Метка
        отката — та форма, что пишет установщик (`{version, prev, at, minutes}`), сторож снят, установка
        кончилась."""
        assert self.taken, "установщик не принимал поставку — откатывать нечего"
        version, _ = self.taken[-1]
        self.data.mkdir(parents=True, exist_ok=True)
        (self.data / GUARD).unlink(missing_ok=True)
        mark = {"version": version, "prev": prev, "at": at, "minutes": minutes}
        (self.data / ROLLED).write_text(json.dumps(mark) + "\n", encoding="utf-8")
        self.version = prev
        self.busy = False


__all__ = ["HEAD", "Installer", "UPDATE_ANSWERS", "archive"]
