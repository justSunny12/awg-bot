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
месяца, периода и через шлюзы сначала переносится второй записи (`merge`), предел в историю не пишется — у
второй записи он тот же; снятие устройства целиком в окне — одна строка истории предела по первой записи,
двойник уходит половиной пары; у таблиц баз опроса и у строки
счётчиков — каскад внешнего ключа: они уходят с записью;
`device_born` двойнику переезда кладёт предел устройства первой записи пары — у пары он один;
прочим записям `device_born` и `device_moved` строк не заводят: строки ленивые) и `users.Dependents`
(`profile_leaving` — квота профиля в историю и прочь).
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.access.model import ADMINS, CHAT, HANDS, USERS, DeviceId, DeviceSet, ProfileId, internal, rule
from awgbot.agent.traffic.model import (Bonus, BonusText, DeviceUsage, Handshake,
                                        LimitSet, Online, ProfileMonth, RfOf, RfShown, Total, Usage, Ym)
from awgbot.agent.users.model import ProfileSet
from awgbot.proto.ops import act, read
from awgbot.proto.types import Bytes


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
    @rule(HANDS, owning="self", arg="holder")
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
        """Устройства людей на связи на опорный момент (момент последнего опроса; опрос старше порога —
        «сейчас»): тот же момент, что у значка `DeviceUsage.online` и счётчика главной. Устройств в слотах
        шлюзов нет (их связь — `of_gateways`); пара переезда — одно устройство: видимая запись, рукопожатие —
        самое свежее из двух; у устройства без профиля `profile` — `None`."""

    @read
    @internal
    def handshakes(self, devices: DeviceSet) -> list[Handshake]:
        """Отметки связи записей — переезду (первое рукопожатие двойника)."""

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
    @read
    @internal
    def limit_device_check(self, profile: ProfileId, limit: Bytes) -> None:
        """Сверка предела будущего устройства профиля тем же правилом, что у `limit_device_put`, без
        записи: выше предела профиля — `failed{over_profile}` с `Over`; 0 — можно всегда, как и любой
        предел у профиля без предела. Заводящему устройство с пределом — отказать до заведения пира."""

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
    def poll(self) -> None:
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
        и пределам (с добавкой, какая есть) и отметок исчерпания при них (`dev_over:<устройство>`,
        `cli_over`) — без слов, без отметок предупреждений и без выдачи добавки (база собрана из
        копии или слиянием: о том уже говорили); причины не снимает; отметка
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
        """Сверить причины по трафику у профилей с их счётчиками и пределами и поставить отметки
        исчерпания при них — без слов и без выдачи добавки; правило — `limits_tick(quiet=True)` по этим
        профилям. Вызывающего нет; назначение —
        переналожение после восстановления."""

_ALL: Final = frozenset({"month", "of_device", "of_devices", "of_held", "of_gateways", "month_total", "months", "online",
                         "handshakes", "rf_by_profile", "rf_shown", "bonus", "bonus_parse", "limit_device_put",
                         "limit_profile_put", "limit_device_check", "period_reset", "merge", "poll", "limits_tick",
                         "month_reset", "recheck"})
SERVED: Final = {"server": _ALL, "gateway": frozenset()}

__all__ = ["Api", "SERVED"]
