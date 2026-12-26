"""run.py — сборка рядом: новая база, файлы 5.0.0, перечень владельцев и отчёт — в одном каталоге выхода.

    ROOT/…       файлы по их путям на хосте (`ROOT/etc/awg-bot/agent/app.yaml`, `ROOT/var/lib/awg-bot/bot.db`)
    owners       «владелец режим путь» — по строке на файл: раздаёт их шаг переключения
    report.txt   отчёт администратору
    counts       то, о чём спросили человека, — «имя=число»: вторая сборка обязана дать то же
    host         что понадобится шагам хоста (`rules.host`)
    was.db       снимок базы 4.2.0, с которого собрано: с ним же и сверяют — бот 4.2.0 тем временем работает
    done         сборка дошла до конца

Выход прежнего запуска убирается целиком; каталог, который собрала не эта программа, — отказ.
"""
from __future__ import annotations

import os
import shutil
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Final, Iterable

from ..admission.server import admin
from ..errors import MoveError
from ..moment import moment
from ..report import Report
from ..rules import files, gateway, host, server
from ..rules.people import Owner
from ..rules.settings import settings
from ..site import DB, Site
from ..source import dnsmasq, interfaces, state
from ..source.db import Base
from .db import NewBase
from .files import Out, put
from .rows import Rows

ROOT: Final = "root"
DONE: Final = "done"
WAS: Final = "was.db"
_OURS: Final = ".awg-u42"                                # каталог завела программа: такой она вправе убрать


def _fresh(out: Path) -> None:
    """Пустой закрытый каталог выхода. Ссылка и каталог без нашей метки — чужое."""
    try:
        if os.path.lexists(out):
            if out.is_symlink() or not (out / _OURS).is_file():
                raise MoveError(str(out), "exists")
            shutil.rmtree(out)
        out.mkdir(mode=0o700)
        (out / _OURS).touch(mode=0o600)
    except OSError as e:
        raise MoveError(str(out), "refused", type(e).__name__) from None


def _put(new: NewBase, rows: Iterable[Rows]) -> Counter[str]:
    laid: Counter[str] = Counter()
    for one in rows:
        laid[one.table] += new.put(one)
    return laid


def _server(site: Site, base: Base, new: NewBase, at: str, feeds: bool, report: Report) -> tuple[Out, ...]:
    who = admin(site)
    if who is None:
        raise MoveError("ADMIN_ID", "value")
    bot = (site.env.get("BOT_TOKEN") or "").partition(":")[0]
    moved = server.server(base, state.read(base), site.conf, Owner(who, bot), site.window, at, feeds)
    report.laid, report.keys = _put(new, moved.rows), moved.keys
    report.admin_had_profile, report.same_code = moved.admin_had_profile, moved.same_code
    ifaces = interfaces.server(site.conf, base, site.tree)
    report.hand = tuple((i.path, i.hand) for i in ifaces.own() if i.hand)
    report.peers = interfaces.unknown_peers(ifaces, base)
    report.service = sum(c["is_service"] == 1 for c in base.rows("clients", ("is_service",)))
    report.slots = tuple((int(str(g["id"])), str(g["label"] or "")) for g in base.rows("gateways", ("id", "label")))
    return files.links(site.tree, (files.SIDE.format(slot.link_if) for slot in ifaces.slots))


def _gateway(site: Site, base: Base, new: NewBase, at: str, report: Report) -> tuple[Out, ...]:
    ifaces = interfaces.gateway(site.conf, site.tree)
    moved = gateway.gateway(state.read(base), gateway.around(ifaces, at))
    report.laid, report.keys = _put(new, moved.rows), moved.keys
    report.dns_off = dnsmasq.goes(site.tree) and not dnsmasq.installed(site.tree)
    return files.links(site.tree, (ifaces.link.path,) if ifaces.link else ())


def _said(now: datetime | None) -> str:
    """Момент переноса для человека — по часам хоста, а не в поясе хранения."""
    return (now or datetime.now(timezone.utc)).astimezone().strftime("%d.%m.%Y %H:%M")


def run(site: Site, out: Path, now: datetime | None = None) -> Report:
    """Собрать выход; любой отказ оставляет каталог без отметки `done`."""
    at = moment(now or datetime.now(timezone.utc))
    _fresh(out)
    found = settings(site.conf, site.role)
    outs = [files.core(site.role, site.awg_dir), *found.files]
    feeds = None
    if site.role == "server":
        feeds = files.feeds(site.tree, at)
        outs += [files.bot(site.env), *(x for x in (feeds, files.awg_state(site.tree, bool(site.window.name))) if x)]
    else:
        outs += files.own_lists(site.tree)
    report = Report(role=site.role, at=_said(now), settings=found, env=site.env, strangers=files.strangers(site.tree, site.role))
    root = out / ROOT
    root.mkdir(mode=0o700)
    put(root, outs)
    new = root / DB.lstrip("/")
    new.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with Base(site.db) as live:
        live.copy(out / WAS)
    with NewBase(new, site.role) as base5, Base(out / WAS) as base:
        if site.role == "server":
            links = _server(site, base, base5, at, feeds is not None, report)
        else:
            links = _gateway(site, base, base5, at, report)
        around = host.text(site, base)
    put(root, links)
    owners = [*outs, *links, Out(DB, b"", "agent")]
    put(out, (Out("/owners", "".join(f"{o.owner} {o.mode:04o} {o.path}\n" for o in owners).encode()),
              Out("/report.txt", report.text().encode()), Out("/counts", report.counts().encode()),
              Out("/host", around.encode()), Out(f"/{DONE}", b"")))
    return report
