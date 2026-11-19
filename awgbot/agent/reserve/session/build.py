"""build.py — сборка сеанса канала пары и гостевого канала шлюзов основы (`session`): одна на оба, общий контекст.

    session, guestlink = reserve.session.build.build(engine, kernel, store, compat, keys, pairing, pair_host, host,
                                                     parts, own, routes, peers, slots, zone, quorum, settings, events,
                                                     net, clock, mono, rnd)

Аргументы — по договору (`session/api.py`, раздел «Сборка»); ответ — `(api.Session, api.GuestLink)`. Сборка:
- регистрирует автомат `session` в движке (`engine.register(spec, view=table.view)`: проекция `SessionView`, хранилище
  по умолчанию) и исполнителей действий `PairSay` и `GwSay` (`engine.executor`); второй сборки на тот же движок нет;
  шаг старта (`engine.start()`, событие `start:session_reset`) делает модуль после сборки всех автоматов;
- сверяет маршруты: у каждого вида `words.KINDS`, кроме `hello`, `need_release`, `ack`, `ping`, `pong`, — приёмник
  в `routes`; нет — `kernel.wiring.AssemblyError` (сборка не проходит);
- сетевых соединений и потоков не открывает: их ведут долгие задачи `Session.run` (`reserve.pair_link`) и
  `GuestLink.run` (`reserve.guest_link`), такты — `Session.liveness` (`reserve.liveness`, `LIVENESS_TICK_S`; в нём же
  такт гостевого канала и раз в минуту — `tick:gw_links`) и `Session.endpoint_tick` (`reserve.endpoint`,
  `ENDPOINT_TICK_S`; в нём же подсказка `addr`).

Что нужно знать сверх договора:
- `rnd() -> float` — источник [0, 1) сдвига сроков (переподключение клиента ± 40 %, повтор подсказки адреса);
  `mono() -> float` — монотонные часы: сроки ожидания, живости и повторов — только по ним и по `stop.wait(…)`;
- `net` — шов сети по протоколам `Net`, `Conn`, `Listener`: `connect` и `listen` — канал пары (адрес /30 линка пары,
  порт `reserve.pair_channel_port`; в сопряжении — адрес и порт из `pairing.pairing_link()`), `adopt` — гостевой канал
  (дескриптор `host.guest_socket(первый адрес /30 стороны зоны, ZoneSide.chan)`); `Listener.accept` и `Conn.recv`
  долгие задачи зовут шагом в 1 с (`TimeoutError` или `None` у `accept` — «ничего»), остановка закрывает соединения;
  `Conn.peer_addr()` слушатель канала пары спрашивает до первого слова обычной сессии;
- ключ канала пары — `keys.channel_key()` (линка нет — `None`: задача ждёт); адреса — `store.addrs()` (пригласивший
  слушает на своём адресе, принявший подключается к адресу пригласившего); роль — `pairing.role()`; строки пары нет
  (`store.peer()` — `None`) — сессия сопряжения по `pairing.pairing_link()` (`None` — ждать);
- ключ подписи гостевого канала — `wire.keys.guest_key(zone.side_psk(slot))`;
- переходы автомата `session` шлют события соседям только зарегистрированным в движке автоматам (`pair`, `out`,
  `back`, `in`): стенду без них регистрировать заглушки не нужно; так же — `session:unreachable` автомату `pair`; имя
  второго сервера в событиях — `store.peer()`; проекции соседей, которые читает сеанс: `PairView` (подтверждение
  пары, идёт ли приглашение; нет автомата `pair` — пара подтверждена) и `InView` (слово `state` шлюзам основы; не
  прочиталась — `state` в этот такт не говорится);
- событие `evt_reservePair_peer_address_changed`, `evt_reservePair_own_address_differs` — `events.emit` в транзакции
  сеанса вместе с переходом `tick:marks` (отметки адреса — в строке автомата); прочие события сеанса — `Emit`
  переходов.
"""
from __future__ import annotations

from typing import Callable, Mapping

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.wiring import AssemblyError
from awgbot.agent.peers.api import Api as PeersApi
from awgbot.agent.reserve.fsm.engine import Engine
from awgbot.agent.reserve.fsm.table import GwSay, PairSay
from awgbot.agent.reserve.pair.api import PairHost, Pairing
from awgbot.agent.reserve.pair.compat.api import Compat
from awgbot.agent.reserve.pair.keys.api import Keys
from awgbot.agent.reserve.pair.store.api import PairStore
from awgbot.agent.reserve.quorum.api import Quorum
from awgbot.agent.reserve.session import table
from awgbot.agent.reserve.session._ctx import Ctx
from awgbot.agent.reserve.session.api import GuestLink, Net, OwnAddr, Route, Session, SessionHost, StParts
from awgbot.agent.reserve.session.guestlink import Guest
from awgbot.agent.reserve.session.inbound import SELF_KINDS
from awgbot.agent.reserve.session.session import GuestLinkImpl, PairSession
from awgbot.agent.reserve.zone.api import Zone
from awgbot.agent.slots.api import Api as SlotsApi
from awgbot.agent.wire.pair import words


def build(engine: Engine, kernel: Kernel, store: PairStore, compat: Compat, keys: Keys, pairing: Pairing,
          pair_host: PairHost, host: SessionHost, parts: StParts, own: OwnAddr, routes: Mapping[str, Route],
          peers: PeersApi, slots: SlotsApi, zone: Zone, quorum: Quorum, settings: Conf, events: Emitter, net: Net,
          clock: Clock, mono: Callable[[], float], rnd: Callable[[], float]) -> tuple[Session, GuestLink]:
    missing = sorted(set(words.KINDS) - SELF_KINDS - set(routes))
    if missing:
        raise AssemblyError(f"канал пары: у слов {', '.join(missing)} нет приёмника")
    c = Ctx(engine=engine, kernel=kernel, store=store, compat=compat, keys=keys, pairing=pairing, pair_host=pair_host,
            host=host, parts=parts, own=own, routes=dict(routes), peers=peers, slots=slots, zone=zone, quorum=quorum,
            settings=settings, events=events, net=net, clock=clock, mono=mono, rnd=rnd)
    guest = Guest(c)
    sess = PairSession(c, guest)
    engine.register(table.spec(engine, store, pairing, own, slots, clock), view=table.view)
    engine.executor(PairSay, sess.pair_say)
    engine.executor(GwSay, sess.gw_say)
    return sess, GuestLinkImpl(guest)


__all__ = ["build"]
