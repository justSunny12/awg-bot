"""_views.py — виды экранов бота шлюза из прежних словарей частей и снимка панели.

Поля — ровно те, что читают тексты и клавиатуры; значения — те, что дал бы
прежний словарь на том же месте (`dict.get` с тем же умолчанием, что у текста).
Дробный замер — целым в своих долях: десятые доли процента и гигабайта замер и так
округляет до одного знака, температура — тысячные доли градуса (как её отдаёт
плата); возраст рукопожатия — миллисекундами с отброшенной дробью. Снимок
прежнего выпуска без поля — `None` или пусто, как его прочёл бы текст.
"""
from __future__ import annotations

import math
from typing import Any, cast

from awgbot.agent.gw.model import (DiskUse, LanBlock, OwnItem, OwnKind, OwnState, QuorumLine, Rejected,
                                   ReserveLine, Smb, SshLine, SshScreen, Status, StatusCheck, Throttled, UpdPanel,
                                   UpdState)

Rec = dict[str, Any]


def _int(v: object) -> int:
    return int(cast(Any, v) or 0)


def _str(v: object) -> str:
    return str(v or "")


def _strs(v: object) -> tuple[str, ...]:
    return tuple(str(x) for x in (v if isinstance(v, (list, tuple)) else []))


def _scaled(v: object, by: int) -> int | None:
    return None if v is None else int(round(float(cast(Any, v)) * by))


def _check(c: Any) -> StatusCheck:
    return StatusCheck(name=_str(c.name), ok=c.ok, detail=_str(c.detail), group=_str(getattr(c, "group", "")),
                       off=bool(getattr(c, "off", False)))


def _disk(d: Any) -> DiskUse | None:
    used, total, mount = ((d.get("used_gb"), d.get("total_gb"), d.get("mount")) if isinstance(d, dict)
                          else (d[0], d[1], d[2] if len(d) > 2 else ""))
    if used is None or total is None:
        return None                                   # текст такой носитель и так пропускает
    return DiskUse(used_deci=_scaled(used, 10) or 0, total_deci=_scaled(total, 10) or 0, mount=_str(mount))


def own_state(own: Rec) -> OwnState:
    rej = own.get("rej") or []
    return OwnState(active=bool(own.get("active")), state=_str(own.get("state")), pending=_int(own.get("pending")),
                    err=_str(own.get("err")),
                    rej=tuple(Rejected(domain=_str(r[0]), why=_str(r[1])) for r in rej
                              if isinstance(r, (list, tuple)) and len(r) >= 2),
                    err_os=_str(own.get("err_os")))


def _smb(svc: Rec) -> Smb:
    return Smb(active=bool(svc.get("active")), peer=_strs(svc.get("peer")), own=_strs(svc.get("own")),
               ever=bool(svc.get("ever")))


def _lan(lan: Rec) -> LanBlock | None:
    if not lan:
        return None
    svc, own = lan.get("svc"), lan.get("own")
    return LanBlock(iface=_str(lan.get("iface")), addr=_str(lan.get("addr")), resolver=_str(lan.get("resolver")),
                    uplink=_str(lan.get("uplink")), domains=_int(lan.get("domains")), nets=_int(lan.get("nets")),
                    updated_at=_str(lan.get("updated_at")), own_vpn=_int(lan.get("own_vpn")),
                    own_ru=_int(lan.get("own_ru")), lan_pkts=_int(lan.get("lan_pkts")),
                    svc=_smb(svc) if isinstance(svc, dict) and svc else None,
                    own=own_state(own) if isinstance(own, dict) and own else None)


def _ssh_line(ssh: Rec) -> SshLine | None:
    if not ssh:
        return None
    return SshLine(port=_int(ssh.get("port")), owner=_str(ssh.get("owner")), filter=bool(ssh.get("filter")),
                   allow=_int(ssh.get("allow")), sshd_down=bool(ssh.get("sshd_down")),
                   new_plumbing=bool(ssh.get("new_plumbing")))


def _rsv(rsv: Rec) -> ReserveLine | None:
    if not rsv:
        return None
    return ReserveLine(name=_str(rsv.get("name")), peer_name=_str(rsv.get("peer_name")), seen=_str(rsv.get("seen")),
                       since=_str(rsv.get("since")), open=bool(rsv.get("open")),
                       since_open=_str(rsv.get("since_open")), rx=_int(rsv.get("rx")), tx=_int(rsv.get("tx")),
                       share=bool(rsv.get("share")), tg_via=bool(rsv.get("tg_via")),
                       tg_since=_str(rsv.get("tg_since")), uplink_ip=_str(rsv.get("uplink_ip")))


