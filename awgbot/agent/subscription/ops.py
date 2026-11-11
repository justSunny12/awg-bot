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
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Final, Iterable, Protocol

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.blocks.model import Reason
from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.subscription import _credit, _expiry, _pause, _period
from awgbot.agent.subscription.model import (NO_PROFILE, AdminDays, Credit, DatesSet, Days, DaysAdded, DaysPlan,
                                             Expiring, ExpiryReport, Extended, Kind, Pause, PauseMode, Paused,
                                             ResumeCode, Resumed, Sub)
from awgbot.agent.subscription.model import Profiles as ProfileList
from awgbot.agent.subscription._period import failed
from awgbot.agent.subscription.store import Store
from awgbot.proto.types import Moment


def call_actor() -> str | None:
    """Актор вызова диспетчера; вне вызова (свой процесс) — никого."""
    from awgbot.proto.dispatch import current_call      # диспетчер тянет транспорт — модулю он нужен только здесь
    try:
        return current_call().actor
    except RuntimeError:
        return None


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
                 who: Callable[[], Iterable[str]] = lambda: ()) -> None:
        """`clock` — с календарным сдвигом периода от сборки; `actor` — кто
        действует в текущем вызове (`None` — свой процесс: прежний слой, такт,
        модули агента); `who` — роли этого актора."""
        self.store: Final = Store(kernel)
        self.clock: Final = clock
        self.ports: Final = ports
        self.actor: Final = actor
        self.who: Final = who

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

    # ── администратор ────────────────────────────────────────────────────────
    def start(self, profile: ProfileId, kind: Kind) -> Extended:
        return _period.start(self, profile, kind)

    def extend(self, profile: ProfileId, kind: Kind, keep_remainder: bool) -> Extended:
        return _period.extend(self, profile, kind, keep_remainder)

    def dates_put(self, profile: ProfileId, start: Moment, end: Moment | None) -> DatesSet:
        return _period.dates_put(self, profile, start, end)

    def days_add(self, profiles: ProfileList, days: Days) -> DaysAdded:
        return _period.days_add(self, profiles, days)

    # ── владелец ─────────────────────────────────────────────────────────────
    def grace_take(self, profile: ProfileId) -> Moment:
        return _period.grace_take(self, profile)

    def pause(self, profile: ProfileId, days: Days | None = None) -> Paused:
        return _pause.enter(self, profile, days)

    def resume(self, profile: ProfileId) -> Resumed:
        return _pause.resume(self, profile)

    # ── для модулей агента ───────────────────────────────────────────────────
    def pause_admin(self, profile: ProfileId, days: AdminDays) -> int:
        return _pause.enter_admin(self, profile, days)

    def resume_by_code(self, code: ResumeCode) -> Resumed | None:
        return _pause.by_code(self, code)

    def code_live(self) -> bool:
        return self.store.code_live()

    def expiry_tick(self) -> ExpiryReport:
        return _expiry.tick(self)

    def pause_tick(self) -> list[Resumed]:
        return _pause.tick(self)

    # ── вне договора: прежнему слою, пока его места не перешли ──────────────
    def leave(self, profile: ProfileId, *, auto: bool) -> Resumed | None:
        """Снять идущую приостановку; `auto` — по сроку (как такт). Приостановки нет — `None`."""
        return _pause.leave(self, profile, auto=auto)
