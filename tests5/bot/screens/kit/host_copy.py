"""Служба хоста стенда для резервных копий: выгрузка набора `backup`, занятость установки и запуск восстановления.

Подключается миром снимка (`plug`), а не моделью хоста целиком: прочие эталоны роли сервера сняты без этих ответов, и
экраны, которые спрашивают занятость установки, остались бы при прежнем «не узнать» только так.

Выгрузка — `tar` с конфигом интерфейса сервера, сторонами линков и окна переезда и файлами части бота, как их называет
договор `files.export`: в копию идут те же имена, что на хосте. Ключи — заглушки формы ключа WireGuard (base64 от 32
байт), не секреты. Запуск восстановления только запоминает путь копии и отвечает именем юнита: сценарий вне агента
стенд не исполняет — его итог мир кладёт маркером сам.
"""
from __future__ import annotations

import base64
import io
import os
import tarfile
import tempfile
from dataclasses import dataclass, field

from awgbot.core.update.model import UpdateState
from awgbot.proto.types import Fd
from tests5.kit.host import FakeHost

UNIT = "awg-bot-restore-0123abcd"              # юнит сценария восстановления, который называет служба хоста
ANSWERS: dict[str, str] = {"files.export": "export", "update.state": "state", "update.restore": "restore"}


def _conf(n: int) -> bytes:
    key = base64.b64encode(bytes([n % 256]) * 32).decode()
    return f"[Interface]\nPrivateKey = {key}\n".encode()


def _tar(files: list[tuple[str, bytes]]) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        for name, body in files:
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(body), 0o600
            tar.addfile(info, io.BytesIO(body))
    return out.getvalue()


def _fd(data: bytes) -> Fd:
    """Дескриптор на чтение над безымянным файлом: выгрузку агент читает потоком и закрывает сам."""
    with tempfile.TemporaryFile() as f:
        f.write(data)
        f.seek(0)
        return Fd(os.dup(f.fileno()))


@dataclass
class CopyHost:
    """`busy` — идёт установка (восстановление не начать); `launched` — пути копий, отданных запуску восстановления."""
    busy: bool = False
    launched: list[str] = field(default_factory=list)

    def export(self, kind: str, main: str, links: tuple[str, ...], windows: tuple[str, ...] = ()) -> Fd:
        assert kind == "backup", kind
        files = [(f"awg/{main}.conf", _conf(1))]
        for n, link in enumerate(links, 2):
            files += [(f"root/gw-{link}.conf", _conf(n)), (f"awg/{link}.conf", _conf(n + 100))]
        files += [(f"awg/{w}.conf", _conf(200)) for w in windows if w != main and w not in links]
        files += [("bot/bot.env", b"BOT_TOKEN=DUMMY\n"), ("bot/display.yaml", b"DUMMY: 1\n")]
        return _fd(_tar(files))

    def state(self) -> UpdateState:
        return UpdateState(busy=self.busy)

    def restore(self, copy: str) -> str:
        self.launched.append(str(copy))
        return UNIT

    def plug(self, host: FakeHost) -> CopyHost:
        for op, method in ANSWERS.items():
            host.answer_with(op, getattr(self, method))
        return self


__all__ = ["ANSWERS", "UNIT", "CopyHost"]
