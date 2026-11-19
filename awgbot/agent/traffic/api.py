"""api.py — договор модуля traffic.

Счётчики ядра читает такт опроса; пределы сверяет такт пределов: исчерпан предел устройства —
причина `traffic_device` на нём, предел профиля — `traffic_profile` на профиле и всех его
устройствах (модуль блокировок). Устройства и профиль администратора по трафику не закрываются —
ему только говорится. В начале месяца счётчики, добавка и отметки сказанного обнуляются, причины
по трафику снимаются. Строки счётчиков и квоты ленивые: нет строки — нули и предела нет. «На
связи» — одно правило и один опорный момент (`model.py`, шапка).

Нижним модулям модуль отвечает исполнением их портов (`traffic/serves.py`): `devices.Lifecycle`
(`device_leaving` — предел устройства в историю, строки счётчиков и баз опроса прочь; уходит половина
пары переезда (финал `devices.twin_keep` — первая запись, отмена `twin_drop` — двойник) — её расход
месяца, периода и через шлюзы сначала переносится второй записи (`merge`, журналу пары — `merged`); у таблиц баз
опроса и у строки счётчиков — каскад внешнего ключа: журнал пары их не возит (строку счётчиков
заводит и опрос, не только решение о пределе), у второго сервера и при отмене журнала они уходят с
записью;
`device_born` двойнику переезда кладёт предел устройства первой записи пары — у пары он один;
прочим записям `device_born` и `device_moved` строк не заводят: строки ленивые) и `users.Dependents`
(`profile_leaving` — квота профиля в историю и прочь). Ролям без пары серверов —
`traffic/serves.py::NoReplica`.
"""
from __future__ import annotations

from typing import Final, Protocol, Sequence

from awgbot.agent.access.model import ADMINS, CHAT, HANDS, USERS, DeviceId, DeviceSet, ProfileId, internal, rule
from awgbot.agent.traffic.model import (Bonus, BonusText, Delta, Deltas, DeltasApplied, DeviceUsage, Handshake,
                                        LimitSet, Live, Online, Polled, ProfileMonth, RfOf, RfShown, Total, Usage, Ym)
from awgbot.agent.users.model import ProfileSet
from awgbot.proto.ops import act, read
from awgbot.proto.types import Addr4, Bytes, IfName, Net4


class Links(Protocol):
    """Состав учёта трафика через шлюзы — порт к маршрутизации (и через неё — к слотам и резерву);
    исполнение — `routing/serves.py::Links`. Нужен в теле опроса: состав и запись счётчиков — одна
    транзакция."""

    def rf_links(self) -> list[IfName]:
        """Линки, трафик через которые — трафик через шлюзы; пусто — учёта нет."""

    def pair_peer4(self) -> Addr4 | None:
        """Адрес второго сервера в линке пары; `None` — пары нет."""

    def rf_on(self) -> bool:
        """Доступ через шлюзы развёрнут и включён (условие показа строк трафика через шлюзы;
        самопроверка обвязки в него не входит)."""

    def subnets(self) -> list[Net4]:
        """Подсети пользователей, чей трафик через шлюзы считается, — составу таблицы учёта."""


class Replica(Protocol):
    """Журнал данных пары — порт к резерву (исполнение — `reserve/serves.py`
    журнала): что счётчики изменились. Зовётся в транзакции записи счётчиков; смысл счёта остаётся
    здесь — журнал возит, не зная колонок. Обратно журнал зовёт `deltas_apply`, `month_replay`,
    `period_replay`, `merge`, `recheck`."""

    def noted(self, rows: Sequence[Delta]) -> None:
        """Дельты опроса."""

    def month_reset(self, month: Ym) -> None:
        """Месячный сброс `month` записан."""

    def period_reset(self, profile: ProfileId) -> None:
        """Счётчики периода профиля обнулены."""

    def merged(self, source: DeviceId, target: DeviceId) -> None:
        """Счётчики записи `source` слиты в `target`."""


