"""conf.py — текст конфига интерфейса AWG: разбор и сборка, без хоста.

Конфиг делится на заголовок (`[Interface]` как есть, вместе с комментариями и
закомментированными параметрами) и блоки `[Peer]`. Правка конфига, который служба хоста
ведёт файлом (линки, аплинк шлюза, клоны зоны), заголовок не трогает, блоки чужих пиров переносит строка
в строку; между блоками — одна пустая строка, в конце файла — один перевод строки.
"""
from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass
from typing import Final, Sequence

from awgbot.core.iface.model import LINE_VALUE, ConfHead, ConfPeer, Peer
from awgbot.proto.types import IfName, Net4, WgKey

# Параметры протокола, которые нужны конфигам устройств. Читаются все известные
# приложению: прочитанное пустым в конфиг устройства не попадает, а непрочитанный
# нужный дал бы конфиг, который молча не подключается.
OBF_KEYS: Final = (
    "Jc", "Jmin", "Jmax", "S1", "S2", "S3", "S4",
    "H1", "H2", "H3", "H4", "I1", "I2", "I3", "I4", "I5",
    "HeaderProtectionKey", "ContentPaddingAddition",
    "RekeyAfterTime", "RekeyTimeout", "RejectAfterTime",
    "KeepaliveTimeout", "MaxHandshakeAttempts",
    "RandomTrailers", "DisableCookies",
)
JOIN_STAMP: Final = "# awg-bot: сопряжение "     # штамп сопряжения стороны сервера (кладёт скрипт линка слота)
JOIN_STAMP_LINES: Final = 5                     # в стольких первых строках конфига ищется штамп
_KEY: Final = re.compile(r"[A-Za-z0-9+/]{43}=")
_ADDRESS: Final = re.compile(r"^[ \t]*Address[ \t]*=[ \t]*(.*)$", re.MULTILINE)
_ADDRESS_LINE: Final = re.compile(r"^[ \t]*Address[ \t]*=[ \t]*(.*)$")
_LISTEN: Final = re.compile(r"(?m)^\s*ListenPort\s*=\s*(\d+)")
_DIGITS: Final = 18                      # знаков числа порта: длиннее — не порт и не целое провода
_TABLE_OFF: Final = re.compile(r"(?m)^\s*Table\s*=\s*off\b")


@dataclass
class Block:
    """Блок `[Peer]`: открытый ключ и строки как в файле (без пустых)."""
    pub: str | None
    lines: list[str]


def param(text: str, key: str, *, commented: bool = True) -> str | None:
    """Значение `key = …` из конфига; `None` — ключа нет. Закомментированная
    строка тоже считается (`I1`–`I5` в конфиге сервера бывают закомментированы,
    а конфигам устройств нужны) — кроме случая `commented=False`."""
    lead = r"#?[ \t]*" if commented else ""
    found = re.search(rf"^[ \t]*{lead}{re.escape(key)}[ \t]*=[ \t]*(.*)$", text, re.MULTILINE)
    return None if found is None else found.group(1).strip()


def split(text: str) -> tuple[str, list[Block]]:
    """Конфиг → заголовок и блоки пиров. Пустые строки внутри блоков и между
    ними отбрасываются."""
    lines = text.splitlines()
    first = next((i for i, line in enumerate(lines) if line.strip() == "[Peer]"), len(lines))
    header = "\n".join(lines[:first]).rstrip()
    blocks: list[Block] = []
    cur: Block | None = None
    for line in lines[first:]:
        bare = line.strip()
        if bare == "[Peer]":
            if cur is not None:
                blocks.append(cur)
            cur = Block(None, ["[Peer]"])
        elif cur is not None:
            if bare == "":
                continue
            cur.lines.append(line.rstrip())
            if bare.startswith("PublicKey") and "=" in bare:
                cur.pub = bare.split("=", 1)[1].strip()
    if cur is not None:
        blocks.append(cur)
    return header, blocks


def build(header: str, blocks: Sequence[Block]) -> str:
    """Заголовок и блоки → текст конфига."""
    if not blocks:
        return header.rstrip() + "\n"
    return header.rstrip() + "\n\n" + "\n\n".join("\n".join(b.lines) for b in blocks) + "\n"


def block_of(peer: Peer) -> Block:
    lines = ["[Peer]", f"PublicKey = {peer.pub}"]
    if peer.psk is not None:
        lines.append(f"PresharedKey = {peer.psk}")
    lines.append("AllowedIPs = " + ", ".join(peer.ips))
    return Block(peer.pub, lines)


def block_value(block: Block, key: str) -> str | None:
    """Значение первой строки `key = …` блока пира; нет — `None`."""
    for line in block.lines:
        name, sep, value = line.partition("=")
        if sep and name.strip() == key:
            return value.strip()
    return None


