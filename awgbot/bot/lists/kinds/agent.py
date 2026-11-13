"""agent.py — виды бота шлюза (в чате только администратор): откуда SSH открыт изнутри, имена
SSH-доступа, которые не резолвятся, адреса в туннеле своей сети.

Читают договор шлюза клиентом агента события (`gw.ssh_screen`, `gw.link`). Виды открываются только
из события чата (ссылка «и ещё N», листание); без клиента агента вида нет.
"""
from __future__ import annotations

from typing import Any

from awgbot.bot import ui
from awgbot.bot.callbacks import GwCB
from awgbot.bot.texts import lists as tl

from .. import Kind, View, register

ADMIN = ("admin",)


def _agent() -> Any:
    from awgbot.bot.screens import bridge
    return bridge.get("agent")


def _codes(items) -> list[str]:
    from awgbot.bot.texts.fmt import _e
    return [f"<code>{_e(str(x))}</code>" for x in items]


async def sshfrom(_ctx: Any, ref: int, key: str, chat_id: int) -> View | None:
    """Две группы с подписями: «Из локальной сети», «Из подсетей других шлюзов»;
    группа без подсетей не выводится. Якоря — по номеру группы: хвост
    «list-sshfrom-2» открывает страницу подсетей других шлюзов."""
    agent = _agent()
    if agent is None:
        return None
    st = await agent.gw.ssh_screen()
    lan, peers = list(st.lan), list(st.peer_nets)
    rows: list[str] = []
    labels: list[int] = []
    anchors: list[int] = []
    for label, nets in ((tl.SSHFROM_LAN, lan), (tl.SSHFROM_PEERS, peers)):
        anchors.append(len(rows))                    # и у пустой группы: номер группы в ссылке постоянный
        if nets:
            labels.append(len(rows))
            rows.append(ui.label(label))
            rows += _codes(nets)
    n = len(lan) + len(peers)
    return View(title=tl.SSHFROM_TITLE, rows=rows, count=tl.subnets_count(n) if n else "", empty=tl.SSHFROM_EMPTY,
                back=ui.back(GwCB(action="ssh")), labels=tuple(labels), anchors=tuple(anchors))


async def sshunres(_ctx: Any, ref: int, key: str, chat_id: int) -> View | None:
    """Имена без подписи — первая группа; прошлые адреса под подписью — вторая:
    хвост «list-sshunres-2» открывает страницу, где они начинаются."""
    agent = _agent()
    if agent is None:
        return None
    st = await agent.gw.ssh_screen()
    names, held = list(st.unresolved), list(st.held)
    rows = _codes(names)
    labels: tuple[int, ...] = ()
    anchors: tuple[int, ...] = (0,)
    if held:                                         # прошлые адреса этих имён — фильтр держит их
        labels, anchors = (len(rows),), (0, len(rows))
        rows += [ui.label(tl.SSHUNRES_HELD), *_codes(held)]
    return View(title=tl.SSHUNRES_TITLE, rows=rows, count=str(len(names)) if names else "", empty=tl.UNRES_EMPTY,
                back=ui.back(GwCB(action="ssh")), labels=labels, anchors=anchors)


async def tunaddr(_ctx: Any, ref: int, key: str, chat_id: int) -> View | None:
    agent = _agent()
    if agent is None:
        return None
    virtual = list((await agent.gw.link()).lan_virtual)
    return View(title=tl.TUNADDR_TITLE, rows=_codes(virtual), count=str(len(virtual)) if virtual else "",
                empty=tl.TUNADDR_EMPTY, back=ui.back(GwCB(action="lan")))


register(Kind("sshfrom", "gateway", ADMIN, sshfrom, anchored=True))     # 1 — локальная сеть, 2 — другие шлюзы
register(Kind("sshunres", "gateway", ADMIN, sshunres, anchored=True))   # 1 — имена, 2 — прошлые адреса
register(Kind("tunaddr", "gateway", ADMIN, tunaddr))
