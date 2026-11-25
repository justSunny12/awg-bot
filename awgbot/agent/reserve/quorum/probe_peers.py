"""probe_peers.py — пиры-зонды на основном интерфейсе AWG сервера и уборка хоста, когда пары нет.

Зонд узла состава — пир основного интерфейса с адресом узла из блока зондов; рядом — второй адрес интерфейса, адрес
ответчика своей линии. Сверка приводит пиры к записи: лишний зонд снимается, адрес ответчика другой линии (остался от
прежней пары) снимается после него, адрес своей линии кладётся строго раньше пиров — адреса зондов лежат в его сети,
и без него служба хоста пир не примет. Пир устройства (адрес подсети пользователей) сверка не трогает.

Без пары зонды и адреса блока снимаются все, пространство зондов службы хоста стирается. «Не узнать» (чтение
сорвалось) — не «пиров нет»: такой проход ничего не снимает и считается неудачным.

Соседи зовутся вне транзакций. У исключения соседа в журнал идёт код или имя типа; ключей в строках нет.
"""
from __future__ import annotations

import logging
from typing import Final, Sequence

from awgbot.agent.kernel.host.errors import HostRefused
from awgbot.agent.peers import api as peers_api
from awgbot.agent.quorum.model import is_probe_peer
from awgbot.agent.reserve.quorum.api import QuoRefused, QuorumHost
from awgbot.agent.reserve.quorum.probe_model import ProbeNode
from awgbot.agent.wire.quorum import addrs as qaddrs
from awgbot.agent.wire.quorum.nodes import Side
from awgbot.proto.types import IfAddr4, IfName, WgKey

log = logging.getLogger("awgbot.agent.reserve")

Read = tuple[IfName, list[IfAddr4], dict[WgKey, str]]


def err(e: BaseException) -> str:
    """Что о сбое соседа идёт в журнал: код отказа либо имя типа (текст исключения мог бы нести чужие данные)."""
    if isinstance(e, QuoRefused):
        return str(e.code)
    if isinstance(e, HostRefused):
        return f"{e.refusal.code}:{e.refusal.why}"
    return type(e).__name__


def main_iface(peers: peers_api.Api) -> IfName | None:
    for iface in peers.ifaces():
        if iface.role == "main":
            return iface.name
    return None


def _bare(allowed: Sequence[object]) -> str:
    return str(allowed[0]).split("/", 1)[0].strip() if allowed else ""


class ProbePeers:
    def __init__(self, peers: peers_api.Api, host: QuorumHost) -> None:
        self._peers: Final = peers
        self._host: Final = host

    def _read(self) -> Read | None:
        """(основной интерфейс, его адреса, стоящие зонды: ключ → адрес); не узнать — `None`."""
        try:
            iface = main_iface(self._peers)
            if iface is None:
                log.warning("%s err=%s", "probe_peers_read", "no_iface")
                return None
            addrs_if = list(self._peers.addrs(iface))
            live = list(self._peers.show(iface))
        except Exception as e:                           # noqa: BLE001 — не узнать: ничего не снимается
            log.warning("%s err=%s", "probe_peers_read", err(e))
            return None
        standing = {p.pub: _bare(p.allowed) for p in live if is_probe_peer(addrs_if, [str(a) for a in p.allowed])}
        return iface, addrs_if, standing

    def _drop(self, iface: IfName, pub: WgKey) -> bool:
        try:
            self._peers.drop(iface, pub)
        except Exception as e:                           # noqa: BLE001 — остальные пиры идут
            log.warning("%s err=%s", "probe_peer_drop", err(e))
            return False
        return True

    def _addr_drop(self, iface: IfName, cidr: IfAddr4) -> bool:
        try:
            self._peers.addr_drop(iface, cidr)
        except Exception as e:                           # noqa: BLE001
            log.warning("%s err=%s", "probe_addr_drop", err(e))
            return False
        return True

    # ── сверка: пара есть ────────────────────────────────────────────────────
    def sync(self, side: Side, nodes: Sequence[ProbeNode]) -> None:
        got = self._read()
        if got is None:
            return
        iface, addrs_if, standing = got
        want = {n.pub: n for n in nodes}
        for pub, addr in standing.items():
            node = want.get(pub)
            if node is None or str(node.addr) != addr:
                self._drop(iface, pub)
        own = qaddrs.responder_cidr(side)
        for cidr in addrs_if:
            # адрес ответчика другой линии: с ним правило зондов считало бы чужую сеть своей
            if qaddrs.is_probe(str(cidr)) and str(cidr).strip() != str(own):
                self._addr_drop(iface, cidr)
        try:
            self._peers.addr_put(iface, own)
        except Exception as e:                           # noqa: BLE001 — адрес мог стоять: пиры всё равно пробуются
            log.warning("%s err=%s", "probe_addr_put", err(e))
        for n in nodes:
            if standing.get(n.pub) == str(n.addr):
                continue
            try:
                self._peers.probe_put(iface, n.pub, n.psk, n.addr)
            except Exception as e:                       # noqa: BLE001 — остальные узлы идут
                log.warning("%s node=%s err=%s", "probe_peer_put", n.node, err(e))

    # ── уборка: пары нет ─────────────────────────────────────────────────────
    def clean(self) -> bool:
        """Один проход уборки; `True` — удачный (в том числе когда убирать было нечего)."""
        swept = self._sweep()
        return self._wipe() and swept

    def _sweep(self) -> bool:
        got = self._read()
        if got is None:
            return False
        iface, addrs_if, standing = got
        ok = True
        for pub in standing:
            ok = self._drop(iface, pub) and ok
        if not ok:
            return False                                 # адрес снимается после пиров: с оставшимся пиром он нужен
        for cidr in addrs_if:
            if qaddrs.is_probe(str(cidr)):
                ok = self._addr_drop(iface, cidr) and ok
        return ok

    def _wipe(self) -> bool:
        try:
            st = self._host.quo_state()
        except Exception as e:                           # noqa: BLE001 — не узнать: стирать вслепую не будем
            log.warning("%s err=%s", "probe_state", err(e))
            return False
        if not (st.ns or st.ifaces):
            return True
        try:
            self._host.quo_wipe()
        except Exception as e:                           # noqa: BLE001
            log.warning("%s err=%s", "probe_wipe", err(e))
            return False
        return True


__all__ = ["ProbePeers", "err", "main_iface"]
