"""build.py — сборка кворума стороны сервера: стороны лидера (ключи, лидер, сокеты, зонды), тела общей части
(взгляды шлюзов, раздел, пауза), стороны кандидата (линии второй стороны и своей линии в отъезде), карточки, таблица
слов и объект протокола `ServerQuorum` над ними.

Зовётся до `engine.start()` и один раз: шаг старта движка шлёт стартовое событие уже названному автомату, а действия
очереди ищут исполнителя. Автомат `quorum_lead` называет сборка стороны лидера, `quorum_cand` и `quorum_back` — сборка
сторон кандидата, исполнителя действий над ключом — сборка стороны ключей; вторая сборка на тот же движок — ошибка
движка. Потоков и тактов сборка не открывает: входы `tick`, `probe_tick`, `run` объявляет ядру общая сборка резерва.

Порядок без круга: ключи → лидер (ключ кворума читает у стороны ключей) → сокеты (пробы — лидеру) → зонды (взгляд
своего голосующего — у сокетов) → тела общей части → стороны кандидата (свои голосующие — у сокетов, своё слово о
линии — у лидера) → карточки (счёт отъезда — у стороны `quorum_back`) → таблица слов → объект.

Таблица слов — в порядке «лидер, кандидат её линии, кандидат своей линии»: лидер о слове не своей линии отвечает «не
взял», и слово идёт дальше.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.state import State
from awgbot.agent.peers import api as peers_api
from awgbot.agent.quorum.api import Spread
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.fsm.views import CandView, JrnView, LeadView
from awgbot.agent.reserve.pair.keys.api import Keys
from awgbot.agent.reserve.pair.store.api import PairStore
from awgbot.agent.reserve.quorum import dgram
from awgbot.agent.reserve.quorum.api import Dgram, QuorumHost
from awgbot.agent.reserve.quorum.cand_build import build_cand
from awgbot.agent.reserve.quorum.cand_card import PeerCard
from awgbot.agent.reserve.quorum.cand_host import CandHost
from awgbot.agent.reserve.quorum.cand_keys import PeerKeysSide
from awgbot.agent.reserve.quorum.cand_needs import AdminOpened, GuestWord, PkgRead
from awgbot.agent.reserve.quorum.cand_side import CandSide
from awgbot.agent.reserve.quorum.card import Card
from awgbot.agent.reserve.quorum.gw_views import GwViews
from awgbot.agent.reserve.quorum.lead_build import build_lead
from awgbot.agent.reserve.quorum.lead_needs import ServerName
from awgbot.agent.reserve.quorum.lead_side import LeadSide
from awgbot.agent.reserve.quorum.pause import Pause
from awgbot.agent.reserve.quorum.probe_build import build_probes
from awgbot.agent.reserve.quorum.probe_model import Addrs
from awgbot.agent.reserve.quorum.probe_plan import Plan
from awgbot.agent.reserve.quorum.probe_side import ProbeSide
from awgbot.agent.reserve.quorum.qback_side import QBackSide, qback_routes
from awgbot.agent.reserve.quorum.qk_build import build_qk
from awgbot.agent.reserve.quorum.qk_side import QkSide
from awgbot.agent.reserve.quorum.quorum import ServerQuorum
from awgbot.agent.reserve.quorum.routes import Routes
from awgbot.agent.reserve.quorum.section import QuoSections
from awgbot.agent.reserve.quorum.sock_build import Socks, build_socks
from awgbot.agent.reserve.quorum.sock_model import IfIndex
from awgbot.agent.reserve.session.api import GuestLink, Session
from awgbot.agent.reserve.take.api import Take
from awgbot.agent.slots import api as slots_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.updates import api as updates_api
from awgbot.agent.wire.quorum.words import QKeys, QKeysOk, QMem, QMemOk, QPause, QProbe, QState, QView


@dataclass(frozen=True)
class Server:
    """Кворум сервера: объект протокола, таблица слов и стороны — общей сборке резерва."""
    quorum: ServerQuorum
    routes: Routes
    lead: LeadSide
    qk: QkSide
    probes: ProbeSide
    socks: Socks
    gw: GwViews
    cand: CandSide
    pkeys: PeerKeysSide
    host: CandHost
    qback: QBackSide


def lead_routes(routes: Routes, *, lead: LeadSide, qk: QkSide, probes: ProbeSide, gw: GwViews) -> None:
    """Обработчики стороны лидера в таблице слов. Слова второй стороны о её линии (`qmem`, `qkeys`, `qpause`,
    `qstate`) обработчиков здесь не получают: их называет сторона кандидата."""
    routes.on(QMemOk, lead.word_in)
    routes.on(QState, lead.word_in)
    routes.on(QKeysOk, qk.ok_in)
    routes.on(QProbe, probes.qprobe_in)
    # взгляд её голосующего о моём боте — карточке: счёт лидера идёт по пробам, не по слову
    routes.on(QView, gw.pair_word)

    def view_in(slot: int, v: QView) -> bool:
        stored = gw.word(slot, v)
        # взгляд о клоне запомнен, но счёт по нему ведёт сторона кандидата: слово идёт дальше
        return stored and v.t == "h"

    routes.on_gw(QView, view_in)


def cand_routes(routes: Routes, *, side: CandSide, pkeys: PeerKeysSide) -> None:
    """Обработчики кандидата линии второй стороны в таблице слов канала пары: её ключи, её состав, слово её лидера
    о её линии и её пауза. Встают за обработчиками лидера: `qstate` о своей линии берёт он."""
    routes.on(QKeys, pkeys.qkeys_in)
    routes.on(QMem, side.pair_word)
    routes.on(QState, side.pair_word)
    routes.on(QPause, side.pause_word)


def build(engine: Engine, kernel: Kernel, state: State, keys: Keys, take: Take, session: Session,
          guestlink: GuestLink, guest: GuestWord, store: PairStore, host: QuorumHost, slots: slots_api.Api,
          peers: peers_api.Api, traffic: traffic_api.Api, updates: updates_api.Api, settings: Conf,
          net: Callable[[], Dgram], clock: Clock, mono: Callable[[], float], spread: Spread, *, record: Addrs,
          name: ServerName, pkg: PkgRead, admin_open: AdminOpened, routes: Routes | None = None,
          ifindex: IfIndex = dgram.ifindex) -> Server:
    qk = build_qk(engine, kernel, state, keys, session, store, slots, clock, mono)
    lead = build_lead(engine, kernel, keys, session, store, slots, traffic, updates, settings, clock, mono,
                      qkeys=qk.info, overlaps=Plan(peers, slots, settings), name=name)
    socks = build_socks(host, peers, session, clock, mono, spread, net, lead=lead, ifindex=ifindex)
    probes = build_probes(kernel, state, session, store, host, peers, clock, mono, lead=lead, addrs=record,
                          view=socks.voters.view)
    gw = GwViews(store, clock)
    sections = QuoSections(lead, probes, qk.point, slots, epoch=lambda: engine.view(JrnView).epoch)
    pause = Pause(lead, session, slots, clock, mono)
    sides = build_cand(engine, kernel, state, take, session, guestlink, guest, store, slots, settings, clock, mono,
                       spread, lead=lead, socks=socks, name=name, pkg=pkg, admin_open=admin_open)
    card = Card(lead, gw, record, slots, clock, mono, lead_view=lambda: engine.view(LeadView),
                back=sides.qback.seen)
    peer_card = PeerCard(kernel, sides.reader, sides.hold, socks.voters.seen, guestlink, clock, mono,
                         view=lambda: engine.view(CandView), blind=sides.eye.blind_since)
    table = routes if routes is not None else Routes()
    lead_routes(table, lead=lead, qk=qk, probes=probes, gw=gw)
    cand_routes(table, side=sides.cand, pkeys=sides.pkeys)
    qback_routes(table, sides.qback)
    quorum = ServerQuorum(engine, lead, qk, probes, socks, gw, sections, pause, card, table, cand=sides.cand,
                          pkeys=sides.pkeys, host=sides.host, qback=sides.qback, peer_card=peer_card)
    return Server(quorum=quorum, routes=table, lead=lead, qk=qk, probes=probes, socks=socks, gw=gw, cand=sides.cand,
                  pkeys=sides.pkeys, host=sides.host, qback=sides.qback)


__all__ = ["Server", "build", "cand_routes", "lead_routes"]