def _quo(quo: Rec) -> QuorumLine | None:
    if not quo:
        return None
    return QuorumLine(name=_str(quo.get("name")), w=_str(quo.get("w")), since=_str(quo.get("since")),
                      reserve_online=bool(quo.get("reserve_online")), y=_int(quo.get("y")), v=_int(quo.get("v")))


def status(st: Any) -> Status:
    """Снимок панели (прежний `GwStatus`) — видом договора."""
    age = st.handshake_age
    thr = st.throttled
    disks = [d for d in (_disk(x) for x in (getattr(st, "disks", None) or [])) if d is not None]
    return Status(
        link_up=bool(st.link_up),
        handshake_age_ms=None if age is None else max(0, math.floor(float(age) * 1000)),
        checks=[_check(c) for c in st.checks],
        temp_milli=_scaled(st.temp, 1000),
        throttled=None if thr is None else Throttled(now=_strs(thr.get("now")), ever=_strs(thr.get("ever"))),
        cpu_deci=_scaled(st.cpu, 10), ram_deci=_scaled(st.ram, 10),
        ram_free_mb=st.ram_free_mb, ram_used_mb=getattr(st, "ram_used_mb", None),
        ram_total_mb=getattr(st, "ram_total_mb", None),
        disk_free_deci=_scaled(st.disk_free_gb, 10), disks=disks,
        smart=st.smart, uptime_seconds=None if st.uptime_seconds is None else int(st.uptime_seconds),
        hostname=_str(st.hostname), server_name=_str(st.server_name), module_version=_str(st.module_version),
        srcversion=_str(st.srcversion), kernels_missing=[str(k) for k in st.kernels_missing or []],
        kernels_total=_int(st.kernels_total), month_rx=_int(st.month_rx), month_tx=_int(st.month_tx),
        mark_status=_str(getattr(st, "mark_status", "")),
        lan=_lan(getattr(st, "lan", None) or {}), ssh=_ssh_line(getattr(st, "ssh", None) or {}),
        rsv=_rsv(getattr(st, "rsv", None) or {}), quo=_quo(getattr(st, "quo", None) or {}),
        ts=_str(st.ts))


def ssh_screen(scr: Rec) -> SshScreen:
    """Раздел «🛡 SSH-доступ» (прежний словарь экрана) — видом договора."""
    op = scr.get("owner_port")
    return SshScreen(port=_int(scr.get("port")), sshd_down=bool(scr.get("sshd_down")),
                     ports=[int(p) for p in scr.get("ports") or []],
                     conf_ports=[int(p) for p in scr.get("conf_ports") or []],
                     owner=_str(scr.get("owner")), owner_port=None if op is None else int(op),
                     owner_detail=_str(scr.get("owner_detail")), owner_files=list(_strs(scr.get("owner_files"))),
                     filter=bool(scr.get("filter")), allow=list(_strs(scr.get("allow"))),
                     unresolved=list(_strs(scr.get("unresolved"))), held=list(_strs(scr.get("held"))),
                     admin_ips=list(_strs(scr.get("admin_ips"))), server=_str(scr.get("server")),
                     lan=list(_strs(scr.get("lan"))), peer_nets=list(_strs(scr.get("peer_nets"))),
                     new_plumbing=bool(scr.get("new_plumbing")), ufw=bool(scr.get("ufw")),
                     omv_rules=_int(scr.get("omv_rules")))


def own_items(items: list[tuple[str, str]]) -> list[OwnItem]:
    """Свои домены из скрипта: вид — «vpn» или «ru», прочего скрипт не печатает."""
    return [OwnItem(kind=cast(OwnKind, kind), domain=str(dom)) for kind, dom in items if kind in ("vpn", "ru")]


def upd_panel(upd: Rec, server_bot: dict[str, str]) -> UpdPanel:
    """Строка команды обновления; у неудачи — бот сервера для ссылки, как у прежней панели."""
    state = _str(upd.get("state"))
    if state not in ("updating", "failed"):
        return UpdPanel(state="")
    return UpdPanel(state=cast(UpdState, state), target=_str(upd.get("target")), prev=_str(upd.get("prev")),
                    error=_str(upd.get("error")), how=_str(upd.get("how")), why=_str(upd.get("why")),
                    tries=_int(upd.get("tries")), server_bot=dict(server_bot) if state == "failed" else {})
