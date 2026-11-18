"""api.py — договор модуля health: факты о хосте как о машине (сервер, шлюз, гостевой экземпляр).

Пороги (`resource_alerts.thresholds_percent.*`), тумблер (`resource_alerts.enabled`) и длина серии
(`app.monitoring.alert_streak`) одни и на сервере, и на шлюзе: шлюз ведёт серии ресурсов тем же тактом, со своими
записями событий. Такт, которому служба хоста не ответила, замера не пишет и серий не двигает.

Ресурсы экрану отдаются из состояния последнего замера такта — без обращения к хосту на каждый показ; «🔄 Обновить»
— действие `measure`. Серии тревог ведёт только такт `health.measure`; первый замер процесса серий не двигает (для
загрузки процессора нужны два замера: первый такт берёт два чтения с окном, и снят он во время старта самого
процесса). Прогрев — такт, давший загрузку процессора: пока её нет (тики не прочитаны), такт серии памяти и диска
двигает, иначе без процессора серии не двигались бы никогда. Жива ли служба AWG — у `peers`; экран складывает оба
ответа сам.

Отказ службы хоста — общей формы `unavailable{via: core, op, code, why, detail}` (`kernel.host.api_error`); «не
узнать» отрицательным фактом не становится: поле `None` либо отказ операции.

Модуль объявляет ядру (`health/build.py` → `Built`): такт `health.measure` (период `monitor`), шаг старта
`health.boot_seen` (слово «хост перезагружался»), замечание при запуске `disk_low`, действия «после доставки»
`health.resource_armed` / `health.resource_disarmed` — оба `Ack.eager`: у установки без своего канала к
администратору (шлюз без бота) они исполняются при выпуске, иначе тревога серии выпускалась бы каждым тактом; повтор
безвреден. Тревога ресурса считается сказанной по доставке, а там, где доставлять некому, — по выпуску.
"""
from __future__ import annotations

from typing import Final, Protocol

from awgbot.agent.access.model import ADMINS, ON_HOST, internal, rule
from awgbot.agent.health.model import AwgModule, Boot, Hardware, Resources
from awgbot.proto.ops import act, read
from awgbot.proto.types import Bytes


class Api(Protocol):
    @read
    @internal
    def boot(self) -> Boot:
        """Нынешняя загрузка хоста (`host.boot`). Читается у службы хоста при первом вызове процесса и помнится до
        его конца (за жизнь процесса загрузка не меняется). Не прочитана — отказ службы хоста как есть.
        Мгновенная после первого вызова."""

    @read
    @rule(ADMINS)
    def resources(self) -> Resources | None:
        """Последний замер ресурсов из состояния; `None` — ещё не мерили или запись не читается. Мгновенная."""

    @act
    @rule(ADMINS, via=ON_HOST)
    def measure(self) -> Resources:
        """Снять ресурсы сейчас (`host.metrics`) и записать замер. Загрузка процессора — разницей с чтением
        прошлого такта (сам такт его не теряет — база такта не сдвигается); такта в этой жизни процесса ещё
        не было — два чтения с окном 0,25 с. Серий тревог не двигает. Служба хоста не ответила — отказ общей
        формы, прежний замер остаётся."""

    @read
    @internal
    def memory(self) -> Bytes | None:
        """Доступная память сейчас — свежим замером (`host.metrics().ram_available`), а не из состояния: резерв
        решает по ней, поднимется ли гостевая зона. `None` — не узнать."""

    @read(time="apply")
    @internal
    def awg_module(self) -> AwgModule:
        """Модуль ядра AWG хоста (`host.awg_module`) — сверке поколения у переезда и обновлений."""

    @read(time="apply")
    @internal
    def hardware(self) -> Hardware:
        """Железо сейчас (`host.metrics`, `host.throttled`, `host.smart`, `host.kernels`) — монитору шлюза: серии и
        тревоги по температуре, питанию, носителю и ядрам ведёт он. Отказ одного чтения — поле `None`. SMART
        спрашивается у корневого носителя (`Metrics.root_dev`), кроме карты памяти (`/dev/mmcblk*`: SMART она не
        отдаёт) — там поле `None`."""

    @read
    @internal
    def alert_streak(self) -> int:
        """Длина серии тревоги (`app.monitoring.alert_streak`) — монитору шлюза для серий обвязки, локальной сети,
        ядер и температуры: настройка одна на ресурсы хоста и серии монитора, её объявляет этот модуль.
        Мгновенная."""


# операции, которые исполняет каждая роль (`kernel.wiring.ModuleDef.api`): на шлюзе ресурсы ведёт этот же модуль;
# гостевому экземпляру — загрузка и замер его зоны
_ALL: Final = frozenset({"boot", "resources", "measure", "memory", "awg_module", "hardware", "alert_streak"})
SERVED: Final = {"server": _ALL - {"hardware", "alert_streak"}, "gateway": _ALL - {"memory"},
                 "guest": frozenset({"boot", "resources", "measure"})}
