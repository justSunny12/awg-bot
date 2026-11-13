"""api.py — договор модуля traffic: счётчики, пределы, добавка, месячный сброс.

Счётчики ядра читает такт опроса; пределы сверяет такт пределов: исчерпан
предел устройства — причина `traffic_device` на нём, предел профиля —
`traffic_profile` на профиле и всех его устройствах (модуль блокировок).
Устройства и профиль администратора по трафику не закрываются — ему только
говорится. Первого числа месячные счётчики, добавка и отметки уведомлений
обнуляются, причины по трафику снимаются.

Уведомлений модуль не строит: ответ такта несёт перечень «кому и о чём».
"""
from __future__ import annotations

from typing import Protocol

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.traffic.model import (Bonus, BonusText, DeviceUsage, LimitSet, LimitsReport, PollReport,
                                        ResetReport, RfOf, RfShown, Total, Usage, Ym)
from awgbot.proto.ops import act, read
from awgbot.proto.types import Bytes


class Api(Protocol):
    # ── чтение ───────────────────────────────────────────────────────────────
    @read
    def month(self, profile: ProfileId) -> Usage:
        """Трафик профиля; нет его — `failed{why: no_profile}`."""

    @read
    def of_device(self, device: DeviceId) -> DeviceUsage:
        """Трафик устройства; нет его — `failed{why: no_device}`. В окне переезда
        на новый интерфейс — сумма по устройству и его двойнику."""

    @read
    def owner_limit(self, device: DeviceId) -> Bytes:
        """Предел за месяц профиля-владельца устройства (0 — нет): «в пределах лимита профиля»
        на карточке устройства — и у держателя, которому профиль владельца не виден. Нет
        устройства — `failed{why: no_device}`."""

    @read
    def of_devices(self, profile: ProfileId) -> list[DeviceUsage]:
        """Трафик каждого устройства владельца — по записи на устройство."""

    @read
    def month_total(self) -> Total:
        """Месяц по всему серверу."""

    @read
    def rf_by_profile(self) -> list[RfOf]:
        """Трафик через шлюзы за месяц по профилям — только тем, у кого он был."""

    @read
    def rf_shown(self) -> RfShown:
        """Показывать ли трафик через шлюзы и идёт ли его учёт."""

    @read
    def bonus(self) -> Bonus:
        """Добавка из настроек; испорченная запись — умолчание."""

    @read
    def bonus_parse(self, text: BonusText) -> Bonus:
        """Разобрать ввод добавки: «50» — ГБ, «10%» — процент, «10% 50» —
        процент не больше 50 ГБ, «0» — выключить. Не разобрано — `failed{why: bonus}`."""

    # ── администратор ────────────────────────────────────────────────────────
    @act
    def limit_device_put(self, device: DeviceId, limit: Bytes) -> LimitSet:
        """Предел устройства (у пары переезда — на обеих записях). Расход ниже
        нового предела или предел снят — причина `traffic_device` снимается;
        причина профиля на устройстве не трогается. Отметки уведомлений об этом
        устройстве сбрасываются: исчерпает снова — скажут снова."""

    @act
    def limit_profile_put(self, profile: ProfileId, limit: Bytes) -> LimitSet:
        """Предел профиля. Расход ниже предела с добавкой или предел снят —
        причина `traffic_profile` снимается с профиля и устройств; собственный
        предел устройства не трогается. Профилю администратора —
        `failed{why: admin_profile}`."""

    # ── для модулей агента ───────────────────────────────────────────────────
    @act
    def period_reset(self, profile: ProfileId) -> None:
        """Обнулить счётчики периода устройств профиля — начался новый период
        подписки. Месячные не трогаются."""

    @act
    def poll(self) -> PollReport:
        """Такт опроса: счётчики всех интерфейсов — в месяц и период (откат
        счётчика ядра — всё текущее значение идёт в прирост), отметки связи,
        трафик через шлюзы. Одной транзакцией; второй вызов ждёт конца первого."""

    @act
    def limits_tick(self) -> LimitsReport:
        """Такт пределов после опроса: исчерпания, предупреждения на пороге,
        добавка — каждое по разу в месяц."""

    @act
    def month_reset(self, month: Ym) -> ResetReport | None:
        """Начало месяца `month`: архив закрытого месяца, обнуление месячных
        счётчиков, добавки и отметок, снятие причин по трафику. Месяц уже
        сброшен — `None`: второго сброса и рассылки нет."""
