"""build.py — сборка РФ-доступа через второй сервер (`rfpeer`).

    rfpeer = reserve.rfpeer.build.build(state, settings, events, session, pair, routing, peers, slots, transit, idle,
                                        clock=…, monotonic=…, firewall=…)

Аргументы и чем они привязываются — договор (`rfpeer/api.py`, раздел «Сборка»). Ответ исполняет `rfpeer.api.RfPeer`.
Шов для тестов: `rnd() -> [0, 1)` (по умолчанию `random.random`) — сдвиг срока замера ± `STANDBY_JITTER`.

Что нужно знать сверх договора:
- активный «доступен» — его строка `routing.slots()` не `unavailable`/`dead`; активный запасной (`active.spare`) —
  причина `peer`; отказ любого чтения `routing` — `down`;
- отметка согласия (`offer.since`) пишется только при смене `on`/`why`; `offer()` отдаёт `since` отметки, если
  посчитанное с ней совпадает, иначе `None`; `spare().pair()` и `fw_section().offer4` — по отметке, не по пересчёту
  (без такта после смены согласия правило линка пары не меняется);
- такт: номер такта с нуля, страховка (`REASSERT_TICKS`) — на тактах 0, 10, 20…; порядок — согласие, эпизод второй
  стороны, слот; пары нет — только отложенные события удаления пары (и ничего больше); разделы сменились —
  `firewall.sync()` после такта;
- разрешённые адреса: широкие `[peer4/32, 0.0.0.0/0]`, узкие `[peer4/32]` (`peers.link_allowed_put(link, …)`);
  `peer4` пары нет — не зовётся;
- пропажа слота при несущем трафик: шлюз в событии `rf_transit_back{peer, gateway{id, name}, label?}` — тот, что
  несёт трафик после `routing.release`, иначе предпочтительный из живых, иначе первый живой;
- отметка не по форме: `fw_section` — `FactsUnknown`, `st_part`/`view` — как пустая (строка журнала), такт — строка
  журнала по шагу.
"""
from __future__ import annotations

import random
from typing import Callable

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.state import State
from awgbot.agent.reserve._verdict import IdleProbe
from awgbot.agent.reserve.rfpeer import api
from awgbot.agent.reserve.rfpeer.giver import Giver
from awgbot.agent.reserve.rfpeer.needs import Firewall, Peers, Routing, Slots
from awgbot.agent.reserve.rfpeer.record import Store
from awgbot.agent.reserve.rfpeer.rfpeer import RfPeerBody
from awgbot.agent.reserve.rfpeer.taker import Taker


def build(state: State, settings: Conf, events: Emitter, session: api.Session, pair: api.Pair, routing: Routing,
          peers: Peers, slots: Slots, transit: api.Transit, idle: IdleProbe, *, clock: Clock,
          monotonic: Callable[[], float], firewall: Firewall,
          rnd: Callable[[], float] = random.random) -> api.RfPeer:
    store = Store(state)

    def emit(kind: str, fields: dict[str, object]) -> None:
        events.emit(kind, "", fields)

    taker = Taker(store, session, pair, routing, peers, slots, idle, emit=emit, clock=clock, monotonic=monotonic,
                  rnd=rnd)
    giver = Giver(store, settings, session, pair, routing, slots, transit, emit=emit, clock=clock)
    return RfPeerBody(store, settings, events, pair, routing, slots, giver, taker, clock=clock, firewall=firewall)


__all__ = ["build"]