def peers_of(blocks: Sequence[Block]) -> tuple[ConfPeer, ...]:
    """Пиры конфига: открытый ключ и разрешённые адреса IPv4. Блок без годного
    ключа пропускается, негодная или не IPv4 запись адреса — тоже."""
    out: list[ConfPeer] = []
    for block in blocks:
        if block.pub is None or _KEY.fullmatch(block.pub) is None:
            continue
        nets: list[Net4] = []
        raw: list[str] = []
        for line in block.lines:
            name, _, value = line.partition("=")
            if name.strip() != "AllowedIPs":
                continue
            raw.append(value.strip()[:LINE_VALUE])
            for item in value.split("#", 1)[0].split(","):
                net = _net4(item.strip())
                if net is not None and net not in nets:
                    nets.append(net)
        out.append(ConfPeer(WgKey(block.pub), tuple(nets), tuple(raw)))
    return tuple(out)


def allowed_lines(blocks: Sequence[Block]) -> tuple[str, ...]:
    """Значения строк `AllowedIPs` всех блоков пиров как записаны — и тех, чей
    ключ не по форме: работать такой пир не может, но адрес в конфиге занят им
    так же, и выдать его второй раз нельзя."""
    out: list[str] = []
    for block in blocks:
        for line in block.lines:
            name, _, value = line.partition("=")
            if name.strip() == "AllowedIPs":
                out.append(value.strip()[:LINE_VALUE])
    return tuple(out)


def nets_of(lines: Sequence[str]) -> tuple[ipaddress.IPv4Network, ...]:
    """Сети IPv4 адресов интерфейса — по значениям строк `Address` (в каждой — через
    запятую; негодное и не IPv4 пропущено)."""
    out: list[ipaddress.IPv4Network] = []
    for value in lines:
        for item in value.split("#", 1)[0].split(","):
            try:
                out.append(ipaddress.IPv4Interface(item.strip()).network)
            except ValueError:
                continue
    return tuple(out)


def addr_lines(text: str) -> tuple[str, ...]:
    """Значения строк `Address` конфига как записаны (их бывает несколько, в
    каждой — через запятую). У пиров таких строк нет."""
    return tuple(m.group(1).strip()[:LINE_VALUE] for m in _ADDRESS.finditer(text))


def same_addr(value: str, cidr: str) -> bool:
    """Строка `Address` со значением `value` — это адрес `cidr` (комментарий после `#` не в счёт)."""
    return value.split("#", 1)[0].strip() == cidr


def with_addr(text: str, cidr: str) -> tuple[str, bool]:
    """Конфиг со строкой `Address = cidr` сразу после первой строки `Address`
    (уже есть — как был). (текст, добавлено ли)."""
    lines = text.split("\n")
    first = None
    for i, line in enumerate(lines):
        found = _ADDRESS_LINE.match(line)
        if found is None:
            continue
        if first is None:
            first = i
        if same_addr(found.group(1), cidr):
            return text, False
    if first is None:
        return text, False
    lines.insert(first + 1, f"Address = {cidr}")
    return "\n".join(lines), True


def without_addr(text: str, cidr: str) -> tuple[str, bool]:
    """Конфиг без строки `Address = cidr`. (текст, убрано ли)."""
    kept: list[str] = []
    dropped = False
    for line in text.split("\n"):
        found = _ADDRESS_LINE.match(line)
        if found is not None and same_addr(found.group(1), cidr):
            dropped = True
            continue
        kept.append(line)
    return "\n".join(kept), dropped


def head_of(name: IfName, text: str) -> ConfHead:
    """Открытое конфига без ключей: порт приёма (первая строка `ListenPort`, число как
    записано — диапазон проверяет тот, кто его ставит), `Table = off`, штамп
    сопряжения в первых строках, значения строк `Address`. Факты разбираются теми же
    выражениями, какими их прежде читал сборщик таблицы файервола хоста прямо из файла."""
    listen = _LISTEN.search(text)
    digits = listen.group(1) if listen else ""
    head = text.splitlines()[:JOIN_STAMP_LINES]
    return ConfHead(name=name, port=int(digits) if 0 < len(digits) <= _DIGITS else None,
                    table_off=table_off(text), joining=any(line.startswith(JOIN_STAMP) for line in head),
                    addrs=addr_lines(text))


def table_off(text: str) -> bool:
    """`Table = off`: так выглядит линк и аплинк шлюза — таблицу интерфейса сервера ведёт awg-quick."""
    return _TABLE_OFF.search(text) is not None


def _net4(text: str) -> Net4 | None:
    try:
        return Net4(str(ipaddress.IPv4Network(text, strict=False)))
    except ValueError:
        return None


def is_key(text: str) -> bool:
    """Похоже ли на ключ WireGuard: base64 от 32 байт."""
    return _KEY.fullmatch(text) is not None
