"""card.py — карточка «голоса о моём боте»: голосующие о лидере своей линии, порог, счёт «да», роль ответчика,
ограждение и ничья, общие сети голосующих.

Счёт, возраст проб, ограждение и ничья показываются, только когда лидер здесь и машина лидера есть; иначе счёта нет
(`yes` — `None`), голосующие «молчат», а взгляд голосующего берётся из его слова (`GwViews`: слово шлюза по его
каналу, слово второго сервера по каналу пары). В отъезде голосующие — свой сервер и шлюзы: они смотрят на клон у
второго сервера; счёт о клоне — у стороны кандидата своей линии (`back`): он известен — `yes` и `voters` её. Отказ чтений стороны лидера и строки автомата уходит
вызывающему: «не узнать» — не «кворума нет». Момент взгляда шлюза приводится к форме хранения по часам сервера
(строка — шлюза, его часы).

Общие сети — голосующие, выходящие в интернет из одной сети: их голоса зависят от одного провайдера. Источники адресов
читаются не чаще `SHARED_EVERY_S`; их сбой карточку не срывает — перечень пуст до следующего срока.

Память процесса — последний перечень общих сетей с отметкой монотонных часов. Базы тело не трогает, транзакций не
открывает; под замком памяти соседей и журнала нет.
"""
from __future__ import annotations

import ipaddress
import logging
import threading
from typing import Callable, Mapping

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.quorum.model import Members
from awgbot.agent.reserve.fsm.views import LeadView
from awgbot.agent.reserve.quorum.gw_views import GwViews
from awgbot.agent.reserve.quorum.probe_model import Addrs
from awgbot.agent.reserve.quorum.probe_peers import err
from awgbot.agent.reserve.quorum.serve_model import SHARED_EVERY_S, SHARED_PREFIX, LeadReads
from awgbot.agent.reserve.res.model import QuorumMine, Seen, SharedNet, Voter
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import SlotId
from awgbot.agent.wire.pair.st import StQuo
from awgbot.agent.wire.quorum.members import MembersForm
from awgbot.agent.wire.quorum.nodes import Node, is_server, other_side, parse_node
from awgbot.agent.wire.quorum.probe import Role, View
from awgbot.proto.types import Addr4, Moment, Net4

log = logging.getLogger("awgbot.agent.reserve")

_YES = ("see", "held")                   # «вижу» и «вижу, но держу обязательство» — оба за лидера


def moment_of(clock: Clock, text: str) -> Moment | None:
    """Момент со слов голосующего (его часы, его строка) — в форме хранения по часам сервера; пусто либо не разобрать
    — `None`."""
    if not text:
        return None
    try:
        # моменты сравниваются строками: доли секунды, `Z` и чужой пояс шлюза в ответ не идут
        return clock.moment(clock.parse(text))
    except (ValueError, OverflowError):
        # дата у края календаря с чужим поясом разбирается, но в пояс хранения не переводится
        return None


class Card:
    def __init__(self, lead: LeadReads, gw: GwViews, addrs: Addrs, slots: slots_api.Api, clock: Clock,
                 mono: Callable[[], float], *, lead_view: Callable[[], LeadView],
                 back: Callable[[], Seen | None]) -> None:
        self._lead = lead
        self._back = back
        self._gw = gw
        self._addrs = addrs
        self._slots = slots
        self._clock = clock
        self._mono = mono
        self._lead_view = lead_view
        self._lock = threading.Lock()
        self._shared: tuple[float, tuple[SharedNet, ...]] | None = None
        self._shared_bad = False

    def mine(self) -> QuorumMine | None:
        """Голоса о моём боте; пары или действующего состава нет — `None`."""
        st = self._lead.st_part()
        if st is None or not st.members:
            return None
        away = bool(self._lead.away())
        host: Node = other_side(st.l) if away else st.l
        rules = Members(MembersForm(st.l, st.g, tuple(st.members)))
        nodes = rules.voters(host)
        counted = (not away) and self._lead.tally() is not None
        ages: Mapping[Node, float] = self._lead.ages() if counted else {}
        views: Mapping[Node, View] = self._lead.views() if counted else {}
        rows = tuple(self._voter(node, ages, views, int(st.tm.yes_window_seconds)) for node in nodes)
        yes = sum(1 for row in rows if row.view in _YES and not row.silent) if counted else None
        role: Role | None = self._lead.role()
        if role is None:
            role = "follow" if away else "lead"
        lv = self._lead_view()
        fenced = lv.fenced if counted and role == "fenced" else None
        # в отъезде счёт о клоне ведёт сторона кандидата своей линии; дома её не спрашивают
        seen = self._back() if away else None
        voters = len(nodes)
        if seen is not None:
            yes, voters = seen.y, seen.v
        return QuorumMine(voters=voters, threshold=rules.t(host), leader_here=not away, yes=yes, role=role,
                          fenced_since=fenced.since if fenced is not None else None,
                          tie_since=lv.tie_since if counted else None, back=seen is not None, members=rows,
                          shared=self._shared_nets(st))

    def forget(self) -> None:
        """Пары больше нет: перечень общих сетей — прочь (следующее чтение спросит источники сразу), а с ним и
        отметка идущего сбоя источников: у новой пары свой эпизод, строка о её сбое пишется заново."""
        with self._lock:
            self._shared = None
            self._shared_bad = False

    # ── строка голосующего ───────────────────────────────────────────────────
    def _voter(self, node: Node, ages: Mapping[Node, float], views: Mapping[Node, View], window: int) -> Voter:
        gateway = not is_server(node)
        # слово есть и у второго сервера: взгляд его голосующего приходит по каналу пары
        said = self._gw.get(node, "h")
        age = int(ages[node]) if node in ages else None
        view: View
        if node in ages and node in views:
            view = views[node]               # пробы на ответчике — то, по чему считает правило лидера
        elif said is not None:
            view = said.w
        else:
            view = "new"
        return Voter(node=node, slot=SlotId(parse_node(node)[1]) if gateway else None, view=view,
                     since=moment_of(self._clock, said.since) if said is not None else None, age=age,
                     silent=age is None or age > window)

    # ── общие сети ───────────────────────────────────────────────────────────
    def _shared_nets(self, st: StQuo) -> tuple[SharedNet, ...]:
        now = self._mono()
        with self._lock:
            had = self._shared
        if had is not None and now - had[0] < SHARED_EVERY_S:
            return had[1]
        failed: BaseException | None = None
        try:
            value = self._count(st)
        except Exception as e:
            failed, value = e, ()
        with self._lock:
            self._shared = (now, value)
            tell = failed is not None and not self._shared_bad
            self._shared_bad = failed is not None
        if tell and failed is not None:
            log.warning("%s err=%s", "shared_failed", err(failed))
        return value

    def _count(self, st: StQuo) -> tuple[SharedNet, ...]:
        seen: list[tuple[Node, Addr4]] = []
        peer_ip = self._addrs.peer_ip()
        if peer_ip is not None:
            seen.append((other_side(st.l), peer_ip))
        for node in st.members:
            if is_server(node):
                continue
            ext = self._slots.link(SlotId(parse_node(node)[1])).ext_ip
            if ext is not None:
                seen.append((node, ext))
        nets: dict[str, list[Node]] = {}
        for node, ip in seen:
            net = str(ipaddress.ip_network(f"{ip}/{SHARED_PREFIX}", strict=False))
            nets.setdefault(net, []).append(node)
        return tuple(SharedNet(nodes=tuple(nodes), net=Net4(net)) for net, nodes in nets.items() if len(nodes) >= 2)


__all__ = ["Card", "moment_of"]
