"""model.py — типы договора модуля routing: доступ через шлюзы на сервере (VPN-транзит российского трафика).

В выбор слота, несущего трафик, входят только пригодные слоты — шлюз своей линии выпуска (признак слота у `slots`);
слот чужой линии («голая карточка») не мерится, трафик не несёт и в живости не числится, а его линк и выход наружу
держат `slots`, `peers` и `firewall` как у любого слота. Слоты как линки и канал — у `slots`; адреса локальных сетей в туннеле — у `slots`; учёт
РФ-трафика — у `traffic` (порт `traffic.Links` исполняет этот модуль); имена слотов и профилей для человека — у бота.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.settings.model import Limits, Setting
from awgbot.agent.slots.model import SlotId
from awgbot.proto.types import Max, Min, Moment, Net4, Seconds, SysText
from awgbot.proto.types import Count

Domain = Annotated[str, Min(1), Max(253)]
# запись личного списка, как ввёл человек (до разбора): ссылка магазина длиннее самого имени в разы, а цельный кусок
# ввода не длиннее сообщения
Entry = Annotated[str, Min(1), Max(4096)]
SourceUrl = Annotated[str, Min(1), Max(2048)]

Verdict = Literal["ok", "path", "down"]                  # замер слота: проходит / шлюз отвечает, наружу нет / молчит
Standing = Literal["alive", "unavailable", "dead", "unknown"]
# почему доступ не работает: обвязка не развёрнута / выключен администратором / слотов нет / самопроверка обвязки
# не прошла (`Engine.layer`) / обвязка разворачивается — кем бы ни начато: идёт принятое развёртывание
# (`Engine.deploy`) либо итог восстановления из копии просил её развернуть, а развёртывание после старта агента ещё
# не принято (не развёрнутое и отказ самопроверки до тех пор — не поломка; кончилось отказом — снова прежняя причина)
WhyOff = Literal["not_provisioned", "disabled", "no_slots", "selfcheck", "provisioning"]
# слой самопроверки обвязки, на котором она встала:
# no_ip — нет `ip`; no_table — таблица транзита nftables недоступна (виртуализация уровня ОС); no_dnsmasq — резолвер
# не установлен; no_nftset — резолвер без наборов nftables; no_link — интерфейса линка нет; subnets — служба хоста
# ответила не о тех подсетях; no_route — нет маршрута до подсети пользователей (`Engine.net`); route_astray —
# маршрут подсети ведёт мимо её интерфейса (`Engine.net`); no_nat — нет маскарада подсети (`Engine.net`);
# no_resolver_unit — нет юнита резолвера; unknown — проверка не удалась (не узнать — не «сломано»)
SelfcheckCode = Literal["no_ip", "no_table", "no_dnsmasq", "no_nftset", "no_link", "subnets", "no_route",
                        "route_astray", "no_nat", "no_resolver_unit", "unknown"]
# почему автомат переложил трафик: слот молчит / шлюз отвечает, а наружу нет / шлюз слота перешёл на другую линию
# выпуска («требует обновления»); рука, уход слота, холодный старт и первый выбор такта перекладывают молча
SwitchWhy = Literal["down", "path", "line"]
# доступ глазами субъекта: off — доступа нет (не разрешено, выключено администратором, обвязка не развёрнута,
# ещё разворачивается или самопроверку не узнать — не узнать не «сломано»); broken — разрешено и включено, а самопроверка развёрнутой обвязки не прошла
# (`WhyOff.selfcheck`): само не пройдёт, чинит администратор; down — разрешено и обвязка цела, а трафик через шлюз
# по последнему замеру не проходит (в том числе замера ещё не было и слотов нет); up — разрешено и трафик проходит
SubjectState = Literal["off", "broken", "down", "up"]
SourceBad = Literal["down", "gone", "empty"]
DomainWhy = Literal["format", "ip", "duplicate", "reserved", "too_long", "empty", "idna", "chars", "zone"]
# отказ развёртывания: script — шаг отказал; base_link — шаги прошли, линк обвязки не записан; interrupted — задание
# оборвано, итог не узнан, а обвязка по факту не стоит
DeployWhy = Literal["script", "base_link", "interrupted"]
# шаг развёртывания — те же слова, что у службы хоста (`core.route.model.ProvStep`; договор агента её типов не
# берёт — сверка тестом); исход шага, если не прошёл
DeployStep = Literal["unit", "apt", "host", "pin", "link"]
DeployEnd = Literal["refused", "timeout"]
StepWhy = Annotated[str, Min(1), Max(64)]               # причина отказа шага — код службы хоста (`core.model.Why`)
# записи личного списка пачкой — с запасом над потолком `app.routing.user_domains_max`
Entries = Annotated[list[Entry], Max(1000)]


@dataclass(frozen=True)
class Deploy:
    """Развёртывание обвязки. `running` — принято в момент `since` и идёт. `failed` — последнее кончилось отказом в
    момент `at`; запись стоит до следующего принятого развёртывания. Отказ: `script` — шаг `step` отказал (`end`,
    `ran_why` — исход и причина шага, `detail` — хвост вывода); `base_link` — шаги прошли, линк обвязки не записан
    (`detail` — слово системы); `interrupted` — задание оборвано, итог не узнан, а обвязка по факту не стоит
    (`layer` — слой самопроверки)."""
    state: Literal["running", "failed"]
    since: Moment
    at: Moment | None
    why: DeployWhy | None
    step: DeployStep | None
    end: DeployEnd | None
    ran_why: StepWhy | None
    layer: SelfcheckCode | None
    detail: SysText


@dataclass(frozen=True)
class Engine:
    """Доступ целиком. `provisioned` — обвязка развёрнута; `awake` — линк обвязки записан (запись слотов действует
    сразу: развёрнутая обвязка без линка — развёртывание не дошло до записи); `enabled` — включён администратором; `working` —
    работает (`why` — код, когда нет; `layer`, `net` — слой самопроверки и подсеть, когда `why = selfcheck`; при
    `why = provisioning` их нет: слой ещё разворачивается);
    `passing` — трафик проходит по последнему замеру такта; `deploy` — идущее развёртывание либо последний отказ
    (`None` — ни того, ни другого)."""
    provisioned: bool
    awake: bool
    enabled: bool
    working: bool
    why: WhyOff | None
    layer: SelfcheckCode | None
    net: Net4 | None
    passing: bool
    deploy: Deploy | None = None


@dataclass(frozen=True)
class Active:
    """Слот, несущий трафик (`None` — никто); `switched_at` — когда переложен в последний раз; `hold` — слот, на
    который переключили рукой при отказе (автомат его не трогает)."""
    slot: SlotId | None
    switched_at: Moment | None
    hold: SlotId | None


@dataclass(frozen=True)
class SlotHealth:
    """Живость слота выбора по замерам такта: `bad_for` — сколько длится недоступность (0 — доступен) и с какого
    момента (`down_since`); `up_streak` — хороших замеров подряд; `stable` — набрал серию «стабильно жив»."""
    slot: SlotId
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


# переключатели пачкой — два интерфейса по /24 в окне переезда
DeviceSwitches = Annotated[list[DeviceSwitch], Max(512)]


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
    """Доступ глазами профиля: `state` — доступ глазами субъекта (`SubjectState`); переключатели субъекта (свои
    непереданные, затем удерживаемые); `lent` — свои устройства, переданные другим (ими управляет держатель);
    `on`/`total` — по видимым записям."""
    profile: ProfileId
    state: SubjectState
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
    автопереключение и его наименьший интервал, период замера запасного (0 — не мерить); `idle_probe` — период
    замера слота, несущего трафик, когда через него никто не ходит (`probe` × `app.routing.probe_idle_multiplier`;
    0 — мерить каждый такт)."""
    probe: Seconds
    window: Count
    need: Count
    auto: bool
    min_interval: Seconds
    standby_probe: Seconds
    idle_probe: Seconds


