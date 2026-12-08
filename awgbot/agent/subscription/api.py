"""api.py — договор модуля subscription.

Истёкшая подписка и приостановка закрывают доступ причинами `expiry` и `paused` на профиле и
всех его устройствах (модуль блокировок); продление и выход из приостановки снимают их — и
только их. Дни отсрочки, пороги предупреждений и размеры счёта приостановки — настройки агента.

Нижним модулям модуль отвечает исполнением их порта (`subscription/serves.py`): `users.Dependents`
(`profile_leaving` — срок, отсрочка, приостановка в историю и прочь).
"""
from __future__ import annotations

import builtins  # в классе `Api` имя `list` занято операцией: встроенный тип — `builtins.list`
from typing import Final, Protocol

from awgbot.agent.access.model import ADMINS, CHAT, HANDS, USERS, ProfileId, internal, rule
from awgbot.agent.subscription.model import (AdminDays, Credit, DatesSet, Days, DaysAdded, DaysPlan, Expiring,
                                             Extended, GraceTaken, Kind, KindLabel, OwnerTerms, Paused, ResumeCode,
                                             Resumed, Rules, Sub)
from awgbot.agent.users.model import ProfileSet
from awgbot.proto.ops import act, read
from awgbot.proto.types import Moment


class Api(Protocol):
    # ── чтение ───────────────────────────────────────────────────────────────
    @read
    @rule(HANDS, owning="self", arg="profile")
    def get(self, profile: ProfileId) -> Sub:
        """Подписка профиля (своего или своего профиля-держателя); нет его — `failed{no_profile}`.
        Мгновенная; считает на лету (`status`, `left_s`, `can_pause`, `pause.frozen_s`), ничего не
        пишет. Карточке приостановленного профиля — замороженный остаток `pause.frozen_s`; можно ли
        продлить и на какие сроки — `extend_kinds`. Не администратору приостановка администратора,
        скрытая показом причин (`blocks.Closure.shown` без `paused`), не отдаётся: `pause` пусто,
        `end` — настоящий конец (`end_shown`)."""

    @read
    @rule(HANDS, owning="donor", arg="profile")
    def owner_terms(self, profile: ProfileId) -> OwnerTerms:
        """Подписка глазами держателя — профилю владельца переданного ему устройства (и своему):
        статус, конец, вид идущей приостановки. Нет профиля — `failed{no_profile}`. Мгновенная. Не
        администратору скрытая приостановка администратора не отдаётся (как в `get`): `pause` пусто,
        `end` — настоящий конец."""

    @read
    @rule(ADMINS)
    def list(self, profiles: ProfileSet | None = None) -> builtins.list[Sub]:
        """Подписки набора профилей (`None` — всех владельцев, без служебного) одним чтением, в
        порядке списка администратора. Несуществующие номера пропускаются."""

    @read
    @rule(ADMINS)
    def expiring(self) -> builtins.list[Expiring]:
        """Живые подписки с конечным сроком, которым осталось мало (порог — по длине периода),
        ближайшие первыми. Перечень панели, не пороги предупреждений."""

    @read
    @rule(ADMINS)
    def days_plan(self, profiles: ProfileSet, days: Days) -> builtins.list[DaysPlan]:
        """Что даст продление на `days` дней каждому — без записи; порядок — по имени профиля."""

    @read
    @rule(ADMINS)
    def credit_for(self, profile: ProfileId | None, kind: Kind) -> Credit:
        """Счёт приостановки после оплаты периода `kind`; `None` — профиля ещё нет."""

    @read
    @rule(ADMINS)
    def extend_kinds(self, profile: ProfileId) -> builtins.list[Kind]:
        """Какие виды периода продление даст сейчас — в порядке настроек: без `never`, без видов
        не длиннее долга отсрочки; подписке без срока
        — никакие. Идущая приостановка (любая, открытая администратором тоже) перечень не сужает:
        пусто — кнопок сроков нет. Нет профиля — `failed{no_profile}`."""

    @read
    @rule(ADMINS)
    def kinds(self) -> builtins.list[KindLabel]:
        """Виды периода установки (порядок — `subscription.period_choices`) с подписями из
        настроек — экрану создания профиля и продления."""

    @read
    @rule(HANDS)
    def rules(self) -> Rules:
        """Правила приостановки и отсрочки установки (значения своих настроек) — словам экранов."""

    @read
    @internal
    def code_live(self) -> bool:
        """Есть ли приостановка с кодом выхода — пока нет, почту опрашивать незачем."""

    # ── администратор ────────────────────────────────────────────────────────
    @act
    @rule(ADMINS, arg="profile", via=CHAT, target="profile")
    def extend(self, profile: ProfileId, kind: Kind, keep_remainder: bool, notify: bool = True) -> Extended:
        """Закрыть текущий период и начать новый от «сейчас» (с `keep_remainder` остаток
        прибавляется, долг отсрочки вычитается). До любых изменений: вида нет в настройках —
        `failed{kind}`; без срока — `failed{unlimited}`; вид `never` — `failed{forever}`; вид не
        длиннее долга — `failed{debt}` с `Debt`. Запись периода, сброс счётчиков периода
        (`traffic.period_reset`) и снятие `expiry` — одна транзакция.

        Идущая приостановка — любая, открытая администратором тоже — продлению не мешает и не
        снимается: продление сдвигает её замороженный конец (`Pause`), снятие потом прибавит к нему
        её дни по факту, как всегда. Счёт — будто в момент продления `T` приостановку сняли и тут
        же вернули с тем же началом и видом: `a` — её дни по факту на `T` (как их посчитал бы
        `resume`, у взятых дней — не больше взятого); `F` — замороженный конец; конец «если снять
        сейчас» `E = F + a`; новый конец `E'` — по общему правилу от `T` с остатком `E − T`;
        записывается замороженный конец `F' = E' − a` (у приостановки владельца и срочной — в
        конец `F'` плюс взятые дни, у открытой — в сохранённый конец; дни — календарные, в поясе
        показа). Поэтому «продлить, потом снять» и «снять, потом продлить» в один момент дают один
        конец. Счёт приостановки начисляется по счёту «как после снятия» (неиспользованные взятые
        дни приостановки владельца вернулись), затем она снова держит свои неиспользованные дни.
        Дни приостановки до `T` относятся к закрываемому периоду (снимок эпизода — в историю,
        причина `new_period`); израсходованное в новом периоде считается от `T`. Причина `paused`
        остаётся.

        События: владельцу `evt_subscription_extended` — если `notify` и это не профиль
        администратора; держателям — `evt_subscription_extended`, если доступ вернулся (снята
        `expiry` и устройство открыто совсем; на идущей приостановке — не вернулся). Ответ `end` —
        конец, каким его покажет карточка (`Sub.end_shown`)."""

    @act
    @rule(ADMINS, arg="profile", via=CHAT, target="profile")
    def dates_put(self, profile: ProfileId, start: Moment, end: Moment | None, notify: bool = True) -> DatesSet:
        """Записать даты периода как есть: вид периода и приостановка не трогаются; статус — по
        `end` относительно «сейчас»; при его смене `expiry` ставится или снимается. Моменты с любым
        смещением приводятся к поясу хранения (ответ — приведённые): тот же момент в другом поясе —
        не правка, владельцу о ней не говорится. При открытой
        приостановке администратора правится сохранённый конец. Держателям — о смене доступа;
        владельцу (если `notify`) — о смене статуса, а если статус не менялся —
        `evt_subscription_period_changed`."""

    @act
    @rule(ADMINS, via=CHAT)
    def days_add(self, profiles: ProfileSet, days: Days) -> DaysAdded:
        """Сдвинуть конец периода на `days` дней каждому — одной транзакцией, по плану `days_plan`,
        правкой дат каждого (`dates_put`: истёкшему — от «сейчас», статус и `expiry` — по новому
        концу, открытой приостановке администратора — сохранённый конец). Однократность — ключом
        идемпотентности вызова: повтор под тем же ключом получает прежний исход и дней не добавляет;
        новый вызов — новое начисление. Владельцам не говорится (это слово объявления), держателям —
        о вернувшемся доступе."""

    # ── владелец ─────────────────────────────────────────────────────────────
    @act
    @rule(USERS, owning="profile", arg="profile", via=CHAT, target="profile")
    def grace_take(self, profile: ProfileId) -> GraceTaken:
        """Отсрочка: владелец годовой подписки раз за период сдвигает конец на число дней из
        настроек; долг — все взятые дни, как бы ни прошёл остаток, — вычтется из следующего
        периода. Не положена (`Sub.grace.offer_days == 0`) — `failed{no_offer}`. Администратору —
        `evt_subscription_grace_taken` (если включено `notifications.client_events.grace` и взял не
        он сам)."""

    @act
    @rule(USERS, owning="profile", arg="profile", via=CHAT, target="profile")
    def pause(self, profile: ProfileId, days: Days | None = None) -> Paused:
        """Приостановить: `days` дней со счёта (`None` — весь счёт; больше счёта — сколько есть),
        конец сдвигается, `paused` — на профиль и устройства. Нельзя (`Sub.can_pause` ложно:
        уже идёт, счёт пуст, срока нет, подписка истекла) — `failed{no_pause}`.
        Держателям — `evt_subscription_paused`. Кода выхода письмом не заводит — его выпускает
        `resume_code`; до него выйти письмом нечем."""

    @act
    @rule(USERS, owning="profile", arg="profile", via=CHAT, target="profile")
    def resume_code(self, profile: ProfileId) -> ResumeCode:
        """Код выхода из приостановки письмом; прежний гаснет. Идёт не приостановка владельца —
        `failed{not_paused}`. Код живёт, пока идёт эта приостановка: выход любым путём его гасит."""

    @act
    @rule(USERS, owning="profile", arg="profile", via=CHAT, target="profile")
    def resume(self, profile: ProfileId, notify: bool = True) -> Resumed:
        """Снять идущую приостановку: конец пересчитывается по фактической длительности (дни по
        факту — сутками от начала приостановки с округлением вверх, у взятых дней — не больше взятого),
        неиспользованные дни возвращаются на счёт (у приостановки владельца), `paused` снимается.
        Нет приостановки — `failed{not_paused}`. Владелец снимает только свою — иначе
        `denied{admin_pause}`; администратор и модули агента — любую. Держателям, чьё устройство
        открыто совсем, — `evt_subscription_resumed.by_owner | by_admin` (по актору); владельцу о
        снятии администратором — если `notify`."""

    # ── для модулей агента ───────────────────────────────────────────────────
    @act
    @internal
    def start(self, profile: ProfileId, kind: Kind | None) -> Extended:
        """Срок нового профиля от «сейчас» в транзакции вызывающего: `kind` — первый период
        (счёт приостановки — по первой оплате); `None` — без срока (строка не заводится). Вида
        нет в настройках — `failed{kind}`. Никому не говорится."""

    @act
    @internal
    def pause_admin(self, profile: ProfileId, days: AdminDays) -> int:
        """Приостановка при блокировке профиля администратором: `days` > 0 — на срок, `0` —
        открытая; `paused` — на профиль и устройства. Никому не говорит. Ответ — на сколько
        сдвинут конец; уже приостановлена, служебный, без строки срока — 0."""

    @act
    @internal
    def resume_admin(self, profile: ProfileId) -> Resumed | None:
        """Закрыть приостановку администратора — срочную или открытую, — если она идёт (`None` —
        её нет; приостановку владельца не трогает) — в транзакции вызывающего. Держателям — слова
        снятия приостановки по общему правилу (`evt_subscription_resumed.by_admin`, если
        устройство открыто совсем); владельцу — нет: о снятии блокировки ему скажет сценарий."""

    @act
    @internal
    def resume_by_code(self, code: ResumeCode) -> Resumed | None:
        """Снять приостановку владельца кодом из письма; код одноразовый. Кода нет или
        приостановка не владельца — `None`. Владельцу — `evt_subscription_resumed.email_code`,
        держателям — тот же вариант; событие — в транзакции снятия."""

    @act(time="script")
    @internal
    def mail_codes(self) -> int:
        """Такт писем с кодом выхода: пока есть приостановка с кодом (`code_live`) и выход письмом
        включён (`notify.mail.resume_where().enabled`) — `notify.mail.unread_take()` → тема
        письма — код → `resume_by_code` → принятому — `notify.mail.reply`. Ответ — сколько
        приостановок снято; ящик не прочитан (отказ `notify.mail`) — 0 без отказа, приостановки
        целы, письма ждут следующего такта; ответ на письмо не ушёл — приостановка всё равно снята.
        Сбой посреди чтения ящика после первого снятого письма — `notify.mail` отдаёт снятые (они
        уже помечены прочитанными), такт их разбирает; сбой ответа на одно письмо разбор прочих не
        обрывает. Период такта — `email.poll_interval_sec` (`model.MAIL_POLL_S`). Ходит в сеть (почта — модуль
        `notify.mail`, он ниже)."""

    @act
    @internal
    def recheck(self, profiles: ProfileSet) -> None:
        """Сверить статус и причину `expiry` у профилей с их сроками — без слов: вышедший срок живой
        подписки — переход в «истекла»; затем причина `expiry` на профиле и его устройствах — ровно
        по статусу (истёкшей — ставится, прочим — снимается), какой бы она ни была до сверки. Пороги
        «скоро истечёт», пересечённые к этому моменту, помечаются сказанными молча. Вызывающего нет;
        назначение — переналожение после восстановления."""

    @act
    @internal
    def expiry_tick(self, quiet: bool = False) -> builtins.list[ProfileId]:
        """Такт сроков: истёкшим — статус и `expiry` на профиль и устройства; подходящим к концу
        — предупреждение раз на порог (месячной — без дальних; пропущено несколько — говорится о
        самом строгом). Поле `label` — подпись порога из настроек, только если такт пришёл ровно на
        порог; порог проспан (осталось меньше) — пусто: слова по остатку `left` строит показ. Ответ
        — истёкшие этим тактом. `quiet` — без слов (база из копии) и со сверкой причины `expiry` по
        статусу, как у `recheck`."""

    @act
    @internal
    def pause_tick(self) -> builtins.list[ProfileId]:
        """Такт приостановок: срочные с вышедшим сроком снимаются
        (`evt_subscription_resumed.auto`); открытую снимает только администратор."""


_ALL: Final = frozenset({"get", "owner_terms", "list", "expiring", "days_plan", "credit_for", "extend_kinds", "kinds",
                         "rules", "code_live", "extend", "dates_put", "days_add", "grace_take", "pause",
                         "resume_code", "resume", "start", "pause_admin", "resume_admin", "resume_by_code", "mail_codes",
                         "recheck", "expiry_tick", "pause_tick"})
SERVED: Final = {"server": _ALL, "gateway": frozenset()}

__all__ = ["Api", "SERVED"]
