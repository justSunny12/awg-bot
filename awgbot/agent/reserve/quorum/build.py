"""build.py — сборка стороны лидера кворума у сервера: стороны (ключи, лидер, сокеты, зонды), тела общей части
(взгляды шлюзов, раздел, пауза, карточка), таблица слов и объект `LeadQuorum` над ними.

Зовётся до `engine.start()`: шаг старта движка шлёт стартовое событие уже названному автомату `quorum_lead`, а
действия очереди ищут исполнителя. Автомат называет сборка стороны лидера, исполнителя действий над ключом — сборка
стороны ключей; вторая сборка на тот же движок — ошибка движка. Потоков и тактов сборка не открывает: входы `tick`,
`probe_tick`, `run` объявляет ядру общая сборка резерва.

Порядок без круга: ключи → лидер (ключ кворума читает у стороны ключей) → сокеты (пробы — лидеру) → зонды (взгляд
своего голосующего — у сокетов) → тела общей части → таблица слов. Сторона кандидата регистрирует свои обработчики
в той же таблице (`ServerLead.routes`) и берёт стороны из ответа сборки.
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
from awgbot.agent.reserve.fsm.views import JrnView, LeadView
from awgbot.agent.reserve.pair.keys.api import Keys
from awgbot.agent.reserve.pair.store.api import PairStore
from awgbot.agent.reserve.quorum import dgram
from awgbot.agent.reserve.quorum.api import Dgram, QuorumHost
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
from awgbot.agent.reserve.quorum.qk_build import build_qk
from awgbot.agent.reserve.quorum.qk_side import QkSide
from awgbot.agent.reserve.quorum.quorum import LeadQuorum
from awgbot.agent.reserve.quorum.routes import Routes
from awgbot.agent.reserve.quorum.section import QuoSections
from awgbot.agent.reserve.quorum.sock_build import Socks, build_socks
from awgbot.agent.reserve.quorum.sock_model import IfIndex
from awgbot.agent.reserve.session.api import Session
from awgbot.agent.slots import api as slots_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.updates import api as updates_api
from awgbot.agent.wire.quorum.words import QKeysOk, QMemOk, QProbe, QState, QView


@dataclass(frozen=True)
class ServerLead:
    """Сторона лидера сервера: объект протокола, таблица слов и стороны — стороне кандидата и общей сборке резерва."""
    quorum: LeadQuorum
    routes: Routes
    lead: LeadSide
    qk: QkSide
    probes: ProbeSide
    socks: Socks
    gw: GwViews


def lead_routes(routes: Routes, *, lead: LeadSide, qk: QkSide, probes: ProbeSide, gw: GwViews) -> None:
    """Обработчики стороны лидера в таблице слов. Слова второй стороны о её линии (`qmem`, `qkeys`, `qview`,
    `qpause`, `qstate`) обработчиков здесь не получают: их называет сторона кандидата."""
    routes.on(QMemOk, lead.word_in)
    routes.on(QState, lead.word_in)
    routes.on(QKeysOk, qk.ok_in)
    routes.on(QProbe, probes.qprobe_in)

    def view_in(slot: int, v: QView) -> bool:
        stored = gw.word(slot, v)
        # взгляд о клоне запомнен, но счёт по нему ведёт сторона кандидата: слово идёт дальше
        return stored and v.t == "h"

    routes.on_gw(QView, view_in)


def build_server(engine: Engine, kernel: Kernel, state: State, keys: Keys, session: Session, store: PairStore,
                 host: QuorumHost, slots: slots_api.Api, peers: peers_api.Api, traffic: traffic_api.Api,
                 updates: updates_api.Api, settings: Conf, net: Callable[[], Dgram], clock: Clock,
                 mono: Callable[[], float], spread: Spread, *, record: Addrs, name: ServerName,
                 routes: Routes | None = None, ifindex: IfIndex = dgram.ifindex) -> ServerLead:
    qk = build_qk(engine, kernel, state, keys, session, store, slots, clock, mono)
    lead = build_lead(engine, kernel, keys, session, store, slots, traffic, updates, settings, clock, mono,
                      qkeys=qk.info, overlaps=Plan(peers, slots, settings), name=name)
    socks = build_socks(host, peers, session, clock, mono, spread, net, lead=lead, ifindex=ifindex)
    probes = build_probes(kernel, state, session, store, host, peers, clock, mono, lead=lead, addrs=record,
                          view=socks.voters.view)
    gw = GwViews(store, clock)
    sections = QuoSections(lead, probes, qk.point, slots, epoch=lambda: engine.view(JrnView).epoch)
    pause = Pause(lead, session, slots, clock, mono)
    card = Card(lead, gw, record, slots, clock, mono, lead_view=lambda: engine.view(LeadView))
    table = routes if routes is not None else Routes()
    lead_routes(table, lead=lead, qk=qk, probes=probes, gw=gw)
    quorum = LeadQuorum(engine, lead, qk, probes, socks, gw, sections, pause, card, table)
    return ServerLead(quorum=quorum, routes=table, lead=lead, qk=qk, probes=probes, socks=socks, gw=gw)


__all__ = ["ServerLead", "build_server", "lead_routes"]