class Api(Protocol):
    # ── чтение ───────────────────────────────────────────────────────────────
    @read
    @rule(HANDS, owning="self", arg="profile")
    def month(self, profile: ProfileId) -> Usage:
        """Трафик профиля; нет его — `failed{no_profile}`. Мгновенная."""

    @read
    @rule(HANDS, owning="device", arg="device")
    def of_device(self, device: DeviceId) -> DeviceUsage:
        """Трафик устройства (с пределом профиля-владельца — держателю тоже); нет его —
        `failed{no_device}`."""

    @read
    @rule(USERS, owning="profile", arg="profile")
    def of_devices(self, profile: ProfileId) -> list[DeviceUsage]:
        """Трафик каждого устройства владельца — по записи на устройство, в порядке `devices.of_profile`."""

    @read
    @rule(USERS, owning="profile", arg="holder")
    def of_held(self, holder: ProfileId) -> list[DeviceUsage]:
        """Трафик устройств, переданных профилю."""

    @read
    @rule(ADMINS)
    def of_gateways(self) -> list[DeviceUsage]:
        """Трафик устройств, стоящих в слотах шлюзов, — экрану «🛰 Шлюзы»."""

    @read
    @rule(ADMINS)
    def month_total(self) -> Total:
        """Месяц по всему серверу с трафиком через шлюзы вне профилей."""

    @read
    @rule(ADMINS)
    def months(self) -> list[ProfileMonth]:
        """Месяц каждого профиля-владельца (служебный и держатели не в счёт) — по убыванию
        расхода, при равенстве — в порядке списка администратора."""

    @read
    @rule(ADMINS)
    def online(self) -> list[Online]:
        """Записи на связи на опорный момент (момент последнего опроса; опрос старше порога —
        «сейчас»): тот же момент, что у значка `DeviceUsage.online` и счётчика главной."""

    @read
    @internal
    def handshakes(self, devices: DeviceSet) -> list[Handshake]:
        """Отметки связи записей — переезду (первое рукопожатие двойника) и кворуму резерва."""

    @read(time="apply")
    @internal
    def live(self) -> Live:
        """Справка «на связи» по свежему опросу интерфейсов (`peers.show`) тем же правилом и
        порогом, что у `online`, на «сейчас»; счётчиков не пишет. Свежее чтение — не чаще раза в
        30 с (монотонными часами сборки), между ними — прежняя справка; `flowing` — суммарный приём
        записей устройств вырос против прошлой справки, если она не старше 90 с. Ходит к службе
        хоста."""

    @read
    @rule(ADMINS)
    def rf_by_profile(self) -> list[RfOf]:
        """Трафик через шлюзы за месяц по профилям — только у кого он был."""

    @read
    @rule(ADMINS)
    def rf_shown(self) -> RfShown:
        """Показывать ли трафик через шлюзы и почему учёт не идёт."""

    @read
    @rule(ADMINS)
    def bonus(self) -> Bonus:
        """Добавка из настроек; испорченная запись — умолчание."""

    @read
    @rule(ADMINS)
    def bonus_parse(self, text: BonusText) -> Bonus:
        """Разобрать ввод добавки: «50», «10%», «10% 50», «0»; не разобрано — `failed{bonus}`."""

    # ── пределы ──────────────────────────────────────────────────────────────
    @act
    @rule(USERS, owning="owned", arg="device", via=CHAT, target="device")
    def limit_device_put(self, device: DeviceId, limit: Bytes) -> LimitSet:
        """Предел устройства (у пары — на обеих записях). Расход ниже нового предела или предел
        снят — причина `traffic_device` снимается; причина профиля не трогается. Отметки
        сказанного об этом устройстве сбрасываются. Выше предела профиля-владельца —
        `failed{over_profile}` с `Over`; 0 — можно всегда. Прежний предел — в историю."""

    @act
    @rule(ADMINS, arg="profile", via=CHAT, target="profile")
    def limit_profile_put(self, profile: ProfileId, limit: Bytes, notify: bool = True) -> LimitSet:
        """Предел профиля. Расход ниже предела с добавкой или предел снят — `traffic_profile`
        снимается с профиля и устройств. Профилю администратора — `failed{admin_profile}`.
        Предел изменился и `notify` — владельцу `evt_traffic_limit_changed`."""

    # ── для модулей агента ───────────────────────────────────────────────────
    @act
    @internal
    def period_reset(self, profile: ProfileId) -> None:
        """Обнулить счётчики периода устройств профиля (новый период подписки) — в транзакции
        вызывающего. Месячные не трогаются."""

    @act
    @internal
    def merge(self, source: DeviceId, target: DeviceId) -> None:
        """Счётчики записи `source` — в запись `target` сложением; у `source` после — нули (повтор той же
        пары не сложит дважды). Снятие половины пары переезда переносит её расход само
        (`devices.Lifecycle.device_leaving`); явный вызов перед ним безвреден."""

    @act
    @internal
    def poll(self) -> Polled:
        """Такт опроса: пиры всех интерфейсов устройств (`peers.ifaces`, `peers.show`; интерфейс,
        который не прочитался, пропущен — его пиры ждут следующего такта) — в месяц и период (откат
        счётчика, перезагрузка хоста по `health.boot()`, смена ключа пира — всё текущее значение
        идёт в прирост; запись, у которой базы ещё нет, первым показанием только кладёт базу),
        отметки связи, трафик через шлюзы, опорный момент «на связи». Одной
        транзакцией; второй вызов ждёт конца первого. Ходит к службе хоста."""

    @act
    @internal
    def limits_tick(self, quiet: bool = False) -> None:
        """Такт пределов после опроса: исчерпания, предупреждения на пороге, добавка — каждое по
        разу в месяц; события — `evt_traffic_*`. `quiet` — только постановка причин по счётчикам
        и пределам (с добавкой, какая есть), без слов, без отметок сказанного и без выдачи добавки
        (база собрана из копии или слиянием: о том уже говорили); причины не снимает; отметка
        месячного сброса (`last_monthly_reset`) не нынешний месяц — счётчики не этого месяца,
        ничего не ставится."""

    @act
    @internal
    def month_reset(self, month: Ym, force: bool = False) -> bool:
        """Начало месяца `month`: архив закрытого, обнуление месячных счётчиков, добавки и
        отметок, снятие причин по трафику; `evt_traffic_month_reset`: владельцу — если у профиля
        есть предел или свои (не переданные) устройства с пределом (их и называет), держателю —
        переданные ему устройства с пределом одним словом; без пределов слова нет. Месяц уже
        сброшен (отметка `last_monthly_reset` не старше `month`) — `False`. `force` — без сверки с
        отметкой (возврат пользователей без слияния)."""

    @act
    @internal
    def recheck(self, profiles: ProfileSet) -> None:
        """Сверить причины по трафику у профилей с их счётчиками и пределами — без слов и отметок
        сказанного (после слияния копий и переноса хвоста журнала пары); правило — `limits_tick(
        quiet=True)` по этим профилям."""

    @act
    @internal
    def deltas_apply(self, batch: Deltas, month: Ym) -> DeltasApplied:
        """Приложить приросты, пришедшие журналом пары: `month` — месяц сброса, которым их пометила
        вторая сторона. Месяц не старше месяца счётчиков здесь (отметка `last_monthly_reset`, нет её —
        календарный месяц в поясе показа) — в месяц и период, как их записал бы свой опрос; месяц
        старше (пачка снята до сброса, а доехала после) — в архив того месяца (строка устройства и
        месяца дописывается, нет её — заводится с владельцем устройства) и в период: месячный сброс
        период не трогает. Отметка связи — только позже записанной (опоздавшая пачка её не
        откатывает). Записи, которой здесь уже нет, — мимо; нулевой прирост архивной строки не
        заводит. В транзакции вызывающего."""

    @act
    @internal
    def month_replay(self, month: Ym) -> None:
        """Месячный сброс, пришедший журналом пары: как `month_reset`, без слов."""

    @act
    @internal
    def period_replay(self, profile: ProfileId) -> None:
        """Сброс счётчиков периода, пришедший журналом пары."""

    # ── резерву: транзит второго сервера через свои шлюзы ────────────────────
    # Операция — последней в теле класса: её имя заслонило бы пометку `read` у операций ниже неё.
    @read
    @internal
    def read(self) -> tuple[int, int, str] | None:
        """Счётчики транзита второго сервера через свои шлюзы — из таблицы учёта (`fw.acct_get`): `(up, down, gen)`
        — байт с линка пары в линки слотов (`rfp_up`), байт обратно (`rfp_dn`) и поколение показаний «номер загрузки
        хоста:handle таблицы» (перезагрузка или сброс правил обнуляют счётчики: дельты считают по поколению). Таблицы
        нет — `None`; счётчиков транзита в ней нет (пары нет) — нули. Служба хоста отказала или номер загрузки не
        прочитан — отказ как есть: поколение без номера загрузки не назвать. Ничего не пишет. Зовёт резерв (объём
        эпизода, когда второй сервер ходит через мои шлюзы)."""


_ALL: Final = frozenset({"month", "of_device", "of_devices", "of_held", "of_gateways", "month_total", "months", "online",
                         "handshakes", "live", "rf_by_profile", "rf_shown", "bonus", "bonus_parse", "limit_device_put",
                         "limit_profile_put", "period_reset", "merge", "poll", "limits_tick", "month_reset", "recheck",
                         "deltas_apply", "month_replay", "period_replay", "read"})
SERVED: Final = {"server": _ALL, "gateway": frozenset(), "guest": _ALL}

__all__ = ["Api", "Links", "Replica", "SERVED"]
