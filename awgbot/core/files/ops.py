"""ops.py — исполнение операции модуля files: выгрузка файлов хоста с ключами одним архивом.

Пути собирает служба хоста из своих каталогов и имени по форме интерфейса (с буквы или
цифры, без косой черты): из `main`, `links`, `windows` выйти за каталог нельзя. Каталоги
конфигов AWG и выданных сторон линков — root и только root: ни агент, ни другая часть туда
не пишут, ссылку им не подложить, поэтому файл читается, как его читает awg-quick.

Каталог части бота — её пользователя: его файлы root читает без следования ссылкам и
только обычными файлами (`Host.read_in`). Негодный файл там (ссылка, канал, не обычный
файл, больше предела) — дело рук её пользователя: он пропускается строкой журнала, а
выгрузка остальных идёт — иначе часть бота одной ссылкой остановила бы все резервные копии
сервера. Файл адаптера части бота (токен) лежит в каталоге настроек службы хоста (root) и
читается по общему правилу: есть, а не прочитан — отказ всей выгрузки.

Выгрузка — `tar` в безымянном файле: он есть, пока открыт дескриптор, на диске его не найти
по имени, и закрывается он вместе с последним дескриптором (у службы хоста — после
отправки, у агента — когда прочитал).
"""
from __future__ import annotations

import errno
import io
import logging
import os
import tarfile
import tempfile
from typing import Final

from awgbot.core.files._res import ADAPTER_FILE, BOT_FILES, SIDE_DIR
from awgbot.core.files.model import ExportSet
from awgbot.core.os.host import Host, errno_word, read_failed
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import Fd, IfName

log = logging.getLogger("awgbot.core")

# отказы чтения файла каталога части бота, которые означают «на месте файла не обычный файл»:
# ссылка (ELOOP), канал, сокет, устройство, каталог (EINVAL), ссылка на звене пути (ENOTDIR)
_UNFIT: Final = frozenset({errno.ELOOP, errno.EINVAL, errno.ENOTDIR})


class Files:
    def __init__(self, host: Host, *, awg_dir: str, bot_conf: str, core_conf: str, side_dir: str = SIDE_DIR) -> None:
        """`awg_dir` — каталог конфигов AWG (тот же, что у `iface`), `bot_conf` — каталог части
        бота, `core_conf` — каталог настроек службы хоста (файл адаптера части бота),
        `side_dir` — каталог выданных шлюзовых сторон линков."""
        self._host: Final = host
        self._awg: Final = awg_dir.rstrip("/")
        self._bot: Final = bot_conf.rstrip("/")
        self._core: Final = core_conf.rstrip("/")
        self._side: Final = side_dir.rstrip("/")

    def export(self, kind: ExportSet, main: IfName, links: tuple[IfName, ...],
               windows: tuple[IfName, ...] = ()) -> Fd:
        if kind != "backup":                             # кодек пускает только перечень; второй рубеж
            raise invalid("kind", "unknown")
        members: list[tuple[str, bytes]] = []
        got = self._read(self._conf(main))
        if got is None:
            raise invalid("main", "unknown")
        members.append((f"awg/{main}.conf", got))
        for link in links:
            self._maybe(members, f"root/gw-{link}.conf", f"{self._side}/gw-{link}.conf")
            self._maybe(members, f"awg/{link}.conf", self._conf(link))
        for window in windows:
            name = f"awg/{window}.conf"
            # одноимённый член архива восстановление прочло бы последним — второй копии файла не кладём
            if all(n != name for n, _ in members):
                self._maybe(members, name, self._conf(window))
        self._maybe(members, f"bot/{ADAPTER_FILE}", f"{self._core}/{ADAPTER_FILE}")
        for name in BOT_FILES:
            self._bot_file(members, name)
        return _tar_fd(members)

    def _conf(self, iface: str) -> str:
        return f"{self._awg}/{iface}.conf"

    def _maybe(self, members: list[tuple[str, bytes]], name: str, path: str) -> None:
        """Файл, которого может не быть: нет — пропуск, есть и не прочитан — отказ всей выгрузки."""
        got = self._read(path)
        if got is not None:
            members.append((name, got))

    def _bot_file(self, members: list[tuple[str, bytes]], name: str) -> None:
        """Файл каталога части бота: каталог — её пользователя, ссылку на месте файла мог
        подложить он, поэтому root читает только обычный файл и не идёт по ссылке. Негодный
        файл (не обычный, ссылка, больше предела) — пропуск строкой журнала; иной отказ
        чтения — отказ всей выгрузки."""
        path = f"{self._bot}/{name}"
        try:
            members.append((f"bot/{name}", self._host.read_in(self._bot, name)))
        except FileNotFoundError:
            return
        except OSError as e:
            if e.errno not in _UNFIT:
                raise read_failed(path, e) from None
            log.warning("выгрузка: %s пропущен (%s) — негодный файл в каталоге части бота", path, errno_word(e))
        except ApiError as e:
            if e.name != "limit":
                raise
            log.warning("выгрузка: %s пропущен (%s) — негодный файл в каталоге части бота", path, "EFBIG")

    def _read(self, path: str) -> bytes | None:
        try:
            return self._host.read(path)
        except FileNotFoundError:
            return None
        except OSError as e:
            raise read_failed(path, e) from None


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
