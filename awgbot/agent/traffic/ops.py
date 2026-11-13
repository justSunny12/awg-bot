"""ops.py — исполнение договора модуля traffic.

Модуль считает и решает; что ему нужно от хоста и соседей, приходит портами
от сборки: пиры ядра и таблица учёта трафика через шлюзы (`Host`), устройства
(`Devices`), окно переезда (`Migration`), линки шлюзов (`Links`), профили
(`Profiles`), причины блокировки (`Blocks`), журнал пары (`Journal` хранилища),
настройки (`Conf`). Соседи ещё не переехали — порт исполняет прежний слой;
переедут — порт заменит их договор строкой сборки.

Отказ хоста при чтении — не «нет»: дамп интерфейса не прочитан — его пиры
ждут следующего такта; таблица учёта не прочитана — базы её дельт не трогаются.

О словах такта пределов, месячного сброса и правки предела профиля модуль говорит
людям сам (`_say`) — событиями после записи; кому из людей сказать, отвечает порт
`People` сборки.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Final, Mapping, Protocol

from awgbot.agent.access.model import DeviceId, ProfileId
from awgbot.agent.blocks.model import Reason
from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Emitter
from awgbot.agent.traffic import _bonus, _limits, _poll, _reset, _rf, _say
from awgbot.agent.traffic.model import (BONUS, NO_DEVICE, NO_PROFILE, Bonus, BonusText, DeviceUsage, Flow, LimitSet,
                                        LimitsReport, Online, PollReport, ProfileMonth, ResetReport, RfOf, RfShown,
                                        Total, Usage, Ym)
from awgbot.agent.traffic.store import Counters, Journal, Store
from awgbot.agent.users.api import People
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Bytes, Moment


# ── порты ────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Peer:
    """Пир ядра одним дампом: счётчики туннеля, рукопожатие (unix), зонд ли он
    кворума резерва (зонд — не устройство: в онлайн не идёт)."""
    public_key: str
    rx: int
    tx: int
    last_handshake: int | None
    probe: bool


class RfState(Protocol):
    """Снимок таблицы учёта трафика через шлюзы: поколение таблицы и счётчики по именам."""

    @property
    def handle(self) -> int: ...

    @property
    def counters(self) -> Mapping[str, int]: ...


class Host(Protocol):
    def peers(self) -> list[Peer]:
        """Пиры всех интерфейсов устройств; интерфейс, который не прочитался, пропущен."""

    def rf_read(self) -> tuple[RfState | None, str]:
        """(снимок, отказ). Снимка нет без отказа — таблицы в ядре нет."""

    def rf_sync(self, state: RfState | None, links: list[str], devices: list[tuple[int, str]],
                pair_peer4: str) -> str:
        """Привести таблицу учёта к составу; ответ — отказ, пусто — поставлено."""

    def rf_names(self, device: int) -> tuple[str, str]:
        """Имена счётчиков устройства в таблице учёта: (↑, ↓)."""

    def boot_id(self) -> str:
        """Номер загрузки хоста: другой после перезагрузки; пусто — не прочитан."""


@dataclass(frozen=True)
class Dev:
    """Устройство глазами трафика. `holder` — держатель, которому есть кому
    сказать; `last_handshake` — unix."""
    device: DeviceId
    profile: ProfileId
    public_key: str
    twin_of: DeviceId | None
    gateway: bool
    holder: ProfileId | None
    last_handshake: int | None


class Devices(Protocol):
    def all(self) -> list[Dev]:
        """Все записи: двойники переезда и устройства в слотах шлюзов тоже."""

    def of_profile(self, profile: ProfileId, all_rows: bool) -> list[Dev]:
        """Устройства владельца в порядке его списка; `all_rows` — обе записи
        пары переезда, иначе — та, что видна человеку."""

    def pair(self, device: DeviceId) -> list[Dev]:
        """Устройство и его двойник переезда — [само, второе]; нет его — пусто."""

    def rf_devices(self) -> list[tuple[int, str]]:
        """(номер, адрес) всех записей, кроме устройств в слотах шлюзов и их двойников."""

    def handshakes_put(self, rows: list[tuple[int, int]]) -> None:
        """Отметки связи [(устройство, unix)]."""


class Migration(Protocol):
    def running(self) -> bool:
        """Идёт переезд на новый интерфейс."""

    def first_handshake(self, device: DeviceId, value: int) -> bool:
        """Записать первую отметку связи двойника; `True` — только тому, кто записал
        (за ней следит и частый такт переезда — поздравить должен один)."""


class Links(Protocol):
    def rf_links(self) -> list[str]:
        """Линки, трафик через которые — трафик через шлюзы; пусто — учёта нет."""

    def pair_peer4(self) -> str:
        """Адрес второго сервера в линке пары; пусто — пары нет."""

    def rf_on(self) -> bool:
        """Доступ через шлюзы развёрнут и включён."""


@dataclass(frozen=True)
class Prof:
    profile: ProfileId
    active: bool                                         # приглашение принято
    admin: bool                                          # профиль администратора установки


class Profiles(Protocol):
    def get(self, profile: ProfileId) -> Prof | None: ...

    def owners(self) -> list[Prof]:
        """Профили-владельцы без служебного, в порядке списка администратора."""


class Blocks(Protocol):
    """Следствия трафика — у модуля блокировок (`blocks.api.device_put`, `profile_put`)."""

    def device_put(self, device: DeviceId, reason: Reason, on: bool) -> bool: ...

    def profile_put(self, profile: ProfileId, reason: Reason, on: bool) -> bool: ...


@dataclass(frozen=True)
class Conf:
    """Настройки модуля на момент вызова."""
    warn_percent: int                                    # порог предупреждения, % предела
    bonus: object                                        # запись добавки как в настройке
    tell_bonus: bool                                     # администратору — о выданной добавке
    tell_over: bool                                      # администратору — об исчерпании предела профиля
    online_seconds: int                                  # рукопожатие свежее — устройство на связи


@dataclass(frozen=True)
class Ports:
    host: Host
    devices: Devices
    migration: Migration
    links: Links
    profiles: Profiles
    blocks: Blocks
    journal: Journal
    conf: Callable[[], Conf]


# ── исполнение ───────────────────────────────────────────────────────────────

def failed(why: str) -> ApiError:
    return ApiError("failed", {"why": why})


def _flow(rx: int, tx: int) -> Flow:
    return Flow(rx=Bytes(rx), tx=Bytes(tx))


class Traffic:
    def __init__(self, kernel: Kernel, *, clock: Clock, ports: Ports, events: Emitter | None = None,
                 people: People | None = None) -> None:
        """`events` и `people` — куда и кому говорить; сборка без них людям не говорит."""
        self._store: Final = Store(kernel, ports.journal)
        self._clock: Final = clock
        self._p: Final = ports
        self._say: Final = _say.Say(self._store, events, people)
        self._people: Final = people

    # ── чтение ───────────────────────────────────────────────────────────────
    def month(self, profile: ProfileId) -> Usage:
        with self._store.snapshot():
            quota = self._store.quota(profile)
            if self._p.profiles.get(profile) is None or quota is None:
                raise failed(NO_PROFILE)
            c = self._own_counters(profile)
        return Usage(profile=profile, limit=Bytes(quota.limit), bonus=Bytes(quota.bonus), bonus_granted=quota.granted,
                     month=_flow(sum(x.rx_month for x in c), sum(x.tx_month for x in c)),
                     period=_flow(sum(x.rx_period for x in c), sum(x.tx_period for x in c)),
                     rf_month=_flow(sum(x.rf_rx for x in c), sum(x.rf_tx for x in c)))

    def _own_counters(self, profile: ProfileId) -> list[Counters]:
        """Счётчики всех записей устройств профиля (обе записи пары переезда), кроме слотов шлюзов."""
        return list(self._store.counters(d.device for d in self._p.devices.of_profile(profile, True)
                                         if not d.gateway).values())

    def months(self) -> list[ProfileMonth]:
        out: list[ProfileMonth] = []
        with self._store.snapshot():
            # список владельцев — по имени; профиль администратора — первым (сортировка устойчива)
            for p in sorted(self._p.profiles.owners(), key=lambda p: not p.admin):
                c = self._own_counters(p.profile)
                out.append(ProfileMonth(profile=p.profile,
                                        month=_flow(sum(x.rx_month for x in c), sum(x.tx_month for x in c)),
                                        rf_month=_flow(sum(x.rf_rx for x in c), sum(x.rf_tx for x in c))))
        return out

    def online(self) -> list[Online]:
        limit = self._p.conf().online_seconds
        with self._store.snapshot():
            polled = self._store.state_get("online_polled_at") or ""
            devs = self._p.devices.all()
        now = self._clock.now().timestamp()
        # «на связи» — на момент опроса, а не «сейчас»: рукопожатия в базе свежее опроса не бывают,
        # и сравнение с часами гасило бы тех, кто был на связи в момент опроса, с каждой минутой
        # после него — счётчик на главной и список по ссылке расходились бы
        ref = int(polled) if polled.isdigit() and 0 <= now - int(polled) <= limit else now
        return [Online(device=d.device, profile=d.profile, last_handshake=self._unix(d.last_handshake),
                       online=_poll.on_air(d.last_handshake, now, limit))
                for d in devs if d.last_handshake and _poll.on_air(d.last_handshake, ref, limit)]

    def of_device(self, device: DeviceId) -> DeviceUsage:
        with self._store.snapshot():
            pair = self._p.devices.pair(device)
            if not pair:
                raise failed(NO_DEVICE)
            rows = self._store.counters(d.device for d in pair)
        return self._usage(pair, rows, *self._air())

    def owner_limit(self, device: DeviceId) -> Bytes:
        with self._store.snapshot():
            pair = self._p.devices.pair(device)
            if not pair:
                raise failed(NO_DEVICE)
            quota = self._store.quota(pair[0].profile)
        return Bytes(quota.limit if quota is not None else 0)

    def of_devices(self, profile: ProfileId) -> list[DeviceUsage]:
        with self._store.snapshot():
            pairs = [self._p.devices.pair(d.device) for d in self._p.devices.of_profile(profile, False)]
            rows = self._store.counters(d.device for pair in pairs for d in pair)
        at, limit = self._air()
        return [self._usage(pair, rows, at, limit) for pair in pairs if pair]

    def _air(self) -> tuple[float, int]:
        """(момент, порог) для «на связи» у устройства: по часам на момент чтения — значок и
        «в сети» на карточке говорят о «сейчас»; порог — настройка на момент вызова."""
        return self._clock.now().timestamp(), self._p.conf().online_seconds

    def _usage(self, pair: list[Dev], rows: dict[int, Counters], at: float, limit: int) -> DeviceUsage:
        """Устройство суммой по паре переезда; предел — его (у пары он один); на связи —
        по самому свежему рукопожатию пары."""
        c = [rows[d.device] for d in pair if d.device in rows]
        own = rows.get(pair[0].device)
        seen = [d.last_handshake for d in pair if d.last_handshake]
        return DeviceUsage(device=pair[0].device, limit=Bytes(own.limit if own else 0),
                           month=_flow(sum(x.rx_month for x in c), sum(x.tx_month for x in c)),
                           period=_flow(sum(x.rx_period for x in c), sum(x.tx_period for x in c)),
                           rf_month=_flow(sum(x.rf_rx for x in c), sum(x.rf_tx for x in c)),
                           last_handshake=self._unix(max(seen)) if seen else None,
                           online=_poll.on_air(max(seen), at, limit) if seen else False)

    def _unix(self, at: int) -> Moment:
        return self._clock.moment(datetime.fromtimestamp(int(at), STORE_TZ))

    def month_total(self) -> Total:
        with self._store.snapshot():
            month, devices = self._store.month_sums(), self._store.rf_sums()
            server = _rf.month_total(self._store)
        return Total(month=_flow(*month), rf_devices=_flow(*devices), rf_server=_flow(*server))

    def rf_by_profile(self) -> list[RfOf]:
        with self._store.snapshot():
            devs = [d for d in self._p.devices.all() if not d.gateway]
            rows = self._store.counters(d.device for d in devs)
        out: dict[int, list[int]] = {}
        for d in devs:
            c = rows.get(d.device)
            if c is not None:
                acc = out.setdefault(d.profile, [0, 0])
                acc[0] += c.rf_rx
                acc[1] += c.rf_tx
        return [RfOf(profile=p, rf_month=_flow(rx, tx)) for p, (rx, tx) in sorted(out.items()) if rx or tx]

    def rf_shown(self) -> RfShown:
        rx, tx = _rf.month_total(self._store)
        enabled = self._p.links.rf_on()
        return RfShown(enabled=enabled, visible=rx + tx > 0 or enabled, error=_rf.error(self._store))

    def bonus(self) -> Bonus:
        return _bonus.current(self._p.conf().bonus)

    def bonus_parse(self, text: BonusText) -> Bonus:
        try:
            return _bonus.parse(text)
        except ValueError:
            raise failed(BONUS) from None

    # ── администратор ────────────────────────────────────────────────────────
    def limit_device_put(self, device: DeviceId, limit: Bytes) -> LimitSet:
        return _limits.device_put(self._store, self._p, self._clock, device, int(limit))

    def limit_profile_put(self, profile: ProfileId, limit: Bytes, notify: bool = False) -> LimitSet:
        before = self._store.quota(profile) if notify else None
        name = str(self._people.ref(profile)["name"]) if notify and self._people is not None else ""
        got = _limits.profile_put(self._store, self._p, self._clock, profile, int(limit))
        if before is not None and before.limit != int(limit):
            self._say.terms(profile, name, before.limit, int(limit))
        return got

    # ── для модулей агента ───────────────────────────────────────────────────
    def period_reset(self, profile: ProfileId) -> None:
        with self._store.tx():
            self._store.period_zero(profile, [d.device for d in self._p.devices.of_profile(profile, True)])

    def poll(self) -> PollReport:
        return _poll.poll(self._store, self._p, self._clock)

    def limits_tick(self) -> LimitsReport:
        got = _limits.tick(self._store, self._p, self._clock)
        self._say.limits(got.tell, self._p.conf().bonus)
        return got

    def month_reset(self, month: Ym) -> ResetReport | None:
        got = _reset.run(self._store, self._p, self._clock, month, force=False)
        if got is not None:
            self._say.reset(got.tell)
        return got

    def month_reset_direct(self, month: Ym) -> ResetReport | None:
        """Вне договора: прямой сброс прежнего слоя — без сверки с отметкой сброшенного
        месяца (с провода его нет)."""
        got = _reset.run(self._store, self._p, self._clock, month, force=True)
        if got is not None:
            self._say.reset(got.tell)
        return got
