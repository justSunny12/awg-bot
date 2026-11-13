"""period.py — продление периода, прямая правка дат, +N дней объявлением и
отсрочка годовой: всё, что двигает границы периода подписки (пауза — в pause).

Переходник: решает и пишет модуль подписок агента (`self.agent.subscription`),
здесь — прежние сигнатуры, прежние типы ответа, отказы прежними словами и
события по фактам ответа (notes)."""
from __future__ import annotations

from awgbot.util import timeutil
from awgbot.agent.subscription.model import KIND
from awgbot.domain.services.types import DaysExtension, ExtendResult, Notification, ServiceError
from awgbot.domain.services.subscription.notes import credit_of, end_of, notes
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError


def _why(e: ApiError) -> str:
    return str(e.data.get("why", ""))


class PeriodMixin:
    # ── Продление ────────────────────────────────────────────────────────────

    def remaining_for(self, client_id: int) -> int:
        """Секунд до конца текущего периода (для диалога сохранения остатка)."""
        return self.agent.subscription.remaining(client_id)

    def extend_period(self, client_id: int, period_kind: str, keep_remainder: bool, *,
                      owner: bool = True) -> ExtendResult:
        """Поток 3: закрыть текущий период, создать новый (+остаток если keep),
        обнулить ПЕРИОДНЫЙ трафик, снять блокировку если был истёкшим, уведомить.
        `owner=False` — владельцу о продлении не говорить (тумблер экрана продления);
        держателям — как всегда."""
        try:
            got = self.agent.subscription.extend(client_id, period_kind, keep_remainder)
        except ApiError as e:
            if e.name == "failed" and _why(e) == KIND:
                raise ServiceError(f"Неизвестный период: {period_kind}") from None
            if e.name == "failed":
                raise ServiceError("Пользователь не найден") from None
            raise
        # идущую приостановку продление закрывает: держателям — «снята администратором»
        return ExtendResult(new_end=end_of(got.end),
                            notifications=notes(self, got.tell, owner=owner, how="by_admin"),
                            pause=credit_of(got.credit))

    def set_subscription_dates(self, client_id: int, new_start, new_end, *, owner: bool = True,
                               changed: bool = False):
        """Прямая правка дат подписки админом (не продление): пишем ровно
        заданные даты. Статус пересчитываем по new_end относительно now:
        будущее → active, прошлое → expired. При СМЕНЕ статуса приводим в
        порядок блокировки устройств (как watchdog/extend), иначе получим
        рассинхрон «подписка активна, а устройства заблокированы по EXPIRY»
        (или наоборот). period_kind и pause НЕ трогаем. Возвращает
        (start, end, notifications).

        О смене статуса — событиями: держателям всегда, владельцу — если `owner`
        (тумблер экрана правки). `changed` — экран правки: владельцу, которому
        домен ничего не сказал (статус не сменился), — «срок подписки изменён»."""
        try:
            got = self.agent.subscription.dates_put(
                client_id, timeutil.to_iso(new_start), timeutil.to_iso(new_end) if new_end else None)
        except ApiError as e:
            if e.name == "failed":
                raise ServiceError("Профиль не найден") from None
            raise
        out = notes(self, got.tell, owner=owner)
        if changed and owner and not any(t.to == "owner" for t in got.tell):
            self._period_changed(client_id, new_end)
        return new_start, new_end, out

    def _period_changed(self, client_id: int, new_end) -> None:
        """«Срок подписки изменён» владельцу (у кого аккаунта Telegram нет — тому и прежде не писали)."""
        from awgbot.domain.services import eventto      # пакет services сам собирается из этого миксина
        client = self.db.get_client(client_id)
        to = eventto.user(self, client)
        if to is None:
            return
        fields = {"profile": eventto.ref(client), "at": timeutil.now_iso()}
        if new_end:
            fields["end"] = timeutil.to_iso(new_end)
        self.agent.events.emit(ev.evt_profile_terms_changed, "period", fields, to=[to])

    # ── объявление с продлением: правая граница периода уезжает на N дней ────

    def _days_extensions(self, plan, clients: dict) -> list["DaysExtension"]:
        out: list[DaysExtension] = []
        for p in plan:
            c = clients.get(p.profile) or self.db.get_client(p.profile)
            if p.unlimited:
                out.append(DaysExtension(c))
            else:
                out.append(DaysExtension(c, end_of(p.old_end), end_of(p.new_end), from_now=p.from_now))
        return out

    def extension_plan(self, client_ids, days: int) -> list["DaysExtension"]:
        """Что даст продление на days дней каждому профилю — без записи, для
        превью. Активная — конец + N; истёкшая — сегодня + N (плюшка за простой
        или «неделька на слюнки» — от старого конца она была бы пустой);
        открытая админ-пауза — сохранённый конец (period_end на ней пуст);
        бессрочная — ничего. Порядок — по имени профиля."""
        ids = sorted({int(c) for c in (client_ids or ())})
        return self._days_extensions(self.agent.subscription.days_plan(ids, int(days)), {})

    def extend_days(self, client_ids, days: int) -> tuple[list["DaysExtension"], list["Notification"]]:
        """Применить extension_plan — одной транзакцией. Начало и тип периода,
        периодный трафик, долг отсрочки не трогаются: только правая граница
        уезжает на N дней. Истёкшим снимается EXPIRY (как при правке дат),
        держателям их устройств — «доступ вернулся»; штатное «Подписка
        продлена до …» владельцу глушится — эту роль играет шапка объявления."""
        ids = sorted({int(c) for c in (client_ids or ())})
        before = {cid: self.db.get_client(cid) for cid in ids}     # профили в плане — какими были до записи
        got = self.agent.subscription.days_add(ids, int(days))
        return self._days_extensions(got.plan, before), notes(self, got.tell)

    def activate_grace(self, client_id: int, days: int):
        """Пользователь сам продлевает годовую подписку на дни отсрочки (один раз
        за период). Возвращает (ok, end|None): ok=False если предложение протухло
        (истёк / уже использовано / не годовой). Дни — настройка установки:
        `days` вызывающего (он берёт ту же настройку) в решение не идёт."""
        try:
            end = self.agent.subscription.grace_take(client_id)
        except ApiError as e:
            if e.name == "failed":
                return (False, None)
            raise
        return (True, end_of(end))
