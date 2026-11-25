"""model.py — типы договора gw.reserve: сторона шлюза в паре серверов.

Что делает шлюз в паре: постоянный линк к резерву `awgrsv` и пересылка с него; наблюдение за резервом; гостевой
канал к стороне зоны резерва (`wire/pair/guest.py`, клиент — этот модуль); голосующий кворума (правило —
`agent/quorum`, слова и проба — `wire/quorum`); живость резерва (`wire/live`); обход прямого канала к Telegram
через резерв; подсказка адреса своего сервера (слово гостевого канала `addr{ip}`, правила — `common/srvaddr.py`).
Исполнитель — один объект из закрытых частей (`link`, `watch`, `guest`, `voter`, `tgvia`, `srvaddr`, `record`):
у них общая запись состояния (слово `state` резерва меняет и пересылку, и эпоху голосующего).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.settings.model import Limits, Setting
from awgbot.agent.wire.quorum.probe import View
from awgbot.proto.types import Addr4, Bytes, Max, Min, Moment, SysText

ServerName = Annotated[str, Max(64)]
Seen = Literal["ok", "suspect", "down", "absent"]        # связь с резервом по линку; absent — линка нет


@dataclass(frozen=True)
class RsvLink:
    """Линк к резерву: имена своего сервера и резерва, связь и с какого момента, открыта ли пересылка
    (пользователи на резерве) и с какого момента, счётчики линка, ждёт ли подъём линка повтора."""
    name: ServerName
    peer_name: ServerName
    seen: Seen
    since: Moment | None
    open: bool
    open_since: Moment | None
    rx: Bytes
    tx: Bytes
    pending: bool


@dataclass(frozen=True)
class Vote:
    """Голос шлюза о своём сервере: голосует ли (`voting`: нет — раздел `quorum` без годных цифр лидера; взгляд тогда
    `new`, момента нет), взгляд зонда и с какого момента, на связи ли резерв, эпоха линии, отдана ли точка ключа
    кворума."""
    name: ServerName
    voting: bool
    view: View
    since: Moment | None
    reserve_online: bool
    epoch: Annotated[int, Min(0)]
    share: bool


@dataclass(frozen=True)
class TgVia:
    """Обход прямого канала к Telegram через резерв: включён ли и с какого момента; `uplink_ip` — Endpoint аплинка
    записан адресом, а не именем (за переездом не пойдёт)."""
    on: bool
    since: Moment | None
    uplink_ip: Addr4 | None


# что случилось при приёме раздела документа — строкой итога документа (`gw.cfg`, `DocNote`):
# поднят / переподнят / снят / линк не поднялся (повтор тактом) / зонды не поднялись
PutNote = Literal["", "up", "reup", "removed", "link_failed", "probes_failed"]


@dataclass(frozen=True)
class Put:
    """Итог приёма раздела: сменилось ли стоящее и что при этом случилось (`detail` — текст системы). Отказ подъёма
    линка раздел не отвергает: повтор тактом."""
    changed: bool
    note: PutNote = ""
    detail: SysText = ""


# ── сроки ────────────────────────────────────────────────────────────────────
TICK_S: Final = 5                                # такт резерва и такт голосующего
LINK_RETRY_S: Final = 60                         # повтор подъёма линка к резерву
TG_CHECK_S: Final = 15                           # проверка обхода Telegram
TG_PROBE_S: Final = 60                           # проба аплинка во время обхода (сдвиг 40 %)
TG_STALE_S: Final = 180                          # аплинк молчит дольше, а линк к резерву свежий — обход включается
RECORD_CACHE_S: Final = 60                       # факт записи DNS у авторитетного сервера (сдвиг 40 %)

# ── настройки ────────────────────────────────────────────────────────────────
# с экрана не пишутся. Цифры голосующего приходят разделом `quorum` документа; в разделе их нет — шлюз не голосует
# (`Vote.voting`): своих ключей цифр кворума и умолчаний вместо цифр лидера у шлюза нет
_GW: Final = "agent/gateways.yaml"
SUSPECT_S: Final = Setting("app.gateway.reserve_suspect_seconds", 40, Limits("int", 1), _GW)
PROBE_S: Final = Setting("app.gateway.reserve_probe_seconds", 15, Limits("int", 1), _GW)
GUEST_PORT: Final = Setting("app.gateway.guest_channel_port", 8787, Limits("int", 1, 65535), _GW)
SETTINGS: Final = (SUSPECT_S, PROBE_S, GUEST_PORT)

__all__ = ["GUEST_PORT", "LINK_RETRY_S", "PROBE_S", "Put", "PutNote", "RECORD_CACHE_S", "RsvLink", "SETTINGS",
           "SUSPECT_S", "Seen", "ServerName", "TG_CHECK_S", "TG_PROBE_S", "TG_STALE_S", "TICK_S", "TgVia", "Vote"]
