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
_DIR: Final = re.compile(r"""^\s*(?:export\s+)?CONFIG_DIR=["']?([^"'\s,#]*)""", re.MULTILINE)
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
    names = {n: kind for n, kind in (tree.names(D) or {}).items()
             if n not in _DISTRO and n[0] not in ".#" and n[-1] not in "~#"}
    files = (_MAIN, *(f"{D}/{n}" for n, kind in names.items() if kind == "file"))
    found = [p for p in files if p not in own and any(not _own_dir(x) for x in lines(tree, p))]
    # ссылку dnsmasq читает как файл; что за ней, отсюда не узнать — чужое
    linked = [f"{D}/{n}" for n, kind in names.items() if kind == "link" and f"{D}/{n}" not in own]
    default = tree.text(_DEFAULT) or ""
    other = _OPTS.search(default) or any(m.group(1).rstrip("/") not in ("", D) for m in _DIR.finditer(default))
    return (*found, *linked, *([_DEFAULT] if other else ()))


def _own_dir(line: str) -> bool:
    """Строка `conf-dir=` на сам /etc/dnsmasq.d (хвост — исключаемые окончания); другой каталог — чужие настройки."""
    key, _, value = line.partition("=")
    return key.strip() == "conf-dir" and value.split(",", 1)[0].strip().rstrip("/") == D


def installed(tree: Tree) -> bool:
    return tree.raw(INSTALLED) is not None


def goes(tree: Tree) -> bool:
    return (installed(tree) or bool(ours(tree))) and not foreign(tree)
