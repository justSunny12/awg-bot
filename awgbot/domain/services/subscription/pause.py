"""pause.py — приостановка подписки («в отпуск»): вход пользователя и админа,
выход (руками, по сроку, по коду из письма), авто-выход планировщиком и
каскад PAUSED на устройства с уведомлениями держателям.

Переходник: решает и пишет модуль подписок агента (`self.agent.subscription`),
здесь — прежние сигнатуры и кортежи ответа, события по фактам (notes); место в
кортеже уведомлений осталось — пустой список.
Вызовы отсюда идут из своего процесса — без актора, как и прежде: владелец
снимает здесь любую приостановку, и экраны сами решают, кому кнопку показать."""
from __future__ import annotations

from awgbot.domain.services.subscription.notes import end_of, notes
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.util import timeutil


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

    def exit_pause(self, client_id: int, *, auto: bool, by: str = "admin", tell: bool = True,
                   owner: bool = False):
        """Выход из приостановки руками (любой режим). Пересчитывает фактическую
        длительность, правит period_end по режиму, снимает PAUSED-каскад.
        Возвращает (ok, actual_days, new_end, notifications) — уведомлений нет,
        держателям «доступ снова активен» — событием.

        `by` — кто снял (`owner` — владелец со своего экрана, `admin` — прочие
        пути): вариант события держателям. Владельцу о снятии руками говорится только
        `owner=True` при `by="admin"` (экран снятия администратором с включённым
        «уведомить»): снявшему самому — итог на экране. `tell=False` — слова снятия
        выбрасываются: о них скажет вызывающий своими словами.

        Выход по сроку — только такт приостановок (`check_pauses`): он сверяет
        срок и не трогает открытую приостановку администратора, поэтому
        `auto=True` здесь — отказ, а не снятие без проверки."""
        if by not in ("owner", "admin"):
            raise ValueError(f"exit_pause: кто снял — owner или admin, а не {by!r}")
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
        if tell:
            notes(self, got.tell, how=f"by_{by}")
            if owner and by == "admin":
                self._lifted_by_admin(client_id, got.end)
        return (True, got.days, end_of(got.end), [])

    def _lifted_by_admin(self, client_id: int, end) -> None:
        """«Пауза снята администратором» владельцу, с новым концом подписки (у кого
        аккаунта Telegram нет — тому и прежде не писали)."""
        from awgbot.domain.services import eventto      # пакет services сам собирается из этого миксина
        client = self.db.get_client(client_id)
        to = eventto.user(self, client)
        if to is None:
            return
        fields = {"profile": eventto.ref(client), "at": timeutil.now_iso()}
        if end:
            fields["end"] = str(end)
        self.agent.events.emit(ev.evt_subscription_resumed, "by_admin", fields, to=[to])

    def resume_by_email_code(self, code: str):
        """Аварийный email-выход: найти пользователя с активной паузой и данным
        одноразовым кодом, снять паузу; владельцу и держателям — событиями.
        Возвращает (ok, notifications) — уведомлений нет: ok=False
        если код не найден/не на паузе (тогда вызывающий молчит — письмо
        помечается прочитанным без ответа). Код одноразовый: выход гасит его,
        повторное письмо с тем же кодом уже не сматчится."""
        got = self.agent.subscription.resume_by_code(code)
        if got is None:
            return (False, [])
        notes(self, got.tell, how="email_code")
        return (True, [])

    def check_pauses(self) -> list:
        """Scheduler: авто-выход из СРОЧНЫХ приостановок (user/admin_fixed), у
        которых истёк зарезервированный срок. admin_open (бессрочные) — не трогаем,
        их снимает только админ. О снятых — событиями; уведомлений не возвращает."""
        for got in self.agent.subscription.pause_tick():
            notes(self, got.tell, how="auto")
        return []
