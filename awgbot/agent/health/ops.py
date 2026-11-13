"""ops.py — исполнение договора модуля health: здоровье хоста.

Модуль ведёт отметки здоровья в своём состоянии и решает, что сказать
администратору; спрашивает хост и меряет он через порты сборки: живость и
перезапуск службы AWG — `Service`, замер ресурсов — `Meter`, настройки — `Conf`
(читаются при каждом вызове: правка из чата действует сразу).

Текстов модуль не пишет: такт получает намерения (`HealthNote`,
`ResourceNote`), и о каждом модуль выпускает событие очереди администратору
тем же шагом, что ведёт отметку (слова — шаблоны интерфейса). Слово о тревоге
ресурса повторяется каждым замером, пока его не назовут доставленным
(`resource_told` — действие после доставки).

Метку старта модуль только сравнивает и записывает: что делать, когда она
сменилась (переналожить блокировки, фильтр, обвязку), решает тот, кто
спрашивал, по ответу `started_put`. Перезапуск службы AWG по кнопке — с
шагами соседей сразу после него (`Ports.restarted`, `Ports.blocks`): иначе
заблокированные оставались бы открытыми до такта монитора.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Final, Mapping, Protocol

from awgbot.agent.health import _streak
from awgbot.agent.health.model import (Disk, HealthNote, HostStatus, Load, Megs, Metrics, Percent, Resource,
                                       ResourceNote, ResourceWhat, Shown)
from awgbot.agent.health.store import Store
from awgbot.agent.kernel.clock import STORE_TZ, Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.events import Emitter, LogEmitter
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

RESOURCES: Final[tuple[Resource, ...]] = ("cpu", "ram", "disk")


class Refused(Exception):
    """Служба хоста не выполнила просьбу порта; текст — её ответ."""


class Service(Protocol):
    """Служба AWG — порт сборки над службой хоста."""

    def responding(self) -> bool:
        """Интерфейс отвечает. Служба хоста не ответила — порт смотрит на
        интерфейс сам: её молчание — не «служба AWG лежит»."""

    def restart_pending(self) -> bool:
        """Переезд на новый интерфейс ждёт перезапуска процесса: прежний
        интерфейс уже погашен, и проверка по нему — ложная тревога."""

    def restart(self) -> None:
        """Перезапустить службу AWG; отказ — `Refused` с ответом."""


class Meter(Protocol):
    """Замер ресурсов хоста — порт сборки."""

    def collect(self) -> Mapping[str, object]:
        """Снимок: `cpu`, `ram`, `disk` — проценты (`None` — не прочитано), и то,
        что показывают строки панели (свободная и занятая память, диски)."""


@dataclass(frozen=True)
class Conf:
    """Настройки здоровья: тревоги по ресурсам включены, длина серии, пороги
    ресурсов в процентах, сколько минут простоя — повод для тревоги и со звуком
    ли она (выключено — та же тревога по правилам тихих часов)."""
    alerts_on: bool = True
    streak: int = 5
    cpu: int = 80
    ram: int = 80
    disk: int = 80
    down_minutes: int = 5
    down_loud: bool = True

    def threshold(self, resource: Resource) -> int:
        return {"cpu": self.cpu, "ram": self.ram, "disk": self.disk}[resource]


def _nothing() -> object:
    return None


@dataclass(frozen=True)
class Ports:
    """`restarted` — сверить метку старта службы после перезапуска по кнопке (и
    сделать, что положено при её смене); `blocks` — сверить блокировки в ядре
    с базой. Оба — соседи, зовутся после перезапуска в этом порядке; не названы —
    шага нет."""
    service: Service
    metrics: Meter
    conf: Callable[[], Conf]
    restarted: Callable[[], object] = _nothing
    blocks: Callable[[], object] = _nothing


def load(value: object) -> Load | None:
    """Замер процента — в загрузку договора: целым, как его писал прежний текст
    (`{:.0f}`), и в сотых долях для сравнения с порогом; не число — `None`."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    shown: Percent = min(100, max(0, int(f"{value:.0f}")))
    return Load(shown=shown, centi=min(10_000, max(0, int(value * 100))))


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _megs(value: object) -> Megs | None:
    """Память замера в мегабайтах; не число — `None`."""
    got = _number(value)
    return None if got is None else max(0, int(got))


def _disks(value: object) -> list[Disk]:
    """Носители замера — [[занято ГБ, всего ГБ, точка], …] или [{used_gb, total_gb}, …] —
    в десятых долях гигабайта (замер округляет их до десятых); носитель без чисел пропущен,
    как его пропускала строка шапки."""
    out: list[Disk] = []
    for d in value if isinstance(value, list) else []:
        if isinstance(d, dict):
            used, total = _number(d.get("used_gb")), _number(d.get("total_gb"))
        elif isinstance(d, (list, tuple)) and len(d) >= 2:
            used, total = _number(d[0]), _number(d[1])
        else:
            continue
        if used is None or total is None:
            continue
        out.append(Disk(used=max(0, round(used * 10)), total=max(0, round(total * 10))))
    return out


