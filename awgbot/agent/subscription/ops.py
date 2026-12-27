"""ops.py — исполнитель договора модуля subscription.

Модуль пишет только свои таблицы (срок, отсрочка, приостановка, их истории); причины `expiry` и `paused` ставит и снимает операциями модуля блокировок, счётчики периода
обнуляет модуль трафика — в той же транзакции. Кто действует, тело узнаёт по актору вызова
(`access.whoami`): владелец снимает только свою приостановку, администратору о взятой им самим отсрочке
не говорится. Публичных методов вне `Api` нет; исполнения портов нижних (`serves.py`) зовут закрытые
`_profile_leaving` и `_admin_paused`, такты — `_expiry_tick`, `_mail_tick`.
"""
from __future__ import annotations

from typing import Final

from awgbot.agent.access.model import ProfileId
from awgbot.agent.notify.mail.model import Letter
from awgbot.agent.subscription import _days, _expiry, _mail, _pause, _period, _view
from awgbot.agent.subscription._ctx import Ctx
from awgbot.agent.subscription.model import (AdminDays, Credit, DatesSet, Days, DaysAdded, DaysPlan, Expiring,
                                             Extended, GraceTaken, Kind, KindLabel, OwnerTerms, Paused, ResumeCode,
                                             Resumed, Rules, Sub)
from awgbot.agent.users.model import Leaving, ProfileSet
from awgbot.proto.types import Moment


# в классе имя `list` занято операцией: перечни — именами модуля
_DaysPlans = list[DaysPlan]
_Expirings = list[Expiring]
_Kinds = list[Kind]
_KindLabels = list[KindLabel]
_Subs = list[Sub]


class Subscription:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx: Final = ctx
        self._letters: Final[list[Letter]] = []      # письма с кодом, на которых снятие отказало (`_mail`)

    def _admin_acts(self) -> bool:
        """Действует администратор — или свой процесс (такт, модуль агента): актора нет."""
        if self._ctx.actor() is None:
            return True
        return "admin" in self._ctx.access.whoami().roles

    # ── чтение ───────────────────────────────────────────────────────────────
    # «администратор ли» — только когда ответ от него зависит (идёт приостановка администратора): спрашивать
    # модуль прав на каждое чтение подписки — лишний ход за каждым экраном
    def get(self, profile: ProfileId) -> Sub:
        return _view.get(self._ctx, profile, self._admin_acts)

    def owner_terms(self, profile: ProfileId) -> OwnerTerms:
        return _view.owner_terms(self._ctx, profile, self._admin_acts)

    def list(self, profiles: ProfileSet | None = None) -> _Subs:
        return _view.many(self._ctx, profiles)

    def expiring(self) -> _Expirings:
        return _expiry.expiring(self._ctx)

    def days_plan(self, profiles: ProfileSet, days: Days) -> _DaysPlans:
        with self._ctx.store.snapshot():
            return _days.plan(self._ctx, profiles, days)

    def credit_for(self, profile: ProfileId | None, kind: Kind) -> Credit:
        return _view.credit_for(self._ctx, profile, kind)

    def extend_kinds(self, profile: ProfileId) -> _Kinds:
        return _view.extend_kinds(self._ctx, profile)

    def kinds(self) -> _KindLabels:
        return _view.kind_labels(self._ctx)

    def rules(self) -> Rules:
        return _view.rules(self._ctx)

    def code_live(self) -> bool:
        return self._ctx.store.code_live()

    # ── администратор ────────────────────────────────────────────────────────
    def extend(self, profile: ProfileId, kind: Kind, keep_remainder: bool, notify: bool = True) -> Extended:
        return _period.extend(self._ctx, profile, kind, keep_remainder, notify)

    def dates_put(self, profile: ProfileId, start: Moment, end: Moment | None, notify: bool = True) -> DatesSet:
        return _period.dates_put(self._ctx, profile, start, end, notify)

    def days_add(self, profiles: ProfileSet, days: Days) -> DaysAdded:
        return _days.add(self._ctx, profiles, days)

    # ── владелец ─────────────────────────────────────────────────────────────
    def grace_take(self, profile: ProfileId) -> GraceTaken:
        return _period.grace_take(self._ctx, profile, by_admin=self._ctx.actor() is not None and self._admin_acts())

    def pause(self, profile: ProfileId, days: Days | None = None) -> Paused:
        return _pause.enter(self._ctx, profile, days)

    def resume_code(self, profile: ProfileId) -> ResumeCode:
        return _pause.issue_code(self._ctx, profile)

    def resume(self, profile: ProfileId, notify: bool = True) -> Resumed:
        return _pause.resume(self._ctx, profile, notify, owner_only=not self._admin_acts())

    # ── для модулей агента ───────────────────────────────────────────────────
    def start(self, profile: ProfileId, kind: Kind | None) -> Extended:
        return _period.start(self._ctx, profile, kind)

    def pause_admin(self, profile: ProfileId, days: AdminDays) -> int:
        return _pause.enter_admin(self._ctx, profile, days)

    def resume_admin(self, profile: ProfileId) -> Resumed | None:
        return _pause.resume_admin(self._ctx, profile)

    def resume_by_code(self, code: ResumeCode) -> Resumed | None:
        return _pause.by_code(self._ctx, code)

    def recheck(self, profiles: ProfileSet) -> None:
        _expiry.tick(self._ctx, True, profiles)

    # ── закрытое: исполнения портов нижних и такты ───────────────────────────
    def _profile_leaving(self, profile: ProfileId, why: Leaving) -> None:
        """Профиль уходит: срок — снимком в историю, приостановка и отсрочка — в историю, строки прочь."""
        ctx = self._ctx
        at = _period.time(ctx).moment()
        with ctx.store.tx():
            if ctx.store.state(profile) is not None:
                ctx.store.sub_archive(profile, why, at)
            ctx.store.pause_archive(profile, why, at)
            ctx.store.grace_archive(profile, why, at)
            ctx.store.sub_drop(profile)

    def _admin_paused(self, profile: ProfileId) -> bool:
        """Идёт приостановка администратора. Своего снимка нет: зовётся из снимка или транзакции
        блокировок на том же соединении — вложенный снимок был бы тем же."""
        st = self._ctx.store.state(profile)
        return st is not None and st.paused and st.pause_mode in ("admin_fixed", "admin_open")

    def _expiry_tick(self) -> None:
        """Такт сроков: истечения и пороги, затем приостановки с вышедшим сроком."""
        _expiry.tick(self._ctx, False)
        _pause.tick(self._ctx)

    def _mail_tick(self) -> None:
        """Такт писем с кодом выхода: пока есть приостановка с кодом и выход письмом включён — тема
        непрочитанного письма — код → снятие приостановки → принятому — ответ. Ящик не прочитан (отказ
        `notify.mail`) — приостановки целы, письма ждут следующего такта; ответ на письмо не ушёл —
        приостановка всё равно снята; сбой ответа на одно письмо разбор прочих не обрывает."""
        _mail.tick(self._ctx, self.code_live, self.resume_by_code, self._letters)


__all__ = ["Subscription"]
