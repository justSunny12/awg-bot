"""model.py — типы договора модуля routing: доступ через шлюзы на сервере (VPN-транзит российского трафика).

В выбор слота, несущего трафик, входят только пригодные слоты — шлюз своей линии выпуска (признак слота у `slots`);
слот чужой линии («голая карточка») не мерится, трафик не несёт и в живости не числится, а его линк и выход наружу
держат `slots`, `peers` и `firewall` как у любого слота. Слоты как линки, канал и «предпочтительный» — у `slots`; адреса локальных сетей в туннеле — у `slots`; РФ-доступ
через второй сервер и запасной слот зоны — у `reserve` (порт `Spare`); учёт РФ-трафика — у `traffic` (порт
`traffic.Links` исполняет этот модуль); имена слотов и профилей для человека — у бота.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.settings.model import Limits, Setting
from awgbot.agent.slots.model import SlotId
from awgbot.proto.types import Addr4, IfName, Max, Min, Moment, Net4, Seconds

Domain = Annotated[str, Min(1), Max(253)]
Entry = Annotated[str, Min(1), Max(253)]                 # запись личного списка, как ввёл человек (до разбора)
SourceUrl = Annotated[str, Min(1), Max(2048)]
Count = Annotated[int, Min(0)]
Mark = Annotated[int, Min(1), Max(0x7FFFFFFF)]           # метка пакетов (таблица запасного слота)
PeerName = Annotated[str, Max(64)]                       # имя второго сервера пары; пусто — пары нет

Verdict = Literal["ok", "path", "down"]                  # замер слота: проходит / шлюз отвечает, наружу нет / молчит
Standing = Literal["alive", "unavailable", "dead", "unknown"]
# почему доступ не работает: обвязка не развёрнута / выключен администратором / слотов нет / самопроверка обвязки
# не прошла (`Engine.layer`) / гостевой экземпляр (обвязкой хоста не управляет)
WhyOff = Literal["not_provisioned", "disabled", "no_slots", "selfcheck", "guest"]
# слой самопроверки обвязки, на котором она встала:
# no_ip — нет `ip`; no_table — таблица транзита nftables недоступна (виртуализация уровня ОС); no_dnsmasq — резолвер
# не установлен; no_nftset — резолвер без наборов nftables; no_link — интерфейса линка нет; subnets — служба хоста
# ответила не о тех подсетях; no_route — нет маршрута до подсети пользователей (`Engine.net`); route_astray —
# маршрут подсети ведёт мимо её интерфейса (`Engine.net`); no_nat — нет маскарада подсети (`Engine.net`);
# no_resolver_unit — нет юнита резолвера; unknown — проверка не удалась (не узнать — не «сломано»)
SelfcheckCode = Literal["no_ip", "no_table", "no_dnsmasq", "no_nftset", "no_link", "subnets", "no_route",
                        "route_astray", "no_nat", "no_resolver_unit", "unknown"]
# почему трафик переложен: рукой / слот молчит / шлюз отвечает, а наружу нет / вернулся предпочтительный / выбор
# после перезагрузки / слот снят / шлюз слота перешёл на другую линию выпуска («требует обновления»)
SwitchWhy = Literal["manual", "down", "path", "preferred", "cold_start", "released", "line"]
SourceBad = Literal["down", "gone", "empty"]
DomainWhy = Literal["format", "ip", "duplicate", "reserved", "too_long", "empty", "idna", "chars", "zone"]
# почему запасного доступа через второй сервер нет (порт `Spare.absent`, исполняет резерв)
NoBackupCode = Literal["off", "no_gw", "rt_off", "down", "peer", "wait"]


@dataclass(frozen=True)
class Engine:
    """Доступ целиком. `provisioned` — обвязка развёрнута; `awake` — линк обвязки известен процессу (читается на
    старте: после развёртывания функция спит до перезапуска); `enabled` — включён администратором; `working` —
    работает (`why` — код, когда нет; `layer`, `net` — слой самопроверки и подсеть, когда `why = selfcheck`);
    `passing` — трафик проходит по последнему замеру такта."""
    provisioned: bool
    awake: bool
    enabled: bool
    working: bool
    why: WhyOff | None
    layer: SelfcheckCode | None
    net: Net4 | None
    passing: bool


@dataclass(frozen=True)
class Active:
    """Слот, несущий трафик (`None` — никто); `spare` — трафик несёт запасной слот (у такого слота строки в
    `slots` нет); `switched_at` — когда переложен в последний раз; `hold` — слот, на который переключили рукой при
    отказе (автомат его не трогает)."""
    slot: SlotId | None
    spare: bool
    switched_at: Moment | None
    hold: SlotId | None


@dataclass(frozen=True)
class SlotHealth:
    """Живость слота выбора по замерам такта: `bad_for` — сколько длится недоступность (0 — доступен) и с какого
    момента (`down_since`); `up_streak` — хороших замеров подряд; `stable` — набрал серию «стабильно жив»."""
    slot: SlotId
    spare: bool
    standing: Standing
    verdict: Verdict | None
    bad_for: Seconds
    down_since: Moment | None
    up_streak: Count
    stable: bool


@dataclass(frozen=True)
class Probe:
    """Замер слота, несущего трафик, сейчас: вердикт и задержка (`None` — соединения не было)."""
    verdict: Verdict
    slot: SlotId | None
    spare: bool
    ms: Count | None


@dataclass(frozen=True)
class Grant:
    """Разрешение профилю: `allowed` — выдано администратором; `implied` — разрешено без выдачи (профиль
    администратора)."""
    profile: ProfileId
    allowed: bool
    implied: bool


@dataclass(frozen=True)
class DeviceSwitch:
    device: DeviceId
    on: bool


@dataclass(frozen=True)
class Switch:
    """Переключатель устройства: `owner` — владелец (его разрешение решает), `held` — устройство передано
    держателю; `allowed` — владельцу разрешено сейчас; `gateway` — устройство в слоте шлюза (в доступе не
    участвует)."""
    device: DeviceId
    on: bool
    owner: ProfileId
    held: bool
    allowed: bool
    gateway: bool


@dataclass(frozen=True)
class Subject:
    """Доступ глазами профиля: `visible` — разрешён и доступ работает; переключатели субъекта (свои
    непереданные, затем удерживаемые); `lent` — свои устройства, переданные другим (ими управляет держатель);
    `on`/`total` — по видимым записям."""
    profile: ProfileId
    visible: bool
    devices: list[Switch]
    lent: list[DeviceId]
    on: Count
    total: Count


@dataclass(frozen=True)
class Changed:
    """Итог выдачи или отзыва: профили, у которых разрешение сменилось."""
    profiles: list[ProfileId]


@dataclass(frozen=True)
class DomainRefused:
    entry: Entry
    why: DomainWhy


@dataclass(frozen=True)
class DomainsAdded:
    """Итог добавления: добавлено, отказано (с кодом), сверх потолка; `routed_now` — уже направлено досевом,
    `routed_later` — направится при первом запросе."""
    added: list[Domain]
    refused: list[DomainRefused]
    over_limit: Count
    limit: Count
    routed_now: Count
    routed_later: Count


@dataclass(frozen=True)
class Source:
    """Источник общих списков: сколько записей дал в последний раз; `bad` — подтверждённая беда (`None` — в
    порядке)."""
    url: SourceUrl
    count: Count
    bad: SourceBad | None


@dataclass(frozen=True)
class Lists:
    count: Count
    updated_at: Moment | None
    sources: list[Source]


@dataclass(frozen=True)
class Monitor:
    """Числа автомата для экрана: период замера, окно замеров и сколько неудач в нём делают слот недоступным,
    автопереключение и его наименьший интервал, период замера запасного (0 — не мерить)."""
    probe: Seconds
    window: Count
    need: Count
    auto: bool
    min_interval: Seconds
    standby_probe: Seconds


@dataclass(frozen=True)
class SpareRoute:
    """Запасной слот выбора (порт `Spare`): номер (вне номеров слотов шлюзов), линк и шлюз маршрута его таблицы
    (`via` — у линка не «точка-точка»: veth гостевой зоны; `None` — линк «точка-точка»)."""
    slot: SlotId
    link: IfName
    via: Addr4 | None


@dataclass(frozen=True)
class PairHop:
    """Линк пары серверов и адрес второй стороны в нём — учёту РФ-трафика через второй сервер."""
    link: IfName
    peer4: Addr4


# ── замечания при запуске (`Built.remarks`, форма — `kernel.wiring.Remark`) ──
# routing_down: обвязка не работает (данные: `layer`, `net`); active_down: слот, несущий трафик, не отвечает
# (`slot`) — замером, не памятью прошлого процесса; standby_down: запасной не отвечает (`slot`); no_backup:
# запасного РФ-доступа нет (`code` — NoBackupCode)
RemarkCode = Literal["routing_down", "active_down", "standby_down", "no_backup"]

# ── причины отказов `failed{why}` ───────────────────────────────────────────
NO_SLOT: Final = "no_slot"
NO_DEVICE: Final = "no_device"
BUSY: Final = "busy"                                     # идёт автоматическое переключение — повторить через секунды
NOT_ALLOWED: Final = "not_allowed"                       # владельцу устройства (профилю списка) доступ не разрешён
GATEWAY: Final = "gateway"                               # устройству в слоте шлюза доступ не включается
LINE: Final = "line"                                     # шлюз слота другой линии выпуска — в выбор не входит (`data.slot`)
SCRIPT: Final = "script"                                 # развёртывание отказало: `data.step` — `core.route.model.ProvStep`,
                                                         # `data.end`, `data.ran_why`, `data.detail` (SysText)
GUEST: Final = "guest"                                   # гостевой экземпляр обвязкой и списками хоста не управляет
# отказ службы хоста — общей формы `unavailable{via: core, op, code, why, detail}`

UP_STREAK: Final = 3                                     # хороших замеров подряд: «стабильно жив»
PROBE_TRY_S: Final = 4                                   # с на попытку замера (две попытки укладываются в 10 с)
LISTS_FETCH_S: Final = 10                                # с на запрос к источнику; соединение — 5 с

# ── настройки ────────────────────────────────────────────────────────────────
# Линк обвязки (`app.routing.gw_interface`) объявляет `slots`. Реакция на `enabled` — `Built.setting_reacts`
_RT: Final = "agent/routing.yaml"
_GW: Final = "agent/gateways.yaml"
_HOME_LISTS: Final = ("https://raw.githubusercontent.com/itdoginfo/allow-domains/main/Russia/outside-dnsmasq-ipset.lst",
                      "https://raw.githubusercontent.com/UnRKN/ru-blocklist/main/ru-blocklist.txt")
ENABLED: Final = Setting("app.routing.enabled", False, Limits("bool"), _RT, screen=True)
CLIENT_SUBNET: Final = Setting("app.routing.client_subnet", "", Limits("str", form="net4"), _RT, hot=False)
TABLE: Final = Setting("app.routing.table", 100, Limits("int", 1, 0xFFFF - 30), _RT, hot=False)
FWMARK: Final = Setting("app.routing.fwmark", 1, Limits("int", 1, 0x7FFFFFFF), _RT, hot=False)
LISTS_URLS: Final = Setting("app.routing.lists_home_urls", _HOME_LISTS, Limits("list"), _RT, hot=False)
LISTS_HOURS: Final = Setting("app.routing.lists_refresh_hours", 6, Limits("int", choices=(3, 6, 12, 24), unit="h"), _RT,
                             screen=True)
DOMAINS_MAX: Final = Setting("app.routing.user_domains_max", 100, Limits("int", 0, 10_000), _RT)
DENYLIST: Final = Setting("app.routing.denylist", (), Limits("list"), _RT)
PROBE_TARGETS: Final = Setting("app.routing.probe_targets", ("77.88.8.8", "8.8.8.8"), Limits("list"), _GW)
PROBE_PORT: Final = Setting("app.routing.probe_port", 53, Limits("int", 1, 65535), _GW)
PROBE_SECONDS: Final = Setting("app.routing.probe_seconds", 30, Limits("int", choices=(30, 45, 60), unit="s"), _GW,
                               screen=True)
PROBE_IDLE: Final = Setting("app.routing.probe_idle_multiplier", 10, Limits("int", 0, 100), _GW)
FAILOVER: Final = Setting("app.routing.failover.enabled", True, Limits("bool"), _GW, screen=True)
WINDOW: Final = Setting("app.routing.failover.window_samples", 10, Limits("int", choices=(5, 10, 20)), _GW, screen=True)
MIN_AVAIL: Final = Setting("app.routing.failover.min_availability", 50, Limits("int", choices=(25, 50, 75), unit="pct"),
                           _GW, screen=True)
MIN_INTERVAL: Final = Setting("app.routing.failover.min_interval_minutes", 10, Limits("int", 1, 1440, unit="min"), _GW)
STANDBY_PROBE: Final = Setting("app.routing.failover.standby_probe_minutes", 5, Limits("int", 0, 1440, unit="min"),
                               _GW)
SETTINGS: Final = (ENABLED, CLIENT_SUBNET, TABLE, FWMARK, LISTS_URLS, LISTS_HOURS, DOMAINS_MAX, DENYLIST, PROBE_TARGETS,
                   PROBE_PORT, PROBE_SECONDS, PROBE_IDLE, FAILOVER, WINDOW, MIN_AVAIL, MIN_INTERVAL, STANDBY_PROBE)
