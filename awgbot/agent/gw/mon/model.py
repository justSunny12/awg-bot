"""model.py — типы договора gw.mon: монитор шлюза; здесь же — листовые типы проверок шлюза.

Листовая часть (`CheckCode`, `NoteCode`, `Note`, `Check`, `Group`) не импортирует ни одного модуля `gw.*`: её
берут модули шлюза ниже монитора (`gw.host`, `gw.sshaccess`, `gw.lan`, `gw.own`, `gw.svc`) — они
отдают проверки своих групп шагом такта монитора. Импортировать отсюда модулям ниже можно только эти типы, не `Api`.
Проверки по каналу серверу не едут: слова по кодам — `render/gateway/checks.py`.

Ресурсы хоста (процессор, память, диск), их серии и тревоги на шлюзе ведёт `health` в сборке шлюза
монитор ведёт серии линка, выхода наружу, обвязки, VPN-транзита, ядер, питания и
температуры платы. Факты железа — `health.hardware()`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.settings.model import Limits, Setting
from awgbot.proto.types import Max, Min, Moment

PUSH_JOB: Final = "gw.mon.push"                  # такт снимка: его будит и сам замер, в конце

# ── листовые типы проверок ───────────────────────────────────────────────────
Token = Annotated[str, Max(64)]                  # имя цепочки, набора, интерфейса, адрес, ядро — как пришло с хоста
Group = Literal["", "lan", "svc", "own", "ssh"]       # группа проверки; пусто — обвязка
SOFT_GROUPS: Final[tuple[Group, ...]] = ("lan", "svc", "own")     # не авария обвязки: своя серия либо без серии
QUIET_UNKNOWN: Final[tuple[Group, ...]] = ("svc", "own", "ssh")          # «не проверено» этих групп — не проблема

CheckCode = Literal[
    # обвязка
    "guard", "ip_forward", "masq_isolation", "chains", "forward_policy", "unit", "uplink_policy", "uplink_masq",
    "client_masq", "router_masq",
    # маршруты и подсети
    "tg_route", "gh_route", "peer_nets",
    # линк, ядро, выход наружу
    "link", "module", "egress",
    # VPN-транзит
    "lists_script", "transit", "resolver", "upstream", "lan_table", "lists", "lan_traffic", "lan_dns", "own_lists",
    # SMB
    "smb_own", "smb_peers",
    # SSH
    "ssh_port", "ssh_filter",
]

# Код пояснения проверки. Данные — полями `Note`: `names` (что названо: цепочки, интерфейсы, подсети, ядра,
# домены, адреса), `number` (сколько, мс, с, из скольких), `since` (с какого момента).
NoteCode = Literal[
    "unread",            # хост не ответил на чтение (проверка `ok=None` либо `False` по правилу проверки)
    "off",               # функция выключена в обвязке (пересылка ядра выключена)
    "absent",            # таблицы, интерфейса, юнита или файла итога обвязки нет
    "subnet_missing", "subnet_unknown",          # маскарад и изоляция: подсеть пользователей (names) / не узнать
    "missing",           # чего-то нет: цепочек, правил, наборов, маршрутов, ядер (names / number)
    "foreign_drop",      # чужая политика пересылки DROP (names — политика)
    "disabled",          # автозапуск юнита выключен (names — юнит)
    "no_uplink",         # аплинка нет
    "other_iface",       # маскарад пользователей не на интерфейсе маршрута по умолчанию (names — интерфейс)
    "unconfirmed", "no_default_route", "no_gateway", "rule_extra", "outside_lan", "moved", "no_rule",
                         # маскарад к роутеру (names — адрес; moved — было, стало)
    "down", "never",     # линк опущен / рукопожатия не было
    "silent",            # молчит (names — кто, since — с какого момента)
    "all",               # модуль есть во всех ядрах (number — сколько)
    "by_traffic", "by_probe",                    # выход наружу доказан трафиком / пробой (number — мс)
    "first_tick",        # ждёт первого такта (счётчики локальной сети): не проверено ещё
    "old_script", "failed", "no_link", "stale_server", "pending", "rejected", "synced", "first",
                         # свои списки (number, names — домен; failed — код поломки в names; stale_server —
                         # since: когда правки ушли серверу)
    "count",             # SMB: сколько серверов (number)
    "sshd_down",         # sshd не запущен (порт sshd узнан: слушателей нет)
    "not_on_port",       # таблица обвязки не на порту sshd (number — порт sshd)
    "no_filter_chain",   # фильтр включён, а цепочки `ssh_in` нет
    "unknown",           # пояснение, которого этот выпуск не знает (страховка показа)
]


@dataclass(frozen=True)
class Note:
    """Пояснение проверки: код и его данные."""
    code: NoteCode
    names: tuple[Token, ...] = ()
    number: int | None = None
    since: Moment | None = None


@dataclass(frozen=True)
class Check:
    """Проверка шлюза. `ok=None` — проверить нечем (не успех и не отказ); `off` — функция выключена (строка на
    экран не идёт); `heal` — обвязка перевыставится сама в ближайшие минуты (жёлтая, в счёт проблем не идёт)."""
    code: CheckCode
    ok: bool | None
    group: Group = ""
    off: bool = False
    heal: bool = False
    note: Note | None = None


# ── монитор ──────────────────────────────────────────────────────────────────
EgressBy = Literal["traffic", "probe", "cache"]          # чем доказан выход наружу
ThrottleCode = Literal["under_voltage", "freq_capped", "throttled", "soft_temp_limit"]   # биты слова питания платы
Series = Literal["link", "egress", "plumbing", "lan", "kernels", "power", "temp"]


@dataclass(frozen=True)
class Health:
    """Проверки шлюза: все строки монитора, выход наружу, сколько проблем (правило «что считается проблемой» —
    здесь, не у бота: проверка с `off` или `heal` не считается вовсе; из прочих — `ok is False`, либо `ok is None`
    вне `QUIET_UNKNOWN` и без `first_tick`), когда снято и свежо ли (`fresh` — не старше двух тактов). Чем доказан
    выход наружу и мс пробы — пояснением проверки `egress`: оно есть только у замера этого процесса, в записи на
    диске его нет."""
    fresh: bool
    checks: tuple[Check, ...]
    egress_ok: bool | None
    problems: Annotated[int, Min(0)]
    at: Moment


@dataclass(frozen=True)
class Module:
    """Модуль AmneziaWG этого шлюза для показа: строка версии и `srcversion` (`health.awg_module()`), тег сборки
    (`host.awg_gen().module_built`; пусто — собирали не мы)."""
    version: Annotated[str, Max(64)]
    srcversion: Annotated[str, Max(64)]
    tag: Annotated[str, Max(64)]


@dataclass(frozen=True)
class Power:
    """Слово питания платы кодами битов прошивки: что взведено сейчас и что случалось с загрузки. Пустой кортеж —
    ни один бит не взведён."""
    now: tuple[ThrottleCode, ...]
    ever: tuple[ThrottleCode, ...]


@dataclass(frozen=True)
class Hardware:
    """Железо шлюза по последнему замеру этого процесса (из `health.hardware()`; на диск не пишется — до первого
    замера после перезапуска величин нет); величины нет — `None`. Температура — тысячные
    градуса. `power` — слово питания платы; `None` — слова нет: хост не одноплатник со словом питания, прочитать
    его нечем, служба хоста не ответила или такта ещё не было. «Слова нет» — не «питание в порядке»: по `None`
    о питании не говорят ничего. Ядра без модуля AWG — имена (`health.Hardware.missing_names`, не больше 16)."""
    hostname: Annotated[str, Max(64)]
    temp_mc: int | None
    power: Power | None
    smart: Literal["ok", "fail"] | None
    kernels_total: Annotated[int, Min(0)] | None
    kernels_missing: Annotated[tuple[Token, ...], Max(16)]
    module: Module
    at: Moment


# ── настройки ────────────────────────────────────────────────────────────────
# `keep` — перечень копии настроек шлюза
_GW: Final = "agent/gateways.yaml"
MONITOR_MINUTES: Final = Setting("app.gateway.monitor_minutes", 3, Limits("int", 1, 1440, unit="min"), _GW,
                                 settable=True, keep=True)
LINK_ALERT_LOUD: Final = Setting("app.gateway.link_alert_loud", True, Limits("bool"), _GW, settable=True, keep=True)
TEMP_ALERT_C: Final = Setting("app.gateway.temp_alert_c", 75, Limits("int", 40, 100, unit="c"), _GW,
                              settable=True, keep=True)
LINK_ALERT_STREAK: Final = Setting("app.gateway.link_alert_streak", 2, Limits("int", 1), _GW)
EGRESS_ALERT_STREAK: Final = Setting("app.gateway.egress_alert_streak", 2, Limits("int", 1), _GW)
EGRESS_TARGETS: Final = Setting("app.gateway.egress_targets", ("77.88.8.8", "8.8.8.8"), Limits("list"), _GW)
EGRESS_PORT: Final = Setting("app.gateway.egress_port", 53, Limits("int", 1, 65535), _GW)
EGRESS_IDLE_MULTIPLIER: Final = Setting("app.gateway.egress_idle_multiplier", 4, Limits("int", 0), _GW)
SETTINGS: Final = (MONITOR_MINUTES, LINK_ALERT_LOUD, TEMP_ALERT_C, LINK_ALERT_STREAK, EGRESS_ALERT_STREAK,
                   EGRESS_TARGETS, EGRESS_PORT, EGRESS_IDLE_MULTIPLIER)

POWER_STREAK: Final = 2                          # серия питания — короткая
EGRESS_PROBE_S: Final = 3                        # с — соединение пробы выхода наружу к каждой цели
EGRESS_RETURN_BYTES: Final = 4096                # улика «ответы из интернета ушли пользователям» сильнее пробы
PUSH_GAP_S: Final = 2                            # снимок серверу — не чаще (механизм ядра `MIN_WAKE_GAP_S`)

__all__ = ["PUSH_JOB", "Check", "CheckCode", "EGRESS_ALERT_STREAK", "EGRESS_IDLE_MULTIPLIER", "EGRESS_PORT", "EGRESS_PROBE_S",
           "EGRESS_RETURN_BYTES", "EGRESS_TARGETS", "EgressBy", "Group", "Hardware", "Health", "LINK_ALERT_LOUD",
           "LINK_ALERT_STREAK", "MONITOR_MINUTES", "Module", "Note", "NoteCode", "POWER_STREAK", "PUSH_GAP_S", "Power",
           "QUIET_UNKNOWN", "SETTINGS", "SOFT_GROUPS", "Series", "TEMP_ALERT_C", "ThrottleCode", "Token"]
