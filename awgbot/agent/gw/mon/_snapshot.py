"""_snapshot.py — снимок состояния шлюза для канала."""
from __future__ import annotations

from typing import TYPE_CHECKING

from awgbot.agent.gw.mon._ports import Rec

if TYPE_CHECKING:
    from awgbot.agent.gw.mon.ops import Mon


def gw_snapshot(m: "Mon") -> Rec:
    """Снимок состояния для канала.

    Берёт то, что тик уже снял: своего `nft` не зовёт, в сеть не ходит
    (инвариант снимка: без сети). Два чтения сверх этого — конфиг линка и
    `install/awg.lock`, оба локальные и оба по несколько сотен байт.
    """
    h, g = m.p.hooks, m.p.guard
    st = h.cached_status(24 * 3600)
    missing = h.peer_nets_missing(m.p.mem.attr("_guard_info"))
    snap = m.p.snap.collect(
        mark_status=h.gateway_mark_status(),
        egress_ok=st.egress_ok if st is not None else None,
        peer_nets=None if missing is None else (not missing, missing),
        agent_bot={"username": m.p.adapter.bot_username(),
                   "name": m.p.adapter.bot_name()},
        cfg=h.cfg_fingerprints())
    # адрес шлюза в локальной сети — его знает только агент (LAN_ADDR из
    # статуса обвязки): сервер подставляет его в настройку роутера; транзит
    # выключен — пусто. Ключ верхнего уровня снимка, сервер разбирает его сам.
    snap["lan_addr"] = (g.script_status().get("LAN_ADDR", "") or "") if g.lan_mode() else ""
    # резерв глазами шлюза: связь по awgrsv, доля, пересылка — только из локального
    try:
        snap["rsv"] = m.p.reserve.snapshot()
    except Exception:                                     # noqa: BLE001
        snap["rsv"] = None
    try:
        snap["quo"] = m.p.reserve.quorum_snapshot()
    except Exception:                                     # noqa: BLE001
        snap["quo"] = None
    return snap
