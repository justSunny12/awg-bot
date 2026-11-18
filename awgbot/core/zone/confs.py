"""confs.py — тексты конфигов, которые служба хоста собирает для зоны из параметров: клон
интерфейса основы, зонд кворума, сторона постоянного линка слота.

Агент текстов конфигов не присылает: ключи и параметры приходят полями договора, а текст
— с хуками и директивами awg-quick или без них — составляется здесь. Значения параметров
протокола проверяются формой (числа обфускации, теги I1…I5): в конфиг, который исполняется
от root, не ляжет ни хук, ни лишняя строка.
"""
from __future__ import annotations

import re
from typing import Final

from awgbot.core.link.model import Conf
from awgbot.core.zone.model import Clone, Probe
from awgbot.proto.errors import invalid

_ENDPOINT: Final = re.compile(r"(?:[A-Za-z0-9][A-Za-z0-9.-]{0,62}|\[[0-9A-Fa-f:.]{2,45}\]):[1-9][0-9]{0,4}")
_OBF: Final = re.compile(r"[0-9]{1,10}(?:-[0-9]{1,10})?")
_OBF_KEYS: Final = frozenset({"Jc", "Jmin", "Jmax", "S1", "S2", "S3", "S4", "H1", "H2", "H3", "H4"})
# I1…I5 — последовательность тегов специальных пакетов AWG: `<b 0x…>`, `<r 16>`, `<t>`, `<rc 8>`, … (до 8192 знаков)
_ITAG_KEYS: Final = frozenset({"I1", "I2", "I3", "I4", "I5"})
_ITAGS: Final = re.compile(r"(?:<[a-z]{1,3}(?: (?:0x[0-9A-Fa-f]{1,4096}|[0-9]{1,10}))?>){1,64}")
# сторона линка слота в зоне: ключи, которые поднимает скрипт зоны (`awg setconf` без директив awg-quick,
# адрес — из Address); порт слушает хост. Хуков, DNS и Table здесь нет — их исполнил бы root
LINK_KEYS: Final = {"Interface": ("Address", "ListenPort", "PrivateKey", *sorted(_OBF_KEYS), *sorted(_ITAG_KEYS)),
                    "Peer": ("PublicKey", "PresharedKey", "Endpoint", "AllowedIPs", "PersistentKeepalive")}
_VALUE_BAD: Final = re.compile(r"[\x00-\x1f\x7f]")


def opt_ok(key: str, value: str) -> bool:
    """Параметр протокола по форме: число или диапазон обфускации, теги I1…I5."""
    if key in _ITAG_KEYS:
        return len(value) <= 8192 and _ITAGS.fullmatch(value) is not None
    return key in _OBF_KEYS and _OBF.fullmatch(value) is not None


def shared_psk(clone: Clone) -> str | None:
    """Общий ключ сервера по пирам клона: пиров основы заводит её агент, и ключ у них
    один. Ключ один у всех пиров, где он есть, — он; разные или ни одного — `None`
    (не угадываем)."""
    got = {str(p.psk) for p in clone.peers if p.psk}
    return next(iter(got)) if len(got) == 1 else None


def render_clone(clone: Clone, place: str = "clone") -> str:
    """Текст конфига клона — как собирает часть VPN пакета: без хуков и Table,
    пиры ровно те, что названы, у каждого один адрес /32."""
    lines = ["[Interface]", f"Address = {clone.addr}", f"ListenPort = {int(clone.port)}", f"PrivateKey = {clone.priv}"]
    if clone.mtu:
        lines.append(f"MTU = {int(clone.mtu)}")
    for o in clone.opts:
        if not opt_ok(o.key, o.value):
            raise invalid(f"{place}.opts.{o.key[:8]}", "shape")
        lines.append(f"{o.key} = {o.value}")
    out = "\n".join(lines)
    for p in clone.peers:
        block = ["[Peer]", f"PublicKey = {p.pub}"]
        if p.psk:
            block.append(f"PresharedKey = {p.psk}")
        block.append(f"AllowedIPs = {p.ip}/32")
        out += "\n\n" + "\n".join(block)
    return out + "\n"


def render_probe(probe: Probe) -> str:
    """Текст конфига зонда — как собирает сервер: свой адрес /32, ключ, параметры
    протокола второй стороны; один пир — ответчик."""
    if _ENDPOINT.fullmatch(probe.endpoint) is None or int(probe.endpoint.rsplit(":", 1)[1]) > 65535:
        raise invalid("probe.endpoint", "shape")
    lines = ["[Interface]", f"Address = {probe.addr}/32", f"PrivateKey = {probe.priv}"]
    for o in probe.opts:
        if not opt_ok(o.key, o.value):
            raise invalid(f"probe.opts.{o.key[:8]}", "shape")
        lines.append(f"{o.key} = {o.value}")
    lines += ["", "[Peer]", f"PublicKey = {probe.peer_pub}"]
    if probe.psk:
        lines.append(f"PresharedKey = {probe.psk}")
    lines += [f"AllowedIPs = {probe.allowed}/32", f"Endpoint = {probe.endpoint}", ""]
    return "\n".join(lines)


def render_link(conf: Conf) -> str:
    """Текст стороны линка слота для зоны: вид `link`, ровно одна `[Interface]` и один
    `[Peer]`, ключи — из `LINK_KEYS` без повторов, значения — одной строкой. Не так —
    `invalid{path: conf, why: whitelist}`. Строки ложатся в порядке, в каком названы."""
    if conf.kind != "link":
        raise invalid("conf.kind", "enum")
    sections: dict[str, list[tuple[str, str]]] = {}
    seen: dict[str, int] = {}
    for line in conf.lines:
        section = str(line.section)
        if seen.setdefault(section, int(line.index)) != int(line.index):
            raise invalid("conf", "whitelist")           # второй пир или вторая секция интерфейса
        canon = next((k for k in LINK_KEYS.get(section, ()) if k.lower() == str(line.key).lower()), None)
        value = " ".join(str(line.value).split())
        if canon is None or not value or _VALUE_BAD.search(str(line.value)) is not None:
            raise invalid("conf", "whitelist")
        items = sections.setdefault(section, [])
        if any(k == canon for k, _ in items):
            raise invalid("conf", "whitelist")
        items.append((canon, value))
    if set(sections) != {"Interface", "Peer"}:
        raise invalid("conf", "whitelist")
    out: list[str] = []
    for section in ("Interface", "Peer"):
        if out:
            out.append("")
        out.append(f"[{section}]")
        out += [f"{key} = {value}" for key, value in sections[section]]
    return "\n".join(out) + "\n"