def _instant(raw: str) -> datetime | None:
    """Метка старта или момент замера — датой с поясом. Служба хоста отдаёт
    время загрузки с «Z», прежние записи бывали с долями секунды; пустая и
    «0001-…» — «не запускалась»."""
    text = raw.strip()
    if not text or text.startswith("0001"):
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        value = datetime.fromisoformat(re.sub(r"\.\d+", "", text))
    except ValueError:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=STORE_TZ)


class Health:
    def __init__(self, kernel: Kernel, *, clock: Clock, ports: Ports, events: Emitter | None = None) -> None:
        self._store: Final = Store(kernel)
        self._clock: Final = clock
        self._service: Final = ports.service
        self._meter: Final = ports.metrics
        self._conf: Final = ports.conf
        self._restarted: Final = ports.restarted
        self._blocks: Final = ports.blocks
        self._events: Final[Emitter] = events if events is not None else LogEmitter()

    # ── чтения ───────────────────────────────────────────────────────────────
    def status(self) -> HostStatus:
        with self._store.snapshot():
            ok = self._store.shown_ok()
            started = self._store.started()
            raw = self._store.metrics()
        snap = self._decode(raw)
        mark = _instant(started) if started else None
        taken = snap.get("ts") if snap else None
        at = _instant(taken) if isinstance(taken, str) else None
        return HostStatus(ok=bool(ok), at=None, started_at=self._clock.moment(mark) if mark else None,
                          metrics=Metrics(cpu=load(snap.get("cpu")), ram=load(snap.get("ram")),
                                          disk=load(snap.get("disk"))) if snap else Metrics(None, None, None),
                          metrics_at=self._clock.moment(at) if at else None)

    def shown(self) -> Shown:
        with self._store.snapshot():
            ok = self._store.shown_ok()
            started = self._store.started()
            raw = self._store.metrics()
        snap = self._decode(raw) or {}
        mark = _instant(started) if started else None
        taken = snap.get("ts")
        at = _instant(taken) if isinstance(taken, str) else None
        return Shown(ok=ok, started_at=self._clock.moment(mark) if mark else None,
                     metrics=Metrics(cpu=load(snap.get("cpu")), ram=load(snap.get("ram")), disk=load(snap.get("disk"))),
                     ram_used_mb=_megs(snap.get("ram_used_mb")), ram_total_mb=_megs(snap.get("ram_total_mb")),
                     disks=_disks(snap.get("disks")), metrics_at=self._clock.moment(at) if at else None)

    def server_ok(self, live: bool = False) -> bool:
        if not live:
            with self._store.snapshot():
                cached = self._store.server_ok()
            if cached is not None:
                return cached
        # спросить сейчас: просили живой ответ или отметки ещё нет (первый старт);
        # переезд ждёт перезапуска — прежний интерфейс погашен, спрашивать его незачем
        if self._service.restart_pending():
            return True
        return self._service.responding()

    # ── действия администратора ──────────────────────────────────────────────
    def refresh(self) -> HostStatus:
        # Только показ: отметка монитора — его (по ней он видит скачок), метку
        # старта ведёт тот, кто по её смене переналагает блокировки.
        self.show(self.server_ok(live=True))
        self.measure()
        return self.status()

    def restart_awg(self) -> None:
        try:
            self._service.restart()
        except Refused as e:
            raise ApiError("unavailable", {"via": "core", "detail": str(e)}) from e
        # awg-quick down/up метку старта не меняет и блокировки не снимает: сверка лишь
        # подтверждает картину, но без неё сорвавшийся подъём оставил бы заблокированных
        # открытыми до такта монитора
        self._restarted()
        self._blocks()

    # ── для тактов агента ────────────────────────────────────────────────────
    def observe(self, ok: bool) -> list[HealthNote]:
        notes: list[HealthNote] = []
        with self._store.tx():
            prev = self._store.server_ok()
            if prev is not None and prev != ok:
                notes.append(HealthNote(what="service_up" if ok else "service_down"))
                # скачок 🔴/🟢 — обычное событие той же транзакцией, что отметки монитора и показа
                if ok:
                    self._events.emit(ev.evt_interface_service_up)
                else:
                    self._events.emit(ev.evt_interface_service_down)
            self._store.server_ok_put(ok)
            # показ — тоже за монитором, иначе после первого «обновить» шапка замерзала бы
            self._store.shown_ok_put(ok)
            down = self.downtime(ok)
        if down is not None:
            notes.append(down)
        return notes

    def resources(self, metrics: Metrics, warmup: bool = False) -> list[ResourceNote]:
        conf = self._conf()
        # прогрев: замер первого такта процесса снят во время его же старта — в счёт не идёт
        if not conf.alerts_on or warmup:
            return []
        notes: list[ResourceNote] = []
        with self._store.tx():                      # одна транзакция на замер
            for resource in RESOURCES:
                value: Load | None = getattr(metrics, resource)
                if value is None:
                    continue                        # нет данных — серии не трогаем
                threshold = conf.threshold(resource)
                hi, lo, armed = self._store.streak(resource)
                # с порогом сравнивается сам замер, а не число, которое покажут: 79,6 при пороге 80 — норма
                bad = value.centi >= threshold * 100
                counts, word = _streak.advance(_streak.Counts(hi, lo), bad, armed, conf.streak)
                self._store.streak_put(resource, counts.hi, counts.lo)
                if word is not None:
                    note = ResourceNote(what=word, resource=resource, value=value.shown,
                                        threshold=threshold, streak=conf.streak)
                    notes.append(note)
                    self._say_resource(note)
        return notes

    def _say_resource(self, note: ResourceNote) -> None:
        """Событие ресурса: вариант — сам ресурс, поля — замер целым процентом (как его пишут
        человеку), порог и длина серии из настроек."""
        if note.what == "high":
            high = {"value": int(note.value), "threshold": int(note.threshold), "streak": int(note.streak)}
            if note.resource == "cpu":
                self._events.emit(ev.evt_health_resource_high, "cpu", high)
            elif note.resource == "ram":
                self._events.emit(ev.evt_health_resource_high, "ram", high)
            else:
                self._events.emit(ev.evt_health_resource_high, "disk", high)
            return
        back = {"value": int(note.value), "threshold": int(note.threshold)}
        if note.resource == "cpu":
            self._events.emit(ev.evt_health_resource_recovered, "cpu", back)
        elif note.resource == "ram":
            self._events.emit(ev.evt_health_resource_recovered, "ram", back)
        else:
            self._events.emit(ev.evt_health_resource_recovered, "disk", back)

    def resource_told(self, resource: Resource, what: ResourceWhat) -> None:
        with self._store.tx():
            self._store.armed_put(resource, what == "high")

    def started_put(self, mark: Moment) -> bool:
        if not mark:
            return False
        with self._store.tx():
            stored = self._store.started()
            if stored == mark:
                return False
            if stored is not None:
                was, now = _instant(stored), _instant(mark)
                if was is not None and was == now:
                    return False                    # тот же момент другой записью — старта не было
            self._store.started_put(mark)
        return stored is not None                   # первая метка — не перезапуск

    # ── прежнему слою в процессе (в договор не входит, на провод не идёт) ─────
    def last_ok(self) -> bool | None:
        """Отметка монитора; `None` — монитор ещё не мерил."""
        with self._store.snapshot():
            return self._store.server_ok()

    def shown_ok(self) -> bool | None:
        """Живость для показа: отметка показа, без неё — монитора; ни одной — `None`."""
        with self._store.snapshot():
            return self._store.shown_ok()

    def mark(self, ok: bool) -> None:
        """Отметка монитора одна, без скачка, показа и счёта простоя: старт процесса
        и такт гостевого экземпляра — они и прежде писали только её."""
        with self._store.tx():
            self._store.server_ok_put(ok)

    def show(self, ok: bool) -> None:
        """Отметка показа — живость, замеренная по кнопке обновления."""
        with self._store.tx():
            self._store.shown_ok_put(ok)

    def downtime(self, ok: bool) -> HealthNote | None:
        """Простой службы: начало простоя — момент в состоянии (переживает
        перезапуск процесса), тревога — раз за простой, когда он длится дольше
        порога. Служба ожила — простой забыт."""
        with self._store.tx():
            if ok:
                self._store.down_clear()
                return None
            since = self._store.down_since()
            if not since:
                self._store.down_since_put(self._clock.moment())
                return None
            conf = self._conf()
            minutes = conf.down_minutes
            down = (self._clock.now() - self._clock.parse(since)).total_seconds()
            if down >= minutes * 60 and not self._store.down_told():
                self._store.down_told_put()
                note = HealthNote(what="service_stayed_down", minutes=max(0, minutes))
                # письмо — сразу; «простой со звуком» управляет только звуком: выключен — тревога
                # всё равно приходит, но по правилам тихих часов
                if conf.down_loud:
                    self._events.emit(ev.evt_interface_service_stayed_down, "loud", {"minutes": int(note.minutes)})
                else:
                    self._events.emit(ev.evt_interface_service_stayed_down, "calm", {"minutes": int(note.minutes)})
                return note
        return None

    def measure(self) -> Mapping[str, object]:
        """Снять ресурсы хоста и записать замер с его моментом; ответ — сам снимок."""
        snap = self._meter.collect()
        with self._store.tx():
            self._store.metrics_put(json.dumps({**snap, "ts": self._clock.moment()}))
        return snap

    def snapshot(self) -> dict[str, object] | None:
        """Последний замер целиком и его возраст в секундах (`age_seconds`);
        замера нет или он не читается — `None`."""
        with self._store.snapshot():
            raw = self._store.metrics()
        snap = self._decode(raw)
        if snap is None:
            return None
        ts = snap.get("ts")
        snap["age_seconds"] = ((self._clock.now() - self._clock.parse(ts)).total_seconds()
                               if isinstance(ts, str) and ts else None)
        return snap

    @staticmethod
    def _decode(raw: str) -> dict[str, object] | None:
        if not raw:
            return None
        try:
            snap = json.loads(raw)
        except ValueError:
            return None
        return snap if isinstance(snap, dict) else None
