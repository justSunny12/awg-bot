"""
health.py — здоровье хоста: живость службы AWG, простой, тревоги ресурсов,
обновление статуса по кнопке, перезапуск AWG.

Решает и хранит модуль здоровья агента (`self.agent.health`); здесь — прежние
имена `Services` поверх него: прежние тексты, адресат и признаки уведомлений.
Живость здесь меряется прежним `self.server_ok()` — подмена метода на
экземпляре действует и на кнопку обновления, и на отметку без прогрева.
"""
from __future__ import annotations

import logging

from awgbot.agent.health.model import HealthNote, Metrics, ResourceNote
from awgbot.agent.health.ops import percent
from awgbot.common import config
from awgbot.common import settings
from awgbot.domain.services.types import Notification
from awgbot.proto import events as ev
from awgbot.proto.errors import ApiError
from awgbot.util import timeutil


log = logging.getLogger("awgbot.services")

# ресурс → (подпись, значок) прежних текстов
_LABELS = {"cpu": ("CPU", "🖥"), "ram": ("RAM", "🧠"), "disk": ("Диск", "💽")}


def _admin() -> int:
    return config.ADMIN_ID


class HealthMixin:
    # ── простой службы AWG ───────────────────────────────────────────────────

    def service_failure_alerts(self, ok: bool) -> list:
        """Громкий алерт при НЕПРЕРЫВНОМ простое awg-сервиса ≥ N минут.
        Начало простоя и «алерт за этот эпизод отправлен» держит модуль
        здоровья в своём состоянии (переживает рестарт бота). Мигнул вверх →
        сброс. Возвращает список Notification (0 или 1)."""
        note = self.agent.health.downtime(ok)
        return [] if note is None else [self.service_stayed_down_alert(note)]

    def service_stayed_down_alert(self, note: HealthNote) -> Notification:
        """Уведомление «служба не поднимается дольше порога». «Простой со
        звуком» управляет только звуком (как у агента): выключен — алерт всё
        равно приходит, но по правилам тихих часов."""
        return Notification(
            _admin(),
            f"🚨 VPN-сервис не поднимается уже более {note.minutes} мин. "
            "Требуется вмешательство",
            force_sound=settings.get_bool("app.monitoring.service_failure_alert_loud", True),
            critical=True, kind=ev.evt_interface_service_stayed_down)

    # ── Статус сервера (мониторинг) ──────────────────────────────────────────

    def check_resource_alerts(self, metrics: dict, warmup: bool = False) -> list["Notification"]:
        """Гистерезис загрузки хоста по СТРИКАМ (замерам подряд). Вызывается на
        каждом тике монитора с локальным снимком {cpu, ram, disk} (% или None).

        На каждый ресурс модуль здоровья держит два счётчика: подряд-превышений
        и подряд-нормы. Значение ≥ порога двигает превышения (+1) и обнуляет
        норму; < порога — наоборот. Алерт «высокая загрузка» — когда превышения
        достигают app.monitoring.alert_streak и алерт ещё не активен; «отбой» —
        когда норма достигает того же порога и алерт активен. Симметрично
        вверх/вниз. Процент сравнивается с порогом целым — тем, что видно в тексте.

        При streak=5 и тике монитора 3 мин реакция ≤ 15 мин. Алерт — критичный и
        со звуком даже в тихие часы; отбой — обычный. None-метрика не двигает
        счётчики (нет данных ≠ норма); warmup (первый замер процесса) — тоже.
        «Взведён» ставится по факту доставки (on_sent): иначе при недоступном
        Telegram алерт терялся, а потом приходил одинокий отбой."""
        health = self.agent.health
        notes = health.resources(Metrics(cpu=percent(metrics.get("cpu")), ram=percent(metrics.get("ram")),
                                         disk=percent(metrics.get("disk"))), warmup)
        return [self._resource_alert(note) for note in notes]

    def _resource_alert(self, note: ResourceNote) -> Notification:
        label, icon = _LABELS[note.resource]
        health = self.agent.health
        resource, what = note.resource, note.what

        def told() -> None:
            health.resource_told(resource, what)

        if note.what == "high":
            return Notification(
                _admin(), (f"⚠️ {icon} Высокая загрузка: {label} {note.value:.0f}% "
                           f"(порог {note.threshold}%, держится ≥{note.streak} замеров)"),
                force_sound=True, critical=True, on_sent=told, kind=ev.evt_health_resource_high,
                variant=note.resource)
        return Notification(
            _admin(), f"✅ {icon} {label} вернулся в норму: {note.value:.0f}% (ниже порога {note.threshold}%)",
            on_sent=told, kind=ev.evt_health_resource_recovered, variant=note.resource)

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
