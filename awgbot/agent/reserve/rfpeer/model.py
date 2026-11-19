"""model.py — типы запасного пути условной маршрутизации через второй сервер (`rfpeer`): согласие давать свои
шлюзы, причины, слот «шлюзы второго сервера», разрешение гостевому экземпляру, сроки.

Две стороны одного подпакета: даю (мои шлюзы — трафику пользователей второго сервера по линку пары) и беру (слот
`RF_PEER_ID` с линком пары — запасной в выборе активного у `routing`). Правило линка пары на хосте ведёт только
`routing` (по `routing.Spare.pair()`), подпакет правил маршрутизации не ставит и не снимает.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.proto.types import Max, Moment

RF_PEER_ID: Final = 29                   # слот «шлюзы второго сервера»: метка зонда 1 << 29, таблица РФ-доступа + 29
                                         # (у гостевого экземпляра запасной — 30, `zone.model.RF_SPARE_ID`)
TICK_S: Final = 60                       # такт `reserve.rfpeer` (не сетевой: зондов наружу в нём нет)
ALIVE_CACHE_S: Final = 10                # живость линка пары (`peers.link_live`) — не чаще, между — последняя
HANDSHAKE_MAX_S: Final = 180             # линк пары жив, пока его последнее рукопожатие не старше
REASSERT_TICKS: Final = 10               # страховка раз в столько тактов: широкие разрешённые адреса линка пары,
                                         # накопление объёма эпизода второй стороны
STANDBY_JITTER: Final = 0.4              # замер слота вне несущего трафик — по редкому сроку со сдвигом ± 40 %

# почему не даю шлюзы второй стороне: off — «Шлюзы для резерва» выключено; no_gw — своих шлюзов нет; rt_off —
# РФ-доступ не задействован; down — активный слот недоступен или согласие не посчиталось; peer — сам хожу через
# шлюзы второго сервера (петли нет)
OfferWhy = Literal["off", "no_gw", "rt_off", "down", "peer"]
# почему слот «шлюзы второго сервера» пропал при несущем трафик (вид события `rf_transit_lost`): её причина отказа,
# обрыв линка пары, удаление пары
LostWhy = Literal["off", "no_gw", "rt_off", "down", "peer", "link", "unpaired"]


@dataclass(frozen=True)
class Offer:
    """Согласие давать шлюзы: даю ли, почему нет, с какого момента так."""
    on: bool
    why: OfferWhy | None
    since: Moment | None


@dataclass(frozen=True)
class RfVia:
    """Гостевому экземпляру на этом сервере — РФ-доступ через мои шлюзы (`HostedState.rf_via`, `rf_cidr`): то же
    правило согласия, что у второй стороны, и /30 veth РФ-трафика зоны."""
    on: bool
    cidr: Annotated[str, Max(18)]


__all__ = ["ALIVE_CACHE_S", "HANDSHAKE_MAX_S", "LostWhy", "Offer", "OfferWhy", "REASSERT_TICKS", "RF_PEER_ID", "RfVia",
           "STANDBY_JITTER", "TICK_S"]
