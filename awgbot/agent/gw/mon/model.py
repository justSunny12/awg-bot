"""model.py — типы договора gw.mon: монитор шлюза.

Листовые типы проверок (`Check`, `CheckCode`, `Note`, `NoteCode`, `Group`, `Token`) — договор области
`gw/model.py`: их берут и модули шлюза ниже монитора, а договор нижнего модуля не импортирует договор верхнего.
Тип поля `Health.checks` — `Check` оттуда же. Здесь — правила монитора над группами проверок
(`SOFT_GROUPS`, `QUIET_UNKNOWN`).

Ресурсы хоста (процессор, память, диск), их серии и тревоги на шлюзе ведёт `health` в сборке шлюза
монитор ведёт серии линка, выхода наружу, обвязки, VPN-транзита, ядер, питания и
температуры платы. Факты железа — `health.hardware()`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.gw.model import Check, Group, Token
from awgbot.agent.settings.model import Limits, Setting
from awgbot.proto.types import Max, Min, Moment

PUSH_JOB: Final = "gw.mon.push"                  # такт снимка: его будит и сам замер, в конце

# ── правила монитора над группами проверок ───────────────────────────────────
SOFT_GROUPS: Final[tuple[Group, ...]] = ("lan", "svc", "own")     # не авария обвязки: своя серия либо без серии
QUIET_UNKNOWN: Final[tuple[Group, ...]] = ("svc", "own", "ssh")          # «не проверено» этих групп — не проблема


# ── монитор ──────────────────────────────────────────────────────────────────
EgressBy = Literal["traffic", "probe", "cache"]          # чем доказан выход наружу
ThrottleCode = Literal["under_voltage", "freq_capped", "throttled", "soft_temp_limit"]   # биты слова питания платы
Series = Literal["link", "egress", "plumbing", "lan", "kernels", "power", "temp"]


@dataclass(frozen=True)
class Health:
    """Проверки шлюза: все строки монитора, выход наружу, сколько проблем (правило «что считается проблемой» —
    здесь, не у бота: проверка с `off` или `heal` не считается вовсе; из прочих — `ok is False`, либо `ok is None`
    вне `QUIET_UNKNOWN`, без `first_tick` и без `pending` группы `lan`), когда снято и свежо ли (`fresh` — не старше двух тактов). Чем доказан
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
    о питании не говорят ничего. Ядра без модуля AWG — имена (`health.Hardware.missing_names`, не больше 16).
    `fresh` — замер не старше двух тактов монитора (то же правило, что у `Health.fresh`); замера ещё не было — поля
    «не узнать» и `fresh` ложно."""
    hostname: Annotated[str, Max(64)]
    temp_mc: int | None
    power: Power | None
    smart: Literal["ok", "fail"] | None
    kernels_total: Annotated[int, Min(0)] | None
    kernels_missing: Annotated[tuple[Token, ...], Max(16)]
    module: Module
    at: Moment
    fresh: bool


# ── настройки ────────────────────────────────────────────────────────────────
# период замера, громкость тревоги линка и порог температуры на шлюзе задаёт сервер AWG (раздел наблюдения
# документа: `wire.gwchan.doc.WATCH_KEYS`) — операцией настроек шлюза они не пишутся. Порог температуры
# объявляет и сервер (`slots.model`): там его правит администратор, один на все шлюзы
_GW: Final = "agent/gateways.yaml"
MONITOR_MINUTES: Final = Setting("app.gateway.monitor_minutes", 3, Limits("int", 1, 1440, unit="min"), _GW)
LINK_ALERT_LOUD: Final = Setting("app.gateway.link_alert_loud", True, Limits("bool"), _GW)
TEMP_ALERT_C: Final = Setting("app.gateway.temp_alert_c", 75, Limits("int", 40, 100, unit="c"), _GW,
                              settable=True)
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

__all__ = ["PUSH_JOB", "EGRESS_ALERT_STREAK", "EGRESS_IDLE_MULTIPLIER", "EGRESS_PORT", "EGRESS_PROBE_S",
           "EGRESS_RETURN_BYTES", "EGRESS_TARGETS", "EgressBy", "Hardware", "Health", "LINK_ALERT_LOUD",
           "LINK_ALERT_STREAK", "MONITOR_MINUTES", "Module", "POWER_STREAK", "PUSH_GAP_S", "Power",
           "QUIET_UNKNOWN", "SETTINGS", "SOFT_GROUPS", "Series", "TEMP_ALERT_C", "ThrottleCode"]
