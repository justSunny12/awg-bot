"""build.py — сборка РФ-доступа через второй сервер (`rfpeer`).

    rfpeer = reserve.rfpeer.build.build(state, settings, events, session, pair, routing, peers, slots, transit)

Аргументы — по договору: `state` — `kernel.state.State` таблицы `st_reserve` (ключ `rsv_rfpeer`); `settings` —
`kernel.conf.Conf` (читаются `reserve.model.RF_VIA_MINE` — пишется `put`, `ZONE_RF_CIDR`, `routing.model.MIN_INTERVAL`
— срок `until` события `rf_transit_on`, и сроки замера запасного `routing.model.PROBE_SECONDS` × `PROBE_IDLE` — несущий
трафик, `STANDBY_PROBE` минут — вне его; 0 — замер каждый вызов); `events` — выпуск событий ядра; `session` —
`rfpeer.api.Session` (`peer_st`, `st_changed`); `pair` — `rfpeer.api.Pair` (`peer_name`, `link`, `peer4`, `self4`;
пары нет — `link() is None`); `routing` — `active`, `slots`, `engine`, `release`, `probe_via`; `peers` — `link_live`,
`link_allowed_put`; `slots` — `list`; `transit` — `rfpeer.api.Transit`. Ответ исполняет `rfpeer.api.RfPeer`.

Сверх договора (ключевые, необязательные):
- `clock` — `kernel.clock.Clock` (по умолчанию настоящие): моменты согласия, эпизодов, пропажи, `until`, возраст
  рукопожатия линка пары;
- `monotonic` (по умолчанию `time.monotonic`) — кэш живости линка пары (`ALIVE_CACHE_S`) и сроки замера запасного;
- `rnd() -> [0, 1)` (по умолчанию `random.random`) — сдвиг срока замера ± `STANDBY_JITTER`;
- `fw_sync()` — пересобрать таблицу файервола: такт зовёт его после себя, если раздел `fw_section()` сменился; не
  задан — не зовётся. `put(now=True)` его не зовёт (договор: вызывающий после коммита).

Что нужно знать сверх договора:
- «РФ-доступ задействован» — `engine.enabled` и (`engine.working` либо `why = no_slots`); «проходит» —
  `engine.passing`; активный «доступен» — его строка `routing.slots()` не `unavailable`/`dead`; активный запасной
  (`active.spare`) — причина `peer`; отказ любого чтения `routing` — `down`;
- отметка согласия (`offer.since`) пишется только при смене `on`/`why`; `offer()` отдаёт `since` отметки, если
  посчитанное с ней совпадает, иначе `None`; `pair()` и `fw_section().offer4` — по отметке, не по пересчёту;
- линк пары жив — рукопожатие `peers.link_live(link).handshake` не старше `taker.HANDSHAKE_MAX_S` (180 с) по `clock`;
  линк пересоздан — счётчик `rx` `link_live` упал против прошлого такта;
- такт: номер такта с нуля, страховка (`REASSERT_TICKS`) — на тактах 0, 10, 20…; порядок — согласие, эпизод второй
  стороны, слот; пары нет — только отложенные события удаления пары (и ничего больше);
- разрешённые адреса: широкие `[peer4/32, 0.0.0.0/0]`, узкие `[peer4/32]` (`peers.link_allowed_put(link, …)`);
  `peer4` пары нет — не зовётся;
- пропажа слота при несущем трафик: живые свои до перевода — `rf_transit_back{peer, gateway{id, name}, label?}`
  (шлюз — тот, что несёт трафик после `routing.release`, иначе предпочтительный из живых, иначе первый живой), мертвы
  — `rf_transit_lost{peer, reason}` один раз на причину (новый эпизод пользования причину сбрасывает); `drop()`
  делает то же с причиной `unpaired`, а события выпускает ближайший такт без пары;
- объём эпизода второй стороны — `traffic.model.delta` по поколению `Transit.read()`; таблицы нет — нули без поколения;
- отметка не по форме: `fw_section` — `FactsUnknown`, `st_part`/`view` — как пустая (строка журнала), такт — строка
  журнала по шагу.
"""
from __future__ import annotations

import random
import time
from typing import Callable

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.conf import Conf
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.kernel.state import State
from awgbot.agent.reserve.rfpeer import api
from awgbot.agent.reserve.rfpeer.giver import Giver
from awgbot.agent.reserve.rfpeer.needs import FwSync, Peers, Routing, Slots
from awgbot.agent.reserve.rfpeer.record import Store
from awgbot.agent.reserve.rfpeer.rfpeer import RfPeerBody
from awgbot.agent.reserve.rfpeer.taker import Taker


def build(state: State, settings: Conf, events: Emitter, session: api.Session, pair: api.Pair, routing: Routing,
          peers: Peers, slots: Slots, transit: api.Transit, *, clock: Clock | None = None,
          monotonic: Callable[[], float] = time.monotonic, rnd: Callable[[], float] = random.random,
          fw_sync: FwSync | None = None) -> api.RfPeer:
    clk = clock if clock is not None else Clock()
    store = Store(state)

    def emit(kind: str, fields: dict[str, object]) -> None:
        events.emit(kind, "", fields)

    taker = Taker(store, settings, session, pair, routing, peers, slots, emit=emit, clock=clk, monotonic=monotonic,
                  rnd=rnd)
    giver = Giver(store, settings, session, pair, routing, slots, transit, emit=emit, clock=clk)
    return RfPeerBody(store, settings, events, pair, routing, slots, giver, taker, clock=clk, fw_sync=fw_sync)


__all__ = ["build"]