# ── диагностика тракта (`doctor`) ────────────────────────────────────────────
# Проверки снизу вверх — первая упавшая и есть место ремонта; ничего не чинит и не меняет, только читает. Поля
# данных: числа — `Check.nums`, имена и коды — `Check.names`.
# link — линк обвязки известен процессу (`names.link`); нет — `warn` `asleep` (штатно, если доступ не нужен), и
#   список на этом кончается;
# selfcheck — обвязка хоста; не прошла — `fail` `selfcheck` (`names.layer` — `SelfcheckCode`, `names.net`), и
#   список на этом кончается;
# handshake — линк до шлюза: возраст рукопожатия (`nums.age`, с), адрес шлюза в линке (`names.peer`, не определён
#   — ключа нет); пира или рукопожатия нет — `fail` `no_peer`; старше `DOCTOR_STALE_S` — `fail` `stale`;
# table_route — маршрут таблицы доступа (`nums.table`, `names.link` — куда ведёт); нет — `fail` `missing`;
# rule — правило «метка → таблица» (`nums.table`, `nums.mark`); нет — `fail` `missing`;
# clamp — подрезка MSS на линке обвязки (`names.link`); нет — `fail` `missing`;
# probe — проходимость наружу путём пользователей (`names.target`, `nums.ms` — задержка, если соединение было):
#   медленнее `DOCTOR_SLOW_MS` — `warn` `slow`; маршрута или правила нет — `warn` `no_policy` (зонд шёл не тем
#   путём, вердикт не про шлюз); шлюз отвечает, а наружу нет — `fail` `path` (`names.source` — адрес, с которого
#   уходит зонд); шлюз молчит — `fail` `down`;
# hook — рубильник маркировки; снят — `warn` `off` (так и выглядит деградация);
# base_set — набор общего списка (`names.set`); нет — `warn` `missing`;
# set — набор назначений, общий и личные (`names.set`, `nums.count`); пуст — `warn` `empty`;
# acct — учёт трафика через шлюзы, два чтения с паузой `DOCTOR_PAUSE_S`: устройств (`nums.devices`), итог ↑ и ↓
#   (`nums.up`, `nums.down`, байты), рост итога за паузу (`nums.grown`, байты; второе чтение не удалось — ключа
#   нет), правил в цепочке (`nums.rules`) против ожидаемых (`nums.want`);
#   таблицы нет — `warn` `no_table`; правил не столько — `warn` `rules`.
# Служба хоста не ответила — проверка `unknown` `core` (`names.op`, `names.code` — операция и код отказа), и
# список на этом кончается: «не узнать» — не «сломано».
CheckCode = Literal["link", "selfcheck", "handshake", "table_route", "rule", "clamp", "probe", "hook", "base_set",
                    "set", "acct"]
