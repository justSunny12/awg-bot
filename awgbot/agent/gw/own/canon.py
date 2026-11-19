"""canon.py — чистые правила своих списков на шлюзе: домен из ввода человека, ожидаемое содержимое файлов (база ⊕
правки), чем файлы отличаются от ожидаемого, списки помощника — в пары «домен → вид».

Домен из ввода чистится так же, как его всегда чистил помощник своих списков: схема (`https://`), путь, `www.`
спереди срезаются, регистр — строчный (служба хоста домен не чистит: не по форме — отказ всего вызова); что после этого не домен по правилу провода (`wire.gwchan.ownlists.valid_domain`), в
применение не идёт — исход `not_domain`, остальные домены той же правки применяются.
"""
from __future__ import annotations

import re
from typing import Final, Iterable, Mapping

from awgbot.agent.wire.gwchan.ownlists import DEL, KINDS, OwnKind, clean, valid_domain
from awgbot.core.lan.model import OwnLists

_SCHEME: Final = re.compile(r"^[a-zA-Z]+://")


def domain_of(raw: str) -> str:
    """Домен из ввода: схема, путь и `www.` срезаны, строчными; не домен — пусто."""
    d = _SCHEME.sub("", str(raw))
    d = d.split("/", 1)[0]
    if d.startswith("www."):
        d = d[4:]
    d = d.lower()
    return d if valid_domain(d) else ""


def local_of(lists: OwnLists) -> dict[str, OwnKind]:
    """Списки помощника → `{домен: вид}`; домен в обоих — «напрямую», как решает nft."""
    return clean([[d, "vpn"] for d in lists.vpn] + [[d, "ru"] for d in lists.ru])


def apply_events(base: Mapping[str, str], events: Iterable[object]) -> dict[str, str]:
    """База ⊕ правки (в порядке номеров) → ожидаемое содержимое файлов."""
    out = dict(base)
    rows = [e for e in events if isinstance(e, list) and len(e) >= 3 and isinstance(e[0], int)]
    for ev in sorted(rows, key=lambda e: int(e[0])):
        d, kind = str(ev[1] or "").strip().lower(), str(ev[2] or "")
        if kind == DEL:
            out.pop(d, None)
        elif kind in KINDS:
            out[d] = kind
    return out


def diff(local: Mapping[str, str], expected: Mapping[str, str]) -> list[tuple[str, str]]:
    """Чем файлы отличаются от ожидаемого: появилось — вид, пропало — `del`, сменило вид — новый вид. По алфавиту."""
    out: list[tuple[str, str]] = []
    for d in sorted(set(local) | set(expected)):
        a, b = expected.get(d), local.get(d)
        if a != b:
            out.append((d, b if b else DEL))
    return out


def split(items: Mapping[str, str]) -> tuple[list[str], list[str]]:
    """(«в туннель», «напрямую») по алфавиту — полный список помощнику."""
    vpn = sorted(d for d, k in items.items() if k == "vpn")
    ru = sorted(d for d, k in items.items() if k == "ru")
    return vpn, ru


def items_of(raw: object) -> dict[str, str]:
    """Хранимые домены канона (`{домен: вид}`), годные по правилу провода."""
    return dict(clean(raw)) if isinstance(raw, (dict, list)) else {}


__all__ = ["apply_events", "diff", "domain_of", "items_of", "local_of", "split"]
