"""build.py — сборка подпакета пары (`pair`): автоматы `pair` и `peer_admin`, исполнение `Pairing` и `PeerAdmin`.

    pairing, peer_admin = reserve.pair.build.build(engine, kernel, store, compat, keys, host, identity, telegram,
                                                   settings, configs, slots, zone, rfpeer, clock,
                                                   firewall=firewall, say=say, base_line=None, leftovers=(),
                                                   link_live=None)

Позиционные аргументы — по договору (`pair/api.py`, раздел «Сборка»): `host` — сторона хоста `PairHost` (у продукта —
`pair/_host/core.Core(клиент службы хоста)`). Ответ — `(api.Pairing, api.PeerAdmin)`. Сборка:
- заводит память сопряжения (одна на процесс: секреты не переживают перезапуск) и сборщик фактов `facts.Reader`;
- регистрирует в движке автомат `pair` (`table.spec`, проекция `PairView`) и автомат `peer_admin` (`admin_table.spec`,
  проекция `PeerAdminView`), хранилище — по умолчанию; исполнителя действий `Host(op=LinkAct)` — на каждый вид
  `LinkAct` (`Pairing.execute`); второй сборки на тот же движок нет (движок отказывает);
- сетевых соединений, потоков и тактов не открывает; шаг старта (`engine.start()`) делает модуль после сборки всех
  автоматов. Порядок: нижние `pair/store`, `pair/compat`, `pair/keys` собраны раньше; сеанс (`session`) собирается
  после и получает `pairing`.

Сверх договора (именованные; раздел «Сборка» договора их не называет):
- `firewall` — `firewall.sync()` (`needs.Firewall`): карантин линка пары после приглашения и подключения (строго:
  отказ — откат приглашения), после пары и снятия линка (не строго);
- `say` — слово второй стороне мимо очереди действий автомата (`needs.Say`): тело `pair_ok` в сессию сопряжения отдаёт
  исполнитель выпуска ключей (в конверте ключи линка — итог перехода их не несёт); `False` — сессии нет. Сеанс
  собирается позже и берёт `pairing`: место под его слово связывает модуль;
- `base_line` — линия своей базы (`needs.BaseLine`); `None` — не узнать: сверки «одна база» нет;
- `leftovers` — подпакеты, чьё состояние о паре не снимает событие движка `unpair` (`needs.Unpaired`): их уборка — в
  транзакции удаления пары;
- `link_live` — линк приглашения со слов ядра (`needs.LinkLive`; у продукта — `peers.link_live`): адрес, с которого
  подключился принявший, — в `Invitation.endpoints` и запасным собственным адресом второго сервера; `None` — чтения
  нет: адреса остаются пустыми, сопряжение идёт.
"""
from __future__ import annotations

from typing import Callable, Final, Sequence

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.fsm.table import Event
from awgbot.agent.reserve.pair import admin_table, table
from awgbot.agent.reserve.pair._ctx import Ctx
from awgbot.agent.reserve.pair.accept_acts import AcceptActs
from awgbot.agent.reserve.pair.admin import PeerAdminImpl
from awgbot.agent.reserve.pair.api import PairHost, Pairing, PeerAdmin
from awgbot.agent.reserve.pair.compat.api import Compat
from awgbot.agent.reserve.pair.drop import Drop
from awgbot.agent.reserve.pair.facts import Reader
from awgbot.agent.reserve.pair.impl import PairingImpl
from awgbot.agent.reserve.pair.inbound import Inbound
from awgbot.agent.reserve.pair.invite_acts import InviteActs
from awgbot.agent.reserve.pair.keys.api import Keys
from awgbot.agent.reserve.pair.linkacts import LinkActs
from awgbot.agent.reserve.pair.memory import Memory
from awgbot.agent.reserve.pair.model import LinkPeerPut, LinkRekey, LinkRekeyStage, LinkRollback
from awgbot.agent.reserve.pair.needs import (BaseLine, Configs, Firewall, Identity, LinkLive, Say, Slots, Telegram,
                                             Unpaired)
from awgbot.agent.reserve.pair.store.api import PairStore
from awgbot.agent.reserve.pair.view import View
from awgbot.agent.reserve.rfpeer.api import RfPeer
from awgbot.agent.reserve.zone.api import Zone

LINK_ACTS: Final = (LinkRollback, LinkRekeyStage, LinkRekey, LinkPeerPut)


def _runner(pairing: PairingImpl) -> Callable[[object, str], Event | None]:
    def run(effect: object, key: str) -> Event | None:
        op = getattr(effect, "op", effect)                # движок отдаёт действие `Host` целиком
        if not isinstance(op, LINK_ACTS):
            raise TypeError(type(op).__name__)
        return pairing.execute(op, key)
    return run


def build(engine: Engine, kernel: Kernel, store: PairStore, compat: Compat, keys: Keys, host: PairHost,
          identity: Identity, telegram: Telegram, settings: Conf, configs: Configs, slots: Slots, zone: Zone,
          rfpeer: RfPeer, clock: Clock, *, firewall: Firewall, say: Say, base_line: BaseLine | None = None,
          leftovers: Sequence[Unpaired] = (), link_live: LinkLive | None = None) -> tuple[Pairing, PeerAdmin]:
    memory = Memory()
    reader = Reader(engine, store, compat, settings, configs, telegram, identity, slots, base_line, memory, clock)
    c = Ctx(engine=engine, kernel=kernel, store=store, compat=compat, keys=keys, host=host, identity=identity,
            telegram=telegram, settings=settings, configs=configs, slots=slots, zone=zone, rfpeer=rfpeer, clock=clock,
            firewall=firewall, say=say, leftovers=tuple(leftovers), memory=memory, reader=reader, link_live=link_live)
    admin = PeerAdminImpl(c)
    view = View(c)
    drop = Drop(c)
    pairing = PairingImpl(view, InviteActs(c, view), AcceptActs(c, view, reader), Inbound(c, admin, drop.peer_gone),
                          drop, LinkActs(c))
    engine.register(table.spec(reader, clock), view=table.view)
    engine.register(admin_table.spec(engine, store, clock), view=admin_table.view)
    run = _runner(pairing)
    for kind in LINK_ACTS:
        engine.executor(kind, run)
    return pairing, admin


__all__ = ["LINK_ACTS", "build"]