CheckOutcome = Literal["ok", "warn", "fail", "unknown"]
CheckWhy = Literal["asleep", "selfcheck", "no_peer", "stale", "missing", "slow", "no_policy", "path", "down", "off",
                   "empty", "no_table", "rules", "core"]
CheckName = Annotated[str, Max(253)]
DOCTOR_STALE_S: Final = 300              # рукопожатие старше — та сторона не отвечает (пересогласование — ~2 мин)
DOCTOR_SLOW_MS: Final = 800              # задержка зонда больше — «медленно» (туннель шлюза в userspace?)
DOCTOR_TARGET: Final = "77.88.8.8"       # цель зонда наружу
DOCTOR_PORT: Final = 53
BASE_SET: Final = "vpn_base"              # набор назначений общего списка; прочие наборы проверки `set` — личные
DOCTOR_PAUSE_S: Final = 3                # пауза между чтениями учёта: растёт ли итог прямо сейчас


@dataclass(frozen=True)
class CheckNums:
    """Числа проверки — поля по коду (см. выше); у проверки нет такого значения — `None`."""
    age: Count | None = None
    count: Count | None = None
    devices: Count | None = None
    down: Count | None = None
    grown: Count | None = None
    mark: Count | None = None
    ms: Count | None = None
    rules: Count | None = None
    table: Count | None = None
    up: Count | None = None
    want: Count | None = None


@dataclass(frozen=True)
class CheckNames:
    """Имена и коды проверки — поля по коду (см. выше); у проверки нет такого значения — `None`."""
    code: CheckName | None = None
    layer: CheckName | None = None
    link: CheckName | None = None
    net: CheckName | None = None
    op: CheckName | None = None
    peer: CheckName | None = None
    set: CheckName | None = None
    source: CheckName | None = None
    target: CheckName | None = None


@dataclass(frozen=True)
class Check:
    """Одна проверка тракта: код, исход, причина (`None` — `ok`), данные — поля по коду (см. выше)."""
    code: CheckCode
    outcome: CheckOutcome
    why: CheckWhy | None
    nums: CheckNums
    names: CheckNames


