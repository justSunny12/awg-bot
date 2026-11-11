"""credit.py — счёт дней паузы: начисление при оплате периода, пороги типов,
сколько дней можно взять сейчас. Отдельно от входа и выхода (pause): правила
счёта читают и продление (period), и создание профиля (clients).

Переходник: правила счёта — у модуля подписок агента; здесь прежние имена."""
from __future__ import annotations

from awgbot.common import settings
from awgbot.domain.services.types import PauseCredit
from awgbot.domain.services.subscription.notes import credit_of


class CreditMixin:
    # ── счёт дней паузы (docs: README, §6a «пауза подписки») ───────────────
    # Годовая: +28 при создании на год и при каждом продлении на год (даже
    # несвоевременном), копится до двух таких. Ежемесячная: +2 за каждый
    # своевременно оплаченный месяц (создание и продление, пока подписка не
    # истекла и без отсрочки), копится до 12 таких. Смена типа: остаток
    # переносится в пределах максимума нового типа. День/неделя: счёт не
    # пополняется, остаток живёт. Бессрочно: останавливать нечего — счёт ноль.

    @staticmethod
    def pause_year_days() -> int:
        return settings.get_int("pause.pause_max_total_days", 28)

    @staticmethod
    def pause_month_days() -> int:
        return settings.get_int("pause.monthly_pause_days", 2)

    @classmethod
    def pause_month_cap(cls) -> int:
        return 12 * cls.pause_month_days()

    @classmethod
    def pause_year_cap(cls) -> int:
        return 2 * cls.pause_year_days()

    def _pause_credit(self, client, new_kind: str) -> "PauseCredit":
        """Счёт после оплаты периода new_kind. client — профиль ДО оплаты (None при
        создании): модуль читает его состояние сам, по номеру."""
        return credit_of(self.agent.subscription.credit_for(None if client is None else client.id, new_kind))

    def pause_available_days(self, client_id: int) -> int:
        """Сколько дней приостановки пользователь может взять ПРЯМО СЕЙЧАС — его счёт.
        Бессрочной паузе нечего останавливать — 0. Ни остатком подписки, ни
        «максимумом за один вход» не ограничиваем."""
        return self.agent.subscription.pause_available(client_id)
