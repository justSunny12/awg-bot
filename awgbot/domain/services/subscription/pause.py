"""pause.py — приостановка подписки («в отпуск»): вход пользователя и админа,
выход (руками, по сроку, по коду из письма), авто-выход планировщиком и
каскад PAUSED на устройства с уведомлениями держателям.

Переходник: решает и пишет модуль подписок агента (`self.agent.subscription`),
здесь — прежние сигнатуры и кортежи ответа, уведомления по фактам (notes).
Вызовы отсюда идут из своего процесса — без актора, как и прежде: владелец
снимает здесь любую приостановку, и экраны сами решают, кому кнопку показать."""
from __future__ import annotations

from awgbot.domain.services.types import Notification
from awgbot.domain.services.subscription.notes import end_of, notes
from awgbot.proto.errors import ApiError


class PauseMixin:
    # ── Приостановка подписки («в отпуск») ───────────────────────────────────

    def enter_pause(self, client_id: int, days: int = None):
        """Самоблок пользователя (mode=user). Резервирует `days` дней вперёд
        (сдвигает period_end), ставит PAUSED пользователю и каскадом устройствам.
        days=None — берёт весь доступный максимум (обратная совместимость);
        иначе резервирует ровно min(days, доступное). Возвращает
        (ok, reserved_days, notifications, code)."""
        try:
            got = self.agent.subscription.pause(client_id, days)
        except ApiError as e:
            if e.name == "failed":
                return (False, 0, [], None)
            raise
        return (True, got.reserved_days, notes(self, got.tell), got.code)

    def enter_admin_pause(self, client_id: int, days: int):
        """Приостановка подписки при АДМИНСКОМ блоке пользователя. days>0 — срочная
        (admin_fixed: +days вперёд, авто-выход по сроку); days==0 — бессрочная
        (admin_open: period_end→NULL temp, снимок в pause_saved_end, пересчёт при
        снятии). Без лимита 28 и без привязки к годовой. НЕ ставит сам блок-бит
        (это делает вызывающий block_client_manual) и НЕ шлёт уведомлений
        (уведомляет вызывающий по notify-флагу). Возвращает reserved (0 у open)."""
        return self.agent.subscription.pause_admin(client_id, days)

    def exit_pause(self, client_id: int, *, auto: bool):
        """Выход из приостановки руками (любой режим). Пересчитывает фактическую
        длительность, правит period_end по режиму, снимает PAUSED-каскад.
        Возвращает (ok, actual_days, new_end, notifications).

        Выход по сроку — только такт приостановок (`check_pauses`): он сверяет
        срок и не трогает открытую приостановку администратора, поэтому
        `auto=True` здесь — отказ, а не снятие без проверки."""
        if auto:
            raise ValueError("exit_pause: выход по сроку — у такта приостановок (check_pauses)")
        try:
            got = self.agent.subscription.resume(client_id)
        except ApiError as e:
            if e.name != "failed":
                raise
            got = None
        if got is None:
            return (False, 0, None, [])
        return (True, got.days, end_of(got.end), notes(self, got.tell))

    def resume_by_email_code(self, code: str):
        """Аварийный email-выход: найти пользователя с активной паузой и данным
        одноразовым кодом, снять паузу. Возвращает (ok, notifications): ok=False
        если код не найден/не на паузе (тогда вызывающий молчит — письмо
        помечается прочитанным без ответа). Код одноразовый: выход гасит его,
        повторное письмо с тем же кодом уже не сматчится."""
        got = self.agent.subscription.resume_by_code(code)
        if got is None:
            return (False, [])
        return (True, notes(self, got.tell))

    def check_pauses(self) -> list["Notification"]:
        """Scheduler: авто-выход из СРОЧНЫХ приостановок (user/admin_fixed), у
        которых истёк зарезервированный срок. admin_open (бессрочные) — не трогаем,
        их снимает только админ."""
        out: list[Notification] = []
        for got in self.agent.subscription.pause_tick():
            out += notes(self, got.tell)
        return out
