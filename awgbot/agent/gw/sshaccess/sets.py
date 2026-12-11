"""sets.py — наборы с динамикой таблицы обвязки шлюза к желаемому: адреса списка входа (`ssh_allow4`,
IPv6 к SSH не пускается никто), туннельные записи списка (`tunnel_ssh4`), сервер (`server4`), локальная сеть внешнего интерфейса
(`lan4`, `lan6`; DHCP, RA и DHCPv6 меняют подсеть и префикс).

Набор, чей состав не узнать (подсеть не определилась, хост сервера не прочитан, подсети туннеля не узнать), не
трогается: его держит скрипт обвязки или прошлая сверка. Подсети туннеля, хост сервера и подсети локальной сети
(`lan_nets`, `lan_nets6`) такт берёт из обхода `gw.host` этого же такта (`ctx.around_of`), вне такта — живьём
(`Ctx.around`); своих чтений маршрутов у модуля нет. Разрешились все имена — их
адреса запоминаются в `firewall.env` (`SSH_ALLOW_RESOLVED`): скрипт кладёт их в набор до первого такта после
перезагрузки; DNS молчит — файл не трогается, в наборе — прежний адрес. Наборов в таблице нет (обвязка выставлена не целиком) — правило встаёт
перевыставлением обвязки, не чаще раза в `gw.host.model.REASSERT_GAP_S`.
"""
from __future__ import annotations

import logging
from typing import Final, Sequence

from awgbot.agent.gw.host.model import Table
from awgbot.agent.gw.sshaccess import nets
from awgbot.agent.gw.sshaccess.ctx import Around, Ctx, allow_of
from awgbot.agent.kernel.host import HostRefused
from awgbot.core.fw.model import GwDynSet, GwLocal, NetAny
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.agent.gw.sshaccess")

_ORDER: Final[tuple[GwDynSet, ...]] = ("ssh_allow4", "tunnel_ssh4", "server4", "lan4", "lan6")


def desired(ctx: Ctx, local: GwLocal, around: Around) -> dict[GwDynSet, list[str]]:
    """Желаемый состав наборов, которые удалось узнать; запоминает адреса имён в файле, если разрешились все."""
    res = ctx.resolve(allow_of(local), local)
    if res.fresh is not None:
        want = tuple(NetAny(a) for a in res.fresh)
        if want != tuple(local.ssh_allow_resolved or ()):
            try:
                ctx.host.local_put(GwLocal(ssh_allow_resolved=want))
            except HostRefused as e:
                log.warning("шлюз: адреса имён списка входа не запомнены: %s", e)
    out: dict[GwDynSet, list[str]] = {"ssh_allow4": nets.collapse(res.v4)}
    if around.tunnel is not None:
        out["tunnel_ssh4"] = nets.collapse([a for a in res.v4 if nets.inside(a, around.tunnel)])
    server = ctx.server4(around.server)
    if server is not None:
        out["server4"] = nets.collapse(server)
    plumbing = around.plumbing
    if plumbing is None:
        return out
    if plumbing.lan_nets:                     # маршрута нет, подсетей нет или не узнать — набор не трогается
        out["lan4"] = nets.collapse([str(n) for n in plumbing.lan_nets])
    # не узнать или префиксов нет — набор не трогается, как `lan4`: пустой ответ бывает и окном перенастройки
    # сети (netplan apply, ожидание RA), и сужение до локальных диапазонов отрезало бы локальную сеть на такт
    if plumbing.lan_nets6:
        out["lan6"] = nets.collapse([str(n) for n in plumbing.lan_nets6] + list(nets.LOCAL6))
    return out


def _same(live: Sequence[str], want: Sequence[str]) -> bool:
    return {nets.bare(e) for e in live} == {nets.bare(e) for e in want}


def sync(ctx: Ctx, local: GwLocal, around: Around, table: Table | None = None) -> bool:
    """Привести наборы к желаемому. `around` — факты вокруг модуля (в такте — из обхода, вне такта — живьём);
    `table` — уже снятая таблица такта: совпавший набор не ставится, отсутствие набора видно без обращения к хосту.
    Ответ — все узнанные наборы стоят по желаемому."""
    want = desired(ctx, local, around)
    live = {s.name: s.items for s in table.sets} if table is not None and table.present else None
    applied = True
    absent = False
    for name in _ORDER:
        if name not in want:
            continue
        if live is not None:
            if name not in live:
                absent = True
                continue
            if _same(live[name], want[name]):
                continue
        try:
            ctx.host.set_put(name, want[name])
        except HostRefused as e:
            if e.refusal.code == "invalid" and e.refusal.why == "absent":
                absent = True
            else:
                log.warning("шлюз: набор %s не приведён: %s", name, e)
                applied = False
    if absent:
        applied = False
        try:
            got = ctx.reassert("ssh_filter", throttled=True)
            if got.state not in ("done", "throttled"):
                log.warning("шлюз: обвязка без наборов SSH не перевыставлена: %s %s", got.state, got.why)
        except (HostRefused, ApiError) as e:
            log.warning("шлюз: обвязка без наборов SSH не перевыставлена: %s", e)
    return applied


__all__ = ["desired", "sync"]
