"""
health.py — здоровье хоста: живость службы AWG, простой, тревоги ресурсов,
обновление статуса по кнопке, перезапуск AWG.

Решает и хранит модуль здоровья агента (`self.agent.health`); здесь — прежние
имена `Services` поверх него: простой службы и тревоги ресурсов — событиями очереди
(«взведено» тревоги ресурса ставит и снимает доставка — действия после доставки
`health.resource_armed` / `health.resource_disarmed` сборки сервера).
Живость здесь меряется прежним `self.server_ok()` — подмена метода на
экземпляре действует и на кнопку обновления, и на отметку без прогрева.
"""
from __future__ import annotations

import logging

from awgbot.agent.health.model import HealthNote, Metrics, ResourceNote
from awgbot.agent.health.ops import load
from awgbot.common import settings
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.util import timeutil


log = logging.getLogger("awgbot.services")


class HealthMixin:
    # ── простой службы AWG ───────────────────────────────────────────────────

    def service_failure_alerts(self, ok: bool) -> list:
        """Громкий алерт при НЕПРЕРЫВНОМ простое awg-сервиса ≥ N минут.
        Начало простоя и «алерт за этот эпизод отправлен» держит модуль
        здоровья в своём состоянии (переживает рестарт бота). Мигнул вверх →
        сброс. Алерт — событием в очередь; уведомлений не возвращает."""
        note = self.agent.health.downtime(ok)
        if note is not None:
            self.service_stayed_down_alert(note)
        return []

    def service_stayed_down_alert(self, note: HealthNote) -> None:
        """Событие «служба не поднимается дольше порога» (письмо — сразу). «Простой
        со звуком» управляет только звуком (как у агента): выключен — алерт всё
        равно приходит, но по правилам тихих часов (вариант `calm`)."""
        loud = settings.get_bool("app.monitoring.service_failure_alert_loud", True)
        self.agent.events.emit(ev.evt_interface_service_stayed_down, "loud" if loud else "calm",
                               {"minutes": int(note.minutes)})

    # ── Статус сервера (мониторинг) ──────────────────────────────────────────

    def check_resource_alerts(self, metrics: dict, warmup: bool = False) -> list:
        """Гистерезис загрузки хоста по СТРИКАМ (замерам подряд). Вызывается на
        каждом тике монитора с локальным снимком {cpu, ram, disk} (% или None).

        На каждый ресурс модуль здоровья держит два счётчика: подряд-превышений
        и подряд-нормы. Значение ≥ порога двигает превышения (+1) и обнуляет
        норму; < порога — наоборот. Алерт «высокая загрузка» — когда превышения
        достигают app.monitoring.alert_streak и алерт ещё не активен; «отбой» —
        когда норма достигает того же порога и алерт активен. Симметрично
        вверх/вниз. С порогом сравнивается сам замер, а не округлённое число из текста.

        При streak=5 и тике монитора 3 мин реакция ≤ 15 мин. Алерт — критичный и
        со звуком даже в тихие часы; отбой — обычный. None-метрика не двигает
        счётчики (нет данных ≠ норма); warmup (первый замер процесса) — тоже.
        «Взведён» ставится по факту доставки (действие после доставки события):
        иначе при недоступном Telegram алерт терялся, а потом приходил одинокий
        отбой. Тревога и отбой — событиями очереди; ответ — прежней формы, пустой
        перечень."""
        health = self.agent.health
        notes = health.resources(Metrics(cpu=load(metrics.get("cpu")), ram=load(metrics.get("ram")),
                                         disk=load(metrics.get("disk"))), warmup)
        for note in notes:
            self._resource_alert(note)
        return []

    def _resource_alert(self, note: ResourceNote) -> None:
        """Событие ресурса: вариант — сам ресурс, поля — замер целым процентом (как его пишут
        человеку), порог и длина серии из настроек."""
        if note.what == "high":
            self.agent.events.emit(ev.evt_health_resource_high, note.resource,
                                   {"value": int(note.value), "threshold": int(note.threshold),
                                    "streak": int(note.streak)})
            return
        self.agent.events.emit(ev.evt_health_resource_recovered, note.resource,
                               {"value": int(note.value), "threshold": int(note.threshold)})

    def server_status_cached(self) -> dict:
        """Статусный блок из state — ни одного exec. Живость awg пишет монитор,
        started_at — детект рестарта, online_count — опросчик трафика, а метрики
        железа (CPU/RAM/диск) монитор снимает ЛОКАЛЬНО (co-located) — hostmetrics. Возраст
        метрик показываем в инфобоксе (обновляет монитор каждый тик, локально)."""
        health = self.agent.health
        ok = health.shown_ok()
        started = health.status().started_at
        uptime = timeutil.fmt_uptime(timeutil.parse_iso(started)) if started else None
        # онлайн — живьём на момент показа и из одного источника со списком по
        # ссылке (online_devices): устройства и профили не расходятся («0 (7)»
        # или «3 (0)» невозможны); профиль админа — такой же пользователь
        rows = self.online_devices()
        online = len(rows)
        profiles = len({c.id for _d, c in rows if c is not None and not getattr(c, "is_service", 0)})
        cpu = ram = disk = age_seconds = ram_free = ram_used = ram_total = None
        disks: list = []
        snap = health.snapshot()
        if snap:
            cpu, ram, disk = snap.get("cpu"), snap.get("ram"), snap.get("disk")
            ram_free, disks = snap.get("ram_free_mb"), list(snap.get("disks") or [])
            ram_used, ram_total = snap.get("ram_used_mb"), snap.get("ram_total_mb")
            age_seconds = snap.get("age_seconds")
        return {"ok": ok, "uptime": uptime, "online_count": online, "online_profiles": profiles,
                "cpu": cpu, "ram": ram, "disk": disk, "ram_free_mb": ram_free, "disks": disks,
                "ram_used_mb": ram_used, "ram_total_mb": ram_total,
                "age_seconds": age_seconds}

    def server_ok(self) -> bool:
        """Живая проверка: awg отвечает — сервис жив (один exec). Между финалом
        переезда и перезапуском бота проверка шла бы по погашенному интерфейсу
        (config.AWG_INTERFACE прежний) — ложная тревога «сервер лежит»; в это
        окно считаем сервер живым, перезапуск уже назначен."""
        return self.agent.health.server_ok(live=True)

    def server_ok_cached(self) -> bool:
        """Статус из state (пишет monitor-задача каждые MONITOR_MINUTES и старт).
        Для приветствий/меню: ни одного exec, свежесть ≤3 мин — для строки
        «сервер работает» более чем достаточно."""
        cached = self.agent.health.last_ok()
        if cached is not None:
            return cached
        return self.server_ok()          # state ещё не прогрет (первый старт)

    def refresh_status_now(self) -> list:
        """Внеплановое обновление статусного блока по требованию (кнопка админа):
        живой снимок awg-статуса, опрос пиров (счётчик онлайн и хендшейки — без
        него цифра оставалась бы от прошлого тика) и локальные метрики железа
        прямо в state, минуя ожидание следующего тика монитора. Блокирующий
        (exec + /proc) — вызывать через asyncio.to_thread. Меню/инфобокс
        потом читают из state как обычно (ни одного exec на показ). Возвращает
        уведомления опроса (поздравления переезда) — отправить их обязан
        вызывающий."""
        health = self.agent.health
        ok = self.server_ok()
        # Только показ: отметка живости монитора — его (по ней он видит
        # скачок 🔴/🟢), а метку старта ведёт детект рестарта — прямая запись
        # глушила и уведомление, и переналожение DROP после рестарта.
        health.show(ok)
        self.detect_and_handle_restart()
        health.measure()
        return self.poll_traffic() if ok else []

    def restart_awg(self) -> tuple[bool, str]:
        """Перезапуск AWG — одним именем у обеих ролей (раздел «🔧 Сервис»):
        (ок, причина отказа)."""
        try:
            self.restart_service()
        except ApiError as e:
            return False, str(e.data.get("detail", ""))         # ответ службы хоста, как прежде str(отказа)
        except Exception as e:                            # noqa: BLE001
            return False, str(e)
        return True, ""

    @staticmethod
    def carries_traffic() -> bool:
        """Сервер AWG трафик несёт всегда: перезапуск рвёт соединения пользователей."""
        return True

    def restart_service(self) -> None:
        """Перезапуск AmneziaWG по кнопке админа: awg-quick down/up — метка
        старта не меняется, блокировки не слетают, и reconcile_blocks ниже лишь
        подтверждает картину. Отказ службы хоста — `ApiError` модуля здоровья
        с её ответом в `detail`."""
        self.agent.health.restart_awg()
        self.detect_and_handle_restart()
        self.reconcile_blocks()
