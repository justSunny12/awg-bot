"""admission — можно ли начинать перенос: все условия по порядку, только чтением.

Допуск идёт дважды: пока 4.2.x работает и ещё раз, когда она остановлена, — между ними бот жил своей жизнью. Не
прочиталось — отказ, а не «чистая установка».
"""
from __future__ import annotations

from pathlib import Path

from .. import site as place
from ..errors import SourceError
from ..site import Site
from ..source import host, state, transactions
from ..source.db import Base
from ..source.files import Tree
from . import gateway, server
from .common import SUPPORTED, UNITS, About, ssh_closed
from .frame import Code, Refusal, Verdict, Warned, judge, name


def _refused(code: Code, *what: str) -> Verdict:
    return Verdict((Refusal(code, tuple(map(name, what))),))


def inspect(root: Path, facts: str, built: str = "") -> tuple[Verdict, Site | None]:
    """Приговор и установка, о которой он. Выпуск, настройки, роль и база — по одному: без них прочие признаки читаются не
    так или не читаются вовсе."""
    tree = Tree(root)
    try:
        version = host.version(tree)
        if version not in SUPPORTED:
            return _refused("version", version or host.CODE), None
        found = place.conf(tree)
    except SourceError as e:
        return _refused("version" if e.what == host.CODE else "conf", str(e)), None
    role = place.role(found)
    if role is None:
        return _refused("role"), None
    try:
        site = place.site(root, tree, found, role)
        with Base(site.db) as base:
            keys = state.read(base)
            about = About(site, base, keys, transactions.read(role, keys, base, tree, site.awg_dir),
                          host.units(tree, facts, UNITS), facts, built)
            refusals = judge(about, server.CHECKS if role == "server" else gateway.CHECKS)
            return Verdict(refusals, () if refusals else _warned(about)), site
    except SourceError as e:
        return _refused("read", str(e)), None


def _warned(a: About) -> tuple[tuple[Warned, tuple[str, ...]], ...]:
    out: list[tuple[Warned, tuple[str, ...]]] = []
    if a.site.role == "server" and (waiting := server.waiting(a)):
        out.append(("slot_update", waiting))
    if a.site.role == "gateway" and (added := gateway.drop_ins(a)):
        out.append(("drop_in", added))
    if ssh_closed(a):
        out.append(("ssh_closed", ()))
    return tuple(out)
