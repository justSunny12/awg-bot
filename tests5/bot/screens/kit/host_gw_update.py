"""Установщик на хосте роли (сервера и шлюза) для стенда экранов: занятость установки (`update.state`), приём поставки
(`update.apply`) и итог сторожа обновления — метками в каталоге данных агента, как их кладёт установщик.

    installer = Installer(data=<каталог роли> / "data")
    installer.attach(agent.host)              # к подставной службе хоста роли (она переживает перезапуск агента)
    …                                         # агент отдал ступень: `installer.taken`, установка идёт
    installer.installed()                     # поставка встала: выпуск на хосте — её, сторож ждёт отметки жизни
    installer.rolled_back(prev, at)           # сторож вернул прежнюю версию: метка отката, установка кончилась
    installer.version                         # выпуск на хосте: на нём служба хоста поднимает роль

Поставка проверяется по sha256, который назвал агент: ключей подписи в поставке стенда нет, и служба хоста так и
отвечает (`signed=False`). Версию принятого архива служба читает из него самого — первой строкой (`archive`), как
настоящая читает файл версии поставки; чужая сумма или архив без версии — отказ `denied` с кодом проверки.
Установленный выпуск (`version`) — то, на чём служба хоста поднимает роль после перезапуска. Удачная установка
(`installed`) ставит принятую поставку и взводит сторож: его снимает отметка жизни нового процесса (`update.alive`).
Поставка шага набора (`hold` не пуст) держит прежний выпуск (`held`) до фиксации (`update.commit`) или отката
(`update.revert`): пока держит — откатиться есть на что (`update.revert_ready`). Откат на месте занимает установку,
пока установщик возвращает прежнее; служба хоста запускает юнит отката, не спрашивая, есть ли прежнее (это —
`revert_ready`): без удержанного прежнего юнит кончается сразу, ничего не вернув, а отказ `failed{why: spawn}` —
только у юнита, который не запускается. Итог сторожа (новый процесс не отметился за окно) приходит меткой отката и
возвращает на хост прежний выпуск; сторож к этому моменту снят. Установщик, юнит которого не запускается
(`spawn=False`), отказывает приёму `failed{why: spawn}` — после проверок, как служба хоста. Попытка, взявшая замок
установки, снимает метку отказа первой половины прошлой попытки (`update-first-failed`): она не о ней.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.updates._host.marks import FIRST_FAILED, GUARD, ROLLED
from awgbot.agent.updates.model import GUARD_MINUTES
from awgbot.core.job.model import JobKind
from awgbot.core.update.model import ARCHIVE_MAX, Accepted, UpdateState
from awgbot.proto.errors import HostCode, HostRefusal
from tests5.kit.host import FakeHost

from .agent import VERSION

HEAD = "awg-bot "                              # первая строка архива: «awg-bot <версия>»

# операции службы хоста, на которые модель отвечает (имя «модуль.операция» → метод модели)
UPDATE_ANSWERS: dict[str, str] = {"update.state": "state", "update.apply": "apply", "update.alive": "alive",
                                  "update.commit": "commit", "update.revert": "revert",
                                  "update.revert_ready": "revert_ready"}


def archive(version: str) -> bytes:
    """Архив поставки выпуска `version`: версия — первой строкой, тело — заглушка."""
    return f"{HEAD}{version}\nDUMMY archive body\n".encode()


def _version(data: bytes) -> str:
    first = data.split(b"\n", 1)[0].decode("ascii", "replace")
    return first[len(HEAD):] if first.startswith(HEAD) else ""


def _refused(code: HostCode, why: str) -> HostRefused:
    return HostRefused(HostRefusal(op="update.apply", code=code, why=why, detail="", path=""))


@dataclass
class Installer:
    """Установщик хоста роли. `data` — каталог данных агента (метки); `busy` — установка идёт (замок держит
    установщик); `jobs` — виды идущих заданий службы хоста (ставить поставку нельзя, замок установки свободен);
    `taken` — принятые поставки по порядку: (версия, шаг набора); `version` — выпуск, который стоит
    на хосте; `held` — прежний выпуск, который держится до фиксации или отката набора (пусто — не держится);
    `spawn` — юнит установщика запускается; `reverts` — откатов набора на месте."""
    data: Path
    version: str = VERSION
    busy: bool = False
    jobs: tuple[JobKind, ...] = ()
    taken: list[tuple[str, str]] = field(default_factory=list)
    held: str = ""
    spawn: bool = True
    reverts: int = 0

    def attach(self, host: FakeHost) -> None:
        for op, method in UPDATE_ANSWERS.items():
            host.answer_with(op, getattr(self, method))

    # ── ответы ──────────────────────────────────────────────────────────────
    def state(self) -> UpdateState:
        return UpdateState(busy=self.busy, jobs=self.jobs)

    def apply(self, archive: int, sig: str, hold: str, sha256: str) -> Accepted:
        """`update.apply`: архив читается с начала своей копией дескриптора; принят — установщик пошёл (замок
        занят до его итога)."""
        if self.busy:
            raise HostRefused(HostRefusal(op="update.apply", code="busy", why="update", detail="", path=""))
        if self.jobs:
            raise HostRefused(HostRefusal(op="update.apply", code="busy", why="job", detail=self.jobs[0], path=""))
        with os.fdopen(os.dup(archive), "rb") as f:
            f.seek(0)
            data = f.read(ARCHIVE_MAX + 1)
        got = hashlib.sha256(data).hexdigest()
        if got != sha256:
            raise _refused("denied", "sha_mismatch")
        version = _version(data)
        if not version:
            raise _refused("denied", "no_version")
        if not self.spawn:
            raise _refused("failed", "spawn")
        (self.data / FIRST_FAILED).unlink(missing_ok=True)
        self.busy = True
        self.taken.append((version, hold))
        return Accepted(version=version, sha256=got, signed=False)

    def alive(self) -> None:
        """`update.alive`: новый процесс отметился — сторож снят; удержанное прежнее остаётся до итога набора."""
        (self.data / GUARD).unlink(missing_ok=True)

    def commit(self) -> None:
        """`update.commit`: набор зафиксирован — удержанное прежнее прочь."""
        self.held = ""

    def revert_ready(self, to: str = "") -> bool:
        """`update.revert_ready`: прежнее держится — откатиться есть на что. `to` источник при живом удержании не
        сужает (как установщик: удержание — первым), поэтому мир его не судит."""
        return bool(self.held)

    def revert(self, to: str = "") -> None:
        """`update.revert` (`to` — как у `revert_ready`): откат на месте пошёл — установка занята, пока прежнее не вернулось на хост. Прежнее не
        держится — юнит отката запущен и кончился сразу: установка не занята, выпуск на хосте тот же."""
        if not self.spawn:
            raise HostRefused(HostRefusal(op="update.revert", code="failed", why="spawn", detail="", path=""))
        if not self.held:
            return
        self.busy = True
        self.reverts += 1

    # ── итоги установщика (мир) ──────────────────────────────────────────────
    def installed(self) -> None:
        """Установщик поставил последнюю принятую поставку и перезапускает роль на ней: сторож взведён до отметки
        жизни нового процесса, прежний выпуск держится, если поставка — шаг набора; установка кончилась."""
        assert self.busy and self.taken, "установщик не ставил поставку — ставить нечего"
        version, hold = self.taken[-1]
        self.data.mkdir(parents=True, exist_ok=True)
        (self.data / GUARD).write_text("", encoding="utf-8")
        self.held = self.version if hold else ""
        self.version = version
        self.busy = False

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
