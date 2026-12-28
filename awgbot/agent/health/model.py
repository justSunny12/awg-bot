"""model.py — типы договора модуля health: факты о хосте как о машине (роли сервера и шлюза).

Загрузка хоста — один факт на всех: модули сверяют «моё состояние в ядре обнулилось» по `Boot.id` в своём такте.
Ресурсы (процессор, память, диск) и их тревоги — здесь на обеих ролях; температура платы,
питание, SMART и покрытие ядер модулем AWG — факты здесь, серии и тревоги по ним — у монитора шлюза (`gw.mon`).
Живость службы AWG — у `peers`. Замеры даёт служба хоста (`host.metrics()`); агент файлов ядра не читает.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.settings.model import Limits, Setting
from awgbot.proto.types import Bytes, Max, Min, Moment, Seconds

BootId = Annotated[str, Min(1), Max(64)]                 # идентификатор загрузки ядра: меняется ровно при перезагрузке
Percent = Annotated[int, Min(0), Max(100)]
Centi = Annotated[int, Min(0), Max(10_000)]              # сотые доли процента
Mount = Annotated[str, Max(256)]                         # точка монтирования, как её назвать человеку
ModVer = Annotated[str, Max(64)]
KernelName = Annotated[str, Max(64)]                     # версия ядра, как её называет каталог модулей (`uname -r`)
HostName = Annotated[str, Min(1), Max(64)]               # имя машины: в Linux не длиннее 64 (`HOST_NAME_MAX`)
KERNEL_NAMES: Final = 16                                 # имён ядер без модуля AWG в ответе (как у `core.host.Kernels`)
Resource = Literal["cpu", "ram", "disk"]
Word = Literal["high", "recovered", "stale"]             # что пора сказать о ресурсе (`stale` — снять ждущее)
Smart = Literal["ok", "fail"]                            # вердикт SMART корневого носителя


@dataclass(frozen=True)
class Boot:
    """Загрузка хоста: идентификатор и момент загрузки системы."""
    id: BootId
    at: Moment


@dataclass(frozen=True)
class Load:
    """Загрузка ресурса: `shown` — целым процентом, как её пишут человеку; `centi` — в сотых долях, лишнее
    отброшено: с порогом сравнивается она (79,6 % при пороге 80 — норма)."""
    shown: Percent
    centi: Centi


@dataclass(frozen=True)
class Disk:
    """Носитель с данными: точка монтирования, всего и занято (как у df)."""
    mount: Mount
    total: Bytes
    used: Bytes


@dataclass(frozen=True)
class Resources:
    """Замер ресурсов хоста; `None` у поля — данных нет. Загрузка диска — по файловой системе каталога данных
    агента; `disk_avail` — сколько на ней доступно без резерва суперпользователя («свободно» на экране).
    `hostname` — имя машины (как `gethostname`); `None` — не узнать. `at` — когда снят; `fresh` — замер не старше
    двух тактов (`fresh_age`)."""
    cpu: Load | None
    ram: Load | None
    disk: Load | None
    disk_avail: Bytes | None
    ram_total: Bytes | None
    ram_available: Bytes | None
    disks: list[Disk]
    uptime: Seconds | None
    hostname: HostName | None
    at: Moment
    fresh: bool


@dataclass(frozen=True)
class Taken:
    """Одно чтение хоста на такт монитора шлюза (`taken`): замер ресурсов, ещё не записанный (`observed`), и то, что
    `hardware` взяла бы из такого же чтения, — температура платы, плата ли это со словом питания, корневой носитель.
    `warm` — первый замер процесса (прогрев): серий он не двигает."""
    resources: Resources
    warm: bool
    temp_mc: int | None
    board: bool
    root_dev: Annotated[str, Max(256)] | None


FRESH_TICKS: Final = 2                                   # замер старше стольких периодов своего такта — такт пропущен


def fresh_age(age_s: float | None, period_s: int) -> bool:
    """Свеж ли замер возраста `age_s` секунд при такте раз в `period_s`: не старше `FRESH_TICKS` тактов. Правило одно
    для всего, что мерит такт (ресурсы хоста, проверки и железо шлюза): порог устаревания знает тот, кто мерил, а
    не показывающий. Возраст не узнать (момент не разобран или позже часов — часы шагнули назад) — несвежий."""
    return age_s is not None and 0 <= age_s <= FRESH_TICKS * period_s


@dataclass(frozen=True)
class AwgModule:
    """Модуль ядра amneziawg, каким его видит запущенное ядро: обе строки пусты — модуля нет. Сборки различает
    `srcversion`."""
    version: ModVer
    srcversion: ModVer


@dataclass(frozen=True)
class Hardware:
    """Железо хоста сейчас (одноплатный компьютер шлюза): температура платы в тысячных градуса, слово питания
    (`throttled`, битовая маска прошивки), SMART корневого носителя, ядра без модуля AWG — числом и поимённо
    (`missing_names`: первые `KERNEL_NAMES` по порядку каталога; монитор шлюза называет их в событии). `None` — не
    узнать или датчика нет; ядра не узнать — `kernels_*` `None`, `missing_names` пусто. Вне одноплатника слово
    питания не спрашивается — там оно `None`, как и при непрочитанном замере (плата неизвестна)."""
    temp_mc: int | None
    throttled: Annotated[int, Min(0)] | None
    smart: Smart | None
    kernels_total: Annotated[int, Min(0)] | None
    kernels_missing: Annotated[int, Min(0)] | None
    missing_names: Annotated[tuple[KernelName, ...], Max(KERNEL_NAMES)]


@dataclass(frozen=True)
class Streak:
    """Серии замеров подряд: превышений и нормы. Правило одно для ресурсов хоста и для серий монитора шлюза."""
    hi: int = 0
    lo: int = 0

    def step(self, bad: bool | None, armed: bool, need: int) -> tuple["Streak", Word | None]:
        """Следующие серии и слово: `high` — серия превышений дошла до `need`, а тревога не взведена;
        `recovered` — серия нормы дошла до `need` при взведённой; `stale` — серия только что дошла до `need`
        (на прошлом шаге была короче), а слова для человека нет: ждущее слово обратного смысла перестало быть
        правдой, и владелец снимает его нить. `stale` — один раз на краю: в покое серия стоит на потолке и
        слова нет. `bad is None` — замера нет: всё как было. Счётчики — с потолком `need`."""
        if bad is None:
            return self, None
        if bad:
            now = Streak(hi=min(self.hi + 1, need), lo=0)
            if now.hi >= need and not armed:
                return now, "high"
            return now, ("stale" if self.hi < need <= now.hi else None)
        now = Streak(hi=0, lo=min(self.lo + 1, need))
        if now.lo >= need and armed:
            return now, "recovered"
        return now, ("stale" if self.lo < need <= now.lo else None)


# ── замечания при запуске (`Built.remarks`, форма — `kernel.wiring.Remark`) ──
# disk_low: мало места под каталогом данных; данные `free_mb`, `need_mb`
RemarkCode = Literal["disk_low"]
DISK_LOW_MB: Final = 200                                 # порог замечания о месте под каталогом данных

# ── причины отказов `unavailable{via: core, op, code, why, detail}` — общей формы (`proto.errors.HostRefusal`) ──
# своих кодов отказа у модуля нет: «не прочитана загрузка» — отказ `host.boot` как есть

# ── настройки ────────────────────────────────────────────────────────────────
# на шлюзе пороги, тумблер и длину серии задаёт сервер AWG (раздел наблюдения документа)
_RES: Final = "agent/resource_alerts.yaml"
_MON: Final = "agent/monitoring.yaml"
ALERTS_ON: Final = Setting("resource_alerts.enabled", True, Limits("bool"), _RES, settable=True)
THRESHOLD_CPU: Final = Setting("resource_alerts.thresholds_percent.cpu", 80, Limits("int", 1, 100, unit="pct"), _RES,
                               settable=True)
THRESHOLD_RAM: Final = Setting("resource_alerts.thresholds_percent.ram", 80, Limits("int", 1, 100, unit="pct"), _RES,
                               settable=True)
THRESHOLD_DISK: Final = Setting("resource_alerts.thresholds_percent.disk", 80, Limits("int", 1, 100, unit="pct"), _RES,
                                settable=True)
ALERT_STREAK: Final = Setting("app.monitoring.alert_streak", 5, Limits("int", 1, 100), _MON, settable=True)
SETTINGS: Final = (ALERTS_ON, THRESHOLD_CPU, THRESHOLD_RAM, THRESHOLD_DISK, ALERT_STREAK)
