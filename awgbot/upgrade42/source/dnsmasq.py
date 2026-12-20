"""dnsmasq.py — общая служба dnsmasq шлюза: чьи в ней настройки и уйдёт ли она.

Уходит, если ею пользовался шлюз и чужих строк в ней нет, — кто её ставил, неважно. Оставленная без файлов шлюза, она
после перезагрузки заняла бы порт 53 на всех адресах, и экземпляр 5.0.0 не встал бы.
"""
from __future__ import annotations

import re
from typing import Final

from .files import Tree

D: Final = "/etc/dnsmasq.d"
INSTALLED: Final = "/etc/awg-gw/dnsmasq.installed"             # службу ставила 4.2.0
_MAIN: Final = "/etc/dnsmasq.conf"
_DEFAULT: Final = "/etc/default/dnsmasq"
_OPTS: Final = re.compile(r"""^\s*(?:export\s+)?DNSMASQ_OPTS=(?!\s*(?:""|'')?\s*(?:#|$))""", re.MULTILINE)
_OURS: Final = re.compile(r"awg-gw.*\.conf")
_DISTRO: Final = frozenset({"README", "ubuntu-fan"})           # кладёт пакет, службы не требует


def lines(tree: Tree, path: str) -> list[str]:
    """Действующие строки файла dnsmasq; файла нет — пусто."""
    return [line for raw in (tree.text(path) or "").splitlines() if (line := raw.partition("#")[0].strip())]


def ours(tree: Tree) -> tuple[str, ...]:
    """Файлы, которые положил шлюз 4.2.0."""
    return tuple(f"{D}/{n}" for n in tree.names(D) or {} if _OURS.fullmatch(n))


def foreign(tree: Tree) -> tuple[str, ...]:
    """Файлы с чужими настройками службы."""
    own = ours(tree)
    # dnsmasq читает каталог весь, кроме имён с точкой впереди, тильдой или решёткой
    files = (_MAIN, *(f"{D}/{n}" for n, kind in (tree.names(D) or {}).items()
                      if kind == "file" and n not in _DISTRO and n[0] not in ".#" and n[-1] not in "~#"))
    found = [p for p in files if p not in own and any(not x.startswith("conf-dir=") for x in lines(tree, p))]
    return (*found, *([_DEFAULT] if _OPTS.search(tree.text(_DEFAULT) or "") else ()))


def installed(tree: Tree) -> bool:
    return tree.raw(INSTALLED) is not None


def goes(tree: Tree) -> bool:
    return (installed(tree) or bool(ours(tree))) and not foreign(tree)
