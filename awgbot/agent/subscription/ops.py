"""ops.py — исполнение договора модуля subscription и порты к соседям.

Модуль пишет только свои таблицы (срок, отсрочка, приостановка, их истории).
Что ему нужно от соседей, приходит портами от сборки:
- `Profiles` — какие профили есть, служебный ли, принят ли код, стоит ли на
  профиле причина `paused`;
- `Devices` — устройства профиля с держателем и причинами;
- `Blocks` — поставить и снять причину на профиле и устройстве (с двойником
  переезда; закрыть доступ в ядре — дело модуля блокировок);
- `Traffic` — обнулить периодный трафик при продлении;
- `Codes` — код выхода из приостановки письмом.
Порты `Profiles`, `Devices`, `Blocks` уже́ договоров модулей profiles, devices,
blocks: модуль переехал — порт меняется на его договор строкой сборки.

Замки — как у действий, которые модуль сменил: «прочитал — решил — записал»
идёт под замком записи с первой строки (вход и выход из приостановки,
приостановка администратора, такт сроков); причины на устройствах приостановка
ставит и снимает после записи своей строки, отдельно от неё.

Настройки (виды периодов, пороги, дни отсрочки и счёта) модуль берёт у сборки
функцией при каждом вызове: правка настройки действует без перезапуска.

О фактах действия («кому и о чём», `tell` ответа) модуль говорит сам — событиями в
очередь сборки после записи (`_say`); кому из людей сказать, отвечает порт `People`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Final, Iterable, Protocol

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.blocks.model import Reason
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.actor import call_actor
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.subscription import _credit, _expiry, _pause, _period, _say
from awgbot.agent.subscription.model import (NO_PROFILE, AdminDays, By, Credit, DatesSet, Days, DaysAdded, DaysPlan,
                                             Expiring, ExpiryReport, Extended, Kind, Pause, PauseMode, Paused,
                                             ResumeCode, Resumed, Sub, Tell)
from awgbot.agent.subscription.model import Profiles as ProfileList
from awgbot.agent.subscription._period import failed
from awgbot.agent.subscription.store import Store
from awgbot.agent.users.api import People
from awgbot.proto.types import Moment




# ── порты ────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Facts:
    """Что модуль профилей говорит о профиле."""
    profile: ProfileId
    name: str
    service: bool                       # служебный «устройства без пользователя»
    active: bool                        # код приглашения принят
    paused: bool                        # на профиле стоит причина `paused`


@dataclass(frozen=True)
class Dev:
    """Устройство профиля глазами модуля устройств."""
    device: DeviceId
    holder: ProfileId | None            # кому передано; `None` — своё
    traffic: bool                       # закрыто ещё и по трафику
    blocked: bool                       # есть хоть одна причина


class Profiles(Protocol):
    def facts(self, profile: ProfileId) -> Facts | None:
        """Профиль; нет его — `None`."""

    def owners(self) -> list[Facts]:
        """Профили-владельцы без служебного — в порядке имени (так такты обходят их и говорят о них)."""


class Devices(Protocol):
    def of(self, profile: ProfileId) -> list[Dev]:
        """Устройства профиля — по одному на устройство (пара переезда — одним)."""

    def get(self, device: DeviceId) -> Dev | None:
        ...


class Blocks(Protocol):
    def profile_put(self, profile: ProfileId, reason: Reason, on: bool) -> object:
        """Причина на профиле; снята последняя — эпизод блокировки уходит в историю."""

    def profile_mark(self, profile: ProfileId, reason: Reason, on: bool) -> None:
        """Причина на профиле одним битом, без эпизода блокировки — так её
        ставит и снимает приостановка, внутри своей записи."""

    def device_put(self, device: DeviceId, reason: Reason, on: bool) -> object:
        """Причина на устройстве и его паре переезда; устройство шлюза причин не получает."""


class Traffic(Protocol):
    def period_reset(self, profile: ProfileId) -> None:
        ...


class Codes(Protocol):
    def new(self) -> str:
        """Код выхода из приостановки письмом."""


@dataclass(frozen=True)
class Conf:
    """Настройки модуля на момент вызова."""
    kinds: tuple[str, ...]              # виды периода установки
    thresholds: tuple[int, ...]         # пороги предупреждения об истечении, минут до конца
    grace_days: int                     # на сколько дней сдвигает конец отсрочка
    pause_year_days: int                # дней приостановки за годовой период
    pause_month_days: int               # дней приостановки за своевременный месяц


@dataclass(frozen=True)
class Ports:
    profiles: Profiles
    devices: Devices
    blocks: Blocks
    traffic: Traffic
    codes: Codes
    conf: Callable[[], Conf]


_KINDS: Final[dict[str, Kind]] = {"day": "day", "week": "week", "month": "month", "year": "year", "never": "never"}


# ── исполнение ───────────────────────────────────────────────────────────────

class Subscription:
    def __init__(self, kernel: Kernel, *, clock: Clock, ports: Ports,
                 actor: Callable[[], str | None] = call_actor,
                 who: Callable[[], Iterable[str]] = lambda: (),
                 events: Emitter | None = None, people: People | None = None) -> None:
        """`clock` — с календарным сдвигом периода от сборки; `actor` — кто
        действует в текущем вызове (`None` — свой процесс: прежний слой, такт,
        модули агента); `who` — роли этого актора. `events` и `people` — куда и кому
        говорить о фактах действий; сборка без них людям не говорит."""
        self.store: Final = Store(kernel)
        self.clock: Final = clock
        self.ports: Final = ports
        self.actor: Final = actor
        self.who: Final = who
        self.events: Final = events
        self.people: Final = people

    def conf(self) -> Conf:
        return self.ports.conf()

    # ── чтение ───────────────────────────────────────────────────────────────
    def get(self, profile: ProfileId) -> Sub:
        st = self.store.state(profile)
        if st is None:
            raise failed(NO_PROFILE)
        pause = None
        if st.paused and st.pause_since:
            mode: PauseMode = "admin_fixed" if st.pause_mode == "admin_fixed" else (
                "admin_open" if st.pause_mode == "admin_open" else "user")
            pause = Pause(mode=mode, since=Moment(st.pause_since), reserved_days=max(0, st.pause_reserved),
                          saved_end=Moment(st.pause_saved_end) if st.pause_saved_end else None)
        return Sub(profile=profile, kind=_KINDS.get(st.kind or ""), start=Moment(st.start) if st.start else None,
                   end=Moment(st.end) if st.end else None, status="expired" if st.status == "expired" else "active",
                   grace_used=st.grace_used, grace_debt_s=max(0, st.grace_cut), pause=pause,
                   pause_balance=max(0, st.pause_balance), pause_used=max(0, st.pause_used))

    def remaining(self, profile: ProfileId) -> int:
        return _period.remaining(self, profile)

    def pause_available(self, profile: ProfileId) -> int:
        return _credit.available(self.store.state(profile))

    def warned(self, profile: ProfileId) -> bool:
        st = self.store.state(profile)
        if st is None:
            raise failed(NO_PROFILE)
        return bool(st.notified)

    def expiring(self) -> list[Expiring]:
        return _expiry.expiring(self)

    def days_plan(self, profiles: ProfileList, days: Days) -> list[DaysPlan]:
        return _period.days_plan(self, profiles, days)

    def credit_for(self, profile: ProfileId | None, kind: Kind) -> Credit:
        state = None
        if profile is not None:
            state = self.store.state(profile)
            if state is None:
                raise failed(NO_PROFILE)
        return _credit.credit(self.conf(), state, kind)

    def extend_kinds(self, profile: ProfileId) -> list[Kind]:
        return [_KINDS[k] for k in _period.extend_kinds(self, profile) if k in _KINDS]

    # ── администратор ────────────────────────────────────────────────────────
    def start(self, profile: ProfileId, kind: Kind) -> Extended:
        return _period.start(self, profile, kind)

    def extend(self, profile: ProfileId, kind: Kind, keep_remainder: bool, owner: bool = True) -> Extended:
        got = _period.extend(self, profile, kind, keep_remainder)
        # идущую приостановку продление закрывает: держателям — «снята администратором»
        _say.say(self, got.tell, owner=owner, how="by_admin")
        return got

    def dates_put(self, profile: ProfileId, start: Moment, end: Moment | None, owner: bool = True,
                  changed: bool = False) -> DatesSet:
        got = _period.dates_put(self, profile, start, end)
        _say.say(self, got.tell, owner=owner)
        if changed and owner and not any(t.to == "owner" for t in got.tell):
            _say.period_changed(self, profile, end)
        return got

    def days_add(self, profiles: ProfileList, days: Days) -> DaysAdded:
        got = _period.days_add(self, profiles, days)
        _say.say(self, got.tell)
        return got

    # ── владелец ─────────────────────────────────────────────────────────────
    def grace_take(self, profile: ProfileId) -> Moment:
        return _period.grace_take(self, profile)

    def pause(self, profile: ProfileId, days: Days | None = None) -> Paused:
        got = _pause.enter(self, profile, days)
        _say.say(self, got.tell)
        return got

    def resume(self, profile: ProfileId, by: By | None = None, owner: bool = False, tell: bool = True) -> Resumed:
        if by is None:
            # не назван — по актору: владелец снимает свою, иначе — администратор (и свой процесс)
            by = "owner" if self.actor() is not None and "admin" not in set(self.who()) else "admin"
        got = _pause.resume(self, profile)
        if tell:
            _say.say(self, got.tell, how=f"by_{by}")
            if owner and by == "admin":
                _say.lifted_by_admin(self, profile, got.end)
        return got

    # ── для модулей агента ───────────────────────────────────────────────────
    def pause_admin(self, profile: ProfileId, days: AdminDays) -> int:
        return _pause.enter_admin(self, profile, days)

    def resume_by_code(self, code: ResumeCode, tell: bool = True) -> Resumed | None:
        got = _pause.by_code(self, code)
        if got is not None and tell:
            _say.say(self, got.tell, how="email_code")
        return got

    def code_live(self) -> bool:
        return self.store.code_live()

    def expiry_tick(self, tell: bool = True) -> ExpiryReport:
        got = _expiry.tick(self)
        if tell:
            _say.say(self, got.tell)
        return got

    def pause_tick(self) -> list[Resumed]:
        out = _pause.tick(self)
        for got in out:
            _say.say(self, got.tell, how="auto")
        return out

    # ── для прежнего слоя: не операция договора ──────────────────────────────
    def say(self, tell: list[Tell], how: str = "") -> None:
        """Сказать о фактах, которые вызывающий отложил (`tell=False` у действия): такт
        почты говорит о снятых кодом приостановках только после дочитанного ящика."""
        _say.say(self, tell, how=how)
