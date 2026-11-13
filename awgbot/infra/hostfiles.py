"""hostfiles.py — конфиги AWG и выданные шлюзовые стороны линков: читает служба хоста.

Каталоги этих файлов — root (`/etc/amnezia/amneziawg`, `/root`), а в файлах —
закрытые ключи; прежний слой читал их сам. Теперь их читает core: открытое
(порт, адреса, ключи пиров) — без ключей (`iface.heads`, `iface.open_text`),
целиком — только то, чему ключ нужен (`files.side`, `files.export`,
`iface.psk`). Здесь — вызовы core и перевод ответа в прежние формы, чтобы
вызывающий отличал три исхода, как отличал их по ошибке `open`:
- файла нет — `FileNotFoundError` с прежним путём;
- файл есть, а не прочитан — `OSError` с errno из ответа и прежним путём;
- служба хоста не ответила или отказала иначе — `HostFilesRefused`, и это не
  `OSError`: «не узнать» не становится ни «файла нет», ни «не прочитан» там,
  где на ответе стоят таблица файервола, пиры или ключи.

Гостевой экземпляр к core хоста не ходит (`coreclient`): свои файлы в зоне он
читает сам, прежним путём.
"""
from __future__ import annotations

import errno
import os
import tarfile
from typing import Final

from awgbot.common import config
from awgbot.core.files.model import ExportSet
from awgbot.core.iface import opentext
from awgbot.core.iface.model import ConfHead
from awgbot.proto.errors import RemoteError
from awgbot.proto.types import SHAPES, IfName

SIDE_DIR: Final = "/root"                # выданные шлюзовые стороны линков: `gw-<линк>.conf`
EXPORT_MAX: Final = 8 << 20              # байт выгрузки: конфиги и стороны линков — килобайты, сервер — сотни КБ


class HostFilesRefused(Exception):
    """Служба хоста не ответила или отказала не по файлу: что в файле — не узнать.
    Текст — словами (`corewords`), `data` — данные отказа."""

    def __init__(self, text: str, e: RemoteError | None = None) -> None:
        super().__init__(text)
        self.name = e.name if e is not None else "failed"
        self.data = dict(e.data) if e is not None else {}


def conf_path(iface: str, stage: str = "live") -> str:
    """Путь конфига интерфейса в каталоге AWG — для слов отказа и гостя."""
    return f"{config.AWG_DIR}/{iface}.conf" + (".next" if stage == "next" else "")


def side_path(link: str, stage: str = "live") -> str:
    """Путь выданной шлюзовой стороны линка — для слов отказа."""
    return f"{SIDE_DIR}/gw-{link}.conf" + (".next" if stage == "next" else "")


def heads() -> tuple[ConfHead, ...]:
    """Открытое всех конфигов каталога AWG. Любой отказ — `HostFilesRefused`:
    перечень без непрочитанного конфига выглядел бы полным."""
    if config.GUEST:
        return _local_heads()
    from awgbot.infra import coreclient
    try:
        return tuple(coreclient.iface().heads())
    except RemoteError as e:
        raise _refused("конфиги интерфейсов AWG", e) from None


def open_text(iface: str, stage: str = "live") -> str:
    """Конфиг интерфейса (или `.next`) без значений ключей."""
    path = conf_path(iface, stage)
    if config.GUEST:
        return opentext.blank(_local(path))
    from awgbot.infra import coreclient
    try:
        return str(coreclient.iface().open_text(IfName(iface), "next" if stage == "next" else "live"))
    except RemoteError as e:
        raise _as_os(f"конфиг {iface}", e, path) from None


def side(link: str, stage: str = "live") -> str:
    """Выданная шлюзовая сторона линка (или `.next`) целиком."""
    path = side_path(link, stage)
    if config.GUEST:
        return _local(path)
    from awgbot.infra import coreclient
    try:
        return str(coreclient.files().side(IfName(link), "next" if stage == "next" else "live"))
    except RemoteError as e:
        raise _as_os(f"шлюзовая сторона линка {link}", e, path) from None


def text(path: str) -> str:
    """Файл конфига по пути, как его прежде открывал вызывающий: конфиг каталога
    AWG (`<имя>.conf`, `<имя>.conf.next`) — без ключей у службы хоста, выданная
    шлюзовая сторона (`/root/gw-<линк>.conf[.next]`) — целиком у неё же; иной путь
    (копия, разобранная во временном каталоге, свой файл процесса) — чтением
    самого процесса. Ошибки — как у `open_text` и `side`."""
    folder, _, base = path.rpartition("/")
    stage = "next" if base.endswith(".conf.next") else "live"
    stem = base.removesuffix(".next").removesuffix(".conf") if base.endswith((".conf", ".conf.next")) else ""
    if stem and folder == config.AWG_DIR.rstrip("/") and SHAPES[IfName](stem):
        return open_text(stem, stage)
    link = stem[3:] if stem.startswith("gw-") else ""
    if link and folder == SIDE_DIR and SHAPES[IfName](link):
        return side(link, stage)
    return _local(path)


