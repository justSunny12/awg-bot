"""
tools/restorefiles.py — разбор вывода входа слияния для сценария восстановления (`awg-bot restore --yes`, root).

Вход слияния идёт от пользователя агента, и всё, что он отдал, для root — недоверенное: имена, типы и размеры
членов архива, содержимое конфигов. Здесь это разбирается кодом с пределами, а не `tar`/`grep` оболочки.

`python -m tools.restorefiles names` — закрытый перечень файлов агента в каталоге частей (`agent/<файл>`),
которые вход может положить рядом с живыми под `.restore-new`: те же, что едут в копию. Сценарий не ищет
их в каталоге агента, а берёт отсюда.

`python -m tools.restorefiles links <итог слияния>` — линки слотов (`slots[].link_if`) и окна переезда (`windows`)
из итога слияния, по одному в строке: линки поднимает не сценарий, а модуль слотов агента, окном ведает переезд.

`python -m tools.restorefiles why <код> [<текст системы>]` — причина отказа восстановления словами
(`render/restore.py`, те же, что в чате).

`python -m tools.restorefiles unpack --tar <архив> --into <каталог>` — архив файлов службы хоста: только
обычные файлы с именами раскладки, каждый имя один раз, итог слияния — последним, предел на член и на сумму;
файлы ложатся в новый каталог `<каталог>` (0700, заводит сам) без следования ссылкам и поверх ничего. Конфиг
интерфейса или сторона шлюза с хуками awg-quick (они исполняются от root) — отказ; так же — с нуль-байтом или
со знаком вне печатного ASCII в ключе строки: такую строку разбор awg-quick и разбор здесь прочли бы по-разному.

Коды: 0 — сделано; 1 — архив не по форме; 2 — аргументы не те или файл не открыть; 3 — конфиг с хуками.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tarfile
from typing import IO, Final, Sequence

from awgbot.agent.backups.merging import DISPLAY, MEMBER_MAX, MERGE
from awgbot.agent.backups.model import conf_names
from awgbot.render.restore import restore_why

MERGE_MAX: Final = 4 << 20                 # байт итога слияния — как у постановки запрета (tools/fwdrop.py)
TOTAL_MAX: Final = 64 << 20                # байт архива целиком: конфиги и стороны — килобайты
MEMBERS_MAX: Final = 1024                  # членов архива: интерфейсов и шлюзов — единицы
MEMBER_FRAME: Final = 1536                 # байт заголовка члена с добивкой до блока — сверх его данных
_CONF: Final = re.compile(r"(awg/[A-Za-z0-9_.-]{1,15}|root/gw-[A-Za-z0-9_.-]{1,15})\.conf")
_PART_NAME: Final = re.compile(r"agent/[A-Za-z0-9_.-]+")
_IFACE: Final = re.compile(r"[A-Za-z0-9_.-]{1,15}")
# хуки awg-quick: исполняются от root при подъёме интерфейса
HOOK_KEYS: Final = frozenset({"preup", "postup", "predown", "postdown", "saveconfig"})
_IFS: Final = " \t\n"                    # края строки — как у разбора awg-quick (core/iface/strip.py)
_SPACE: Final = " \t\n\r\v\f"            # чем обрезается ключ
_KEY_BYTES: Final = frozenset(range(0x21, 0x7F)) | frozenset(b" \t\r\v\f")   # из чего может состоять ключ


class Bad(Exception):
    """Архив не по форме: причина — в тексте."""


class Hooked(Exception):
    """Конфиг из архива несёт хуки awg-quick: имя члена — в тексте."""


def layout_name(name: str) -> bool:
    """Имя члена — из раскладки выхода входа."""
    return ".." not in name and (name in (DISPLAY, MERGE) or _CONF.fullmatch(name) is not None)


def hooks(text: str) -> list[str]:
    """Ключи хуков в тексте конфига — разбором строк awg-quick: края без пробелов и табуляций, ключ — до
    первого «=» без комментария и пробелов, без учёта регистра. Секции не различаются: хук вне `[Interface]`
    awg-quick не исполнит, но конфигу с ним здесь всё равно не место."""
    got = []
    for raw in text.split("\n"):
        key = raw.strip(_IFS).split("#", 1)[0].split("=", 1)[0].strip(_SPACE)
        if key.lower() in HOOK_KEYS:
            got.append(key)
    return got


def strange(data: bytes) -> bool:
    """В конфиге нуль-байт или ключ строки (до «#» и первого «=») со знаком вне печатного ASCII. Bash в awg-quick
    режет строку на нуле и читает ключ в своей локали, а сверка хуков здесь — по байтам: невидимый пробел в начале,
    буква другого алфавита в имени ключа или нуль внутри него провели бы хук мимо сверки. Значения и комментарии
    не смотрятся: там ключи, адреса и подписи."""
    if b"\x00" in data:
        return True
    return any(set(raw.split(b"#", 1)[0].split(b"=", 1)[0]) - _KEY_BYTES for raw in data.split(b"\n"))


def _read(tar: tarfile.TarFile, info: tarfile.TarInfo, limit: int) -> bytes:
    f = tar.extractfile(info)
    if f is None:
        raise Bad(f"{info.name}: no data")
    data = f.read(limit + 1)
    if len(data) != info.size or len(data) > limit:
        raise Bad(f"{info.name}: size")
    return data


def members(src: IO[bytes]) -> list[tuple[str, bytes]]:
    """Члены архива по порядку; не по форме — `Bad`, конфиг с хуками — `Hooked`."""
    out: list[tuple[str, bytes]] = []
    seen: set[str] = set()
    total = 0
    try:
        with tarfile.open(fileobj=src, mode="r:") as tar:
            while (info := tar.next()) is not None:
                if len(out) >= MEMBERS_MAX:
                    raise Bad("members")
                if not layout_name(info.name) or info.name in seen:
                    raise Bad(f"name {info.name!r}")
                if not info.isreg():
                    raise Bad(f"{info.name}: type")
                limit = MERGE_MAX if info.name == MERGE else MEMBER_MAX
                if info.size > limit:
                    raise Bad(f"{info.name}: size")
                total += info.size
                if total > TOTAL_MAX:
                    raise Bad("total")
                data = _read(tar, info, limit)
                if _CONF.fullmatch(info.name) and (strange(data) or hooks(data.decode("latin-1"))):
                    raise Hooked(info.name)
                seen.add(info.name)
                out.append((info.name, data))
    except tarfile.TarError as e:
        raise Bad(f"tar: {e}") from None
    if not out or out[-1][0] != MERGE:
        raise Bad(f"{MERGE} not last")
    return out


def lay(got: list[tuple[str, bytes]], into: str) -> None:
    """Файлы — в новый каталог root: подкаталоги 0700, файлы 0600, ни поверх, ни по ссылке."""
    os.mkdir(into, 0o700)
    for name, data in got:
        parts = name.split("/")
        path = into
        for d in parts[:-1]:
            path = os.path.join(path, d)
            if not os.path.isdir(path):
                os.mkdir(path, 0o700)
        fd = os.open(os.path.join(path, parts[-1]), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)


def names() -> list[str]:
    """Файлы агента в каталоге частей, которые вход может положить рядом с живыми."""
    got = [n for n in conf_names() if _PART_NAME.fullmatch(n) and ".." not in n]
    return sorted(got)


def links(path: str) -> list[str]:
    """Линки слотов и окна переезда из итога слияния: имя — только по форме имени интерфейса. Файл не открыть или
    не JSON — `OSError`/`ValueError`."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as f:
        doc = json.loads(f.read(MERGE_MAX + 1)[:MERGE_MAX].decode("utf-8"))
    slots = doc.get("slots") if isinstance(doc, dict) else None
    got = [str(s.get("link_if")) for s in slots or [] if isinstance(s, dict) and isinstance(s.get("link_if"), str)]
    windows = doc.get("windows") if isinstance(doc, dict) else None
    got += [w for w in windows if isinstance(w, str)] if isinstance(windows, list) else []
    return sorted({n for n in got if _IFACE.fullmatch(n) and ".." not in n})


def _say(text: str) -> None:
    print(f"[awg-bot restorefiles] {text}", file=sys.stderr)


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["names"]:
        print("\n".join(names()))
        return 0
    if len(args) in (2, 3) and args[0] == "why":
        print(restore_why(args[1], args[2] if len(args) == 3 else ""))
        return 0
    if len(args) == 2 and args[0] == "links":
        try:
            found = links(args[1])
        except (OSError, ValueError) as e:
            _say(str(e))
            return 2
        print("\n".join(found))
        return 0
    pairs = dict(zip(args[1::2], args[2::2]))
    if len(args) != 5 or args[0] != "unpack" or set(pairs) != {"--tar", "--into"}:
        _say("usage: python -m tools.restorefiles names | links <итог> | why <код> [<текст>] | "
             "unpack --tar <архив> --into <каталог>")
        return 2
    try:
        fd = os.open(pairs["--tar"], os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as e:
        _say(str(e))
        return 2
    try:
        with os.fdopen(fd, "rb") as src:
            # предел — до разбора: архив больше суммы пределов не по форме, сколько бы в нём ни было членов
            if os.fstat(src.fileno()).st_size > TOTAL_MAX + MEMBERS_MAX * MEMBER_FRAME:
                raise Bad("archive size")
            got = members(src)
        lay(got, pairs["--into"])
    except Bad as e:
        _say(str(e))
        return 1
    except Hooked as e:
        _say(f"hooks: {e}")
        return 3
    except OSError as e:
        _say(str(e))
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
