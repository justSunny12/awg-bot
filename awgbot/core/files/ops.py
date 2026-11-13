"""ops.py — исполнение команд модуля files на хосте.

Пути собирает core из своих каталогов и имени по форме интерфейса (с буквы или
цифры, без косой черты): из `main`, `links`, `extra` выйти за каталог нельзя.
Каталоги — root и только root: ни агент, ни другая часть туда не пишут, ссылку
им не подложить, поэтому файл читается, как его читает awg-quick.

Выгрузка — `tar` в безымянном файле: он есть, пока открыт дескриптор, на диске
его не найти по имени, и закрывается он вместе с последним дескриптором (у
core — после отправки, у агента — когда прочитал).
"""
from __future__ import annotations

import io
import os
import tarfile
import tempfile
from typing import Final

from awgbot.core.files.model import SIDE_TEXT, ExportSet
from awgbot.core.iface.model import ConfStage
from awgbot.core.os.host import Host, errno_word
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import Fd, IfName

SIDE_DIR: Final = "/root"                # выданные шлюзовые стороны линков: `gw-<линк>.conf` (пишет скрипт линка)


class Files:
    def __init__(self, host: Host, awg_dir: str, side_dir: str = SIDE_DIR) -> None:
        """`awg_dir` — каталог конфигов AWG (тот же, что у `iface`), `side_dir` — каталог
        выданных шлюзовых сторон линков."""
        self._host: Final = host
        self._awg: Final = awg_dir.rstrip("/")
        self._side: Final = side_dir.rstrip("/")

    def side(self, link: IfName, stage: ConfStage) -> str:
        if stage not in ("live", "next"):
            raise invalid("stage", "unknown")
        raw = self._need(self._side_path(link) + (".next" if stage == "next" else ""), "link")
        text = raw.decode("utf-8", "surrogateescape")
        if len(text) > SIDE_TEXT:
            raise ApiError("limit", {"why": "text", "max": SIDE_TEXT})
        return text

    def export(self, kind: ExportSet, main: IfName, links: tuple[IfName, ...], extra: IfName | None) -> Fd:
        members: list[tuple[str, bytes]] = []
        if kind == "backup":
            self._maybe(members, f"awg/{main}.conf", self._conf(main))
            for link in links:
                self._maybe(members, f"root/gw-{link}.conf", self._side_path(link))
                self._maybe(members, f"awg/{link}.conf", self._conf(link))
            if extra is not None:
                self._maybe(members, f"awg/{extra}.conf", self._conf(extra))
        elif kind == "package":
            if links:
                raise invalid("links", "set")
            members.append((f"awg/{main}.conf", self._need(self._conf(main), "main")))
            if extra is not None:
                self._maybe(members, f"awg/{extra}.conf", self._conf(extra))
        elif kind == "pair":
            if links or extra is not None:
                raise invalid("links" if links else "extra", "set")
            self._maybe(members, f"awg/{main}.conf", self._conf(main))
        else:
            raise invalid("kind", "unknown")
        return _tar_fd(members)

    # ── хост ─────────────────────────────────────────────────────────────────
    def _conf(self, iface: str) -> str:
        return f"{self._awg}/{iface}.conf"

    def _side_path(self, link: str) -> str:
        return f"{self._side}/gw-{link}.conf"

    def _need(self, path: str, what: str) -> bytes:
        """Файл, без которого ответа нет: нет — `invalid{why: unknown}`."""
        got = self._read(path)
        if got is None:
            raise invalid(what, "unknown")
        return got

    def _maybe(self, members: list[tuple[str, bytes]], name: str, path: str) -> None:
        """Файл, которого может не быть: нет — пропуск, есть и не прочитан — отказ."""
        got = self._read(path)
        if got is not None:
            members.append((name, got))

    def _read(self, path: str) -> bytes | None:
        try:
            return self._host.read(path)
        except FileNotFoundError:
            return None
        except OSError as e:
            # путь в отказ не идёт: соседу хватает слова errno, а каталог — константа core
            raise ApiError("failed", {"why": "read", "os": errno_word(e)}) from None


def _tar_fd(members: list[tuple[str, bytes]]) -> Fd:
    """Дескриптор безымянного файла с `tar` членов (права `0600`, без владельцев и
    времени — время ставит тот, кто кладёт их в свою копию), с начала."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for name, data in members:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o600
            tar.addfile(info, io.BytesIO(data))
    with tempfile.TemporaryFile() as tmp:
        tmp.write(buf.getvalue())
        tmp.flush()
        tmp.seek(0)
        return Fd(os.dup(tmp.fileno()))