def psk() -> str:
    """Общий ключ сервера, без пробелов по краям."""
    path = f"{config.AWG_DIR}/wireguard_psk.key"
    if config.GUEST:
        return _local(path).strip()
    from awgbot.infra import coreclient
    try:
        return str(coreclient.iface().psk())
    except RemoteError as e:
        raise _as_os("общий ключ сервера", e, path) from None


def export(kind: ExportSet, main: str, links: tuple[str, ...] = (), extra: str | None = None) -> list[tuple[str, bytes]]:
    """Выгрузка набора — (имя в копии, байты) по порядку core. Обязательного файла
    нет — `FileNotFoundError`; файл не прочитан — `OSError`; иной отказ —
    `HostFilesRefused`."""
    if config.GUEST:
        return _local_export(kind, main, links, extra)
    from awgbot.infra import coreclient
    try:
        fd = coreclient.files().export(kind, IfName(main), tuple(IfName(link) for link in links),
                                       IfName(extra) if extra is not None else None)
    except RemoteError as e:
        raise _as_os(f"выгрузка {kind}", e, conf_path(main)) from None
    return _members(fd)


def package_confs(main: str, extra: str | None) -> list[tuple[str, str]]:
    """Конфиги пакета резерва — (интерфейс, текст): сервера `main` и второго под
    переезд `extra`, если он есть. Конфиг сервера не прочитан или выгрузка не
    удалась — `AwgError` прежними словами чтения файла: пакет без конфига второго
    интерфейса выглядел бы полным."""
    from awgbot.infra.awg import AwgError
    try:
        got = dict(export("package", main, (), extra))
    except OSError as e:
        raise AwgError(f"Файл не читается: {e.filename or conf_path(main)} ({e.strerror or type(e).__name__})") from None
    except HostFilesRefused as e:
        raise AwgError(str(e)) from None
    out = [(main, got[f"awg/{main}.conf"].decode(errors="replace"))]
    if extra is not None and f"awg/{extra}.conf" in got:
        out.append((extra, got[f"awg/{extra}.conf"].decode(errors="replace")))
    return out


def as_os(e: HostFilesRefused, path: str) -> OSError:
    """Отказ службы хоста — ошибкой чтения файла (`EIO`, словами отказа), для
    вызывающих, чей договор — «не прочитан — `OSError`» и кто показывает причину."""
    return OSError(errno.EIO, str(e), path)


def _members(fd: int) -> list[tuple[str, bytes]]:
    """Члены `tar` из дескриптора: только обычные файлы, не больше предела в сумме."""
    out: list[tuple[str, bytes]] = []
    total = 0
    with os.fdopen(fd, "rb") as src, tarfile.open(fileobj=src, mode="r:") as tar:
        for info in tar:
            if not info.isfile():
                continue
            total += info.size
            if total > EXPORT_MAX:
                raise HostFilesRefused(f"выгрузка службы хоста больше {EXPORT_MAX} байт")
            got = tar.extractfile(info)
            out.append((info.name, got.read() if got is not None else b""))
    return out


def _as_os(what: str, e: RemoteError, path: str) -> Exception:
    """Ответ core о файле — ошибкой `open` с прежним путём; прочее — `HostFilesRefused`."""
    if e.name == "invalid" and e.data.get("why") == "unknown":
        return FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), path)
    if e.name == "failed" and e.data.get("why") == "read":
        code = getattr(errno, str(e.data.get("os") or ""), errno.EIO)
        return OSError(code, os.strerror(code), path)
    return _refused(what, e)


def _refused(what: str, e: RemoteError) -> HostFilesRefused:
    from awgbot.infra import corewords
    return HostFilesRefused(corewords.refusal(what, e), e)


def _local(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def _local_export(kind: str, main: str, links: tuple[str, ...], extra: str | None) -> list[tuple[str, bytes]]:
    """Гость: тот же набор своими чтениями — те же имена, порядок и правило «нет — пропуск»."""
    want = [(f"awg/{main}.conf", conf_path(main), kind == "package")]
    if kind == "backup":
        want += [x for link in links for x in ((f"root/gw-{link}.conf", side_path(link), False),
                                                (f"awg/{link}.conf", conf_path(link), False))]
    if extra is not None and kind != "pair":
        want.append((f"awg/{extra}.conf", conf_path(extra), False))
    out: list[tuple[str, bytes]] = []
    for name, path, needed in want:
        try:
            with open(path, "rb") as f:
                out.append((name, f.read()))
        except FileNotFoundError:
            if needed:
                raise
    return out


def _local_heads() -> tuple[ConfHead, ...]:
    """Гость: открытое своих конфигов — тем же разбором, что у core."""
    out: list[ConfHead] = []
    try:
        names = sorted(os.listdir(config.AWG_DIR))
    except (FileNotFoundError, NotADirectoryError):
        return ()
    for entry in names:
        name = entry.removesuffix(".conf")
        if name == entry or not SHAPES[IfName](name):
            continue
        try:
            text = _local(f"{config.AWG_DIR}/{entry}")
        except (FileNotFoundError, IsADirectoryError):
            continue
        out.append(opentext.head_of(IfName(name), text))
    return tuple(out)