@dataclass(frozen=True)
class Doctor:
    """Диагностика тракта: проверки снизу вверх, в порядке выполнения."""
    checks: Annotated[list[Check], Max(64)]


# ── замечания при запуске (`Built.remarks`, форма — `kernel.wiring.Remark`) ──
# routing_down: обвязка не работает (данные: `layer`, `net`); active_down: слот, несущий трафик, не проходит
# (`slot`, `name`, `verdict` — `Verdict` без `ok`) — замером, не памятью прошлого процесса; standby_down: запасной не
# отвечает (`slot`, `name`, `active` — имя несущего, пусто — нет); all_down: не проходит ни один из двух и более
# слотов (`names` — имена через перевод строки)
RemarkCode = Literal["routing_down", "all_down", "active_down", "standby_down"]

# ── причины отказов `failed{why}` ───────────────────────────────────────────
NO_SLOT: Final = "no_slot"
NO_SLOTS: Final = "no_slots"                             # слотов нет ни одного — включать доступ не на чём
NO_DEVICE: Final = "no_device"
SWITCHING: Final = "switching"                           # `busy{why}`: идёт автоматическое переключение — повторить
NOT_ALLOWED: Final = "not_allowed"                       # владельцу устройства (профилю списка) доступ не разрешён
GATEWAY: Final = "gateway"                               # устройству в слоте шлюза доступ не включается
LINE: Final = "line"                                     # шлюз слота другой линии выпуска — в выбор не входит (`data.slot`)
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
ENABLED: Final = Setting("app.routing.enabled", False, Limits("bool"), _RT, settable=True)
TABLE: Final = Setting("app.routing.table", 100, Limits("int", 1, 0xFFFF - 30), _RT, hot=False)
FWMARK: Final = Setting("app.routing.fwmark", 1, Limits("int", 1, 0x7FFFFFFF), _RT, hot=False)
LISTS_URLS: Final = Setting("app.routing.lists_home_urls", _HOME_LISTS, Limits("list"), _RT, hot=False)
LISTS_HOURS: Final = Setting("app.routing.lists_refresh_hours", 6, Limits("int", choices=(3, 6, 12, 24), unit="h"), _RT,
                             settable=True)
DOMAINS_MAX: Final = Setting("app.routing.user_domains_max", 100, Limits("int", 0, 10_000), _RT)
DENYLIST: Final = Setting("app.routing.denylist", (), Limits("list"), _RT)
PROBE_TARGETS: Final = Setting("app.routing.probe_targets", ("77.88.8.8", "8.8.8.8"), Limits("list"), _GW)
PROBE_PORT: Final = Setting("app.routing.probe_port", 53, Limits("int", 1, 65535), _GW)
PROBE_SECONDS: Final = Setting("app.routing.probe_seconds", 30, Limits("int", choices=(30, 45, 60), unit="s"), _GW,
                               settable=True)
PROBE_IDLE: Final = Setting("app.routing.probe_idle_multiplier", 10, Limits("int", 0, 100), _GW)
FAILOVER: Final = Setting("app.routing.failover.enabled", True, Limits("bool"), _GW, settable=True)
WINDOW: Final = Setting("app.routing.failover.window_samples", 10, Limits("int", choices=(5, 10, 20)), _GW, settable=True)
MIN_AVAIL: Final = Setting("app.routing.failover.min_availability", 50, Limits("int", choices=(25, 50, 75), unit="pct"),
                           _GW, settable=True)
MIN_INTERVAL: Final = Setting("app.routing.failover.min_interval_minutes", 10, Limits("int", 1, 1440, unit="min"), _GW)
STANDBY_PROBE: Final = Setting("app.routing.failover.standby_probe_minutes", 5, Limits("int", 0, 1440, unit="min"),
                               _GW)
SETTINGS: Final = (ENABLED, TABLE, FWMARK, LISTS_URLS, LISTS_HOURS, DOMAINS_MAX, DENYLIST, PROBE_TARGETS,
                   PROBE_PORT, PROBE_SECONDS, PROBE_IDLE, FAILOVER, WINDOW, MIN_AVAIL, MIN_INTERVAL, STANDBY_PROBE)
