"""
agentports_health.py — порты модуля здоровья хоста агента над прежним слоем.

Служба AWG — прежним фасадом `infra/awg`, замер ресурсов — `infra/hostmetrics`:
функции зовутся по имени модуля при каждом вызове, поэтому подмены тестов
(`fake_awg` и прочие) доходят и до модуля агента. У гостевого экземпляра
фасад сам идёт путём зоны — порты те же. Окно переезда, которое ждёт
перезапуска, — методом `Services` через экземпляр; так же — шаги после перезапуска
по кнопке (детект смены метки старта и сверка блокировок).
"""
from __future__ import annotations

from typing import Mapping

from awgbot.agent.health.ops import Conf, Ports, Refused
from awgbot.common import settings


def conf() -> Conf:
    """Настройки модуля — при каждом вызове: правка из чата действует сразу."""
    return Conf(alerts_on=settings.get_bool("resource_alerts.enabled", True),
                streak=settings.get_int("app.monitoring.alert_streak", 5),
                cpu=settings.get_int("resource_alerts.thresholds_percent.cpu", 80),
                ram=settings.get_int("resource_alerts.thresholds_percent.ram", 80),
                disk=settings.get_int("resource_alerts.thresholds_percent.disk", 80),
                down_minutes=settings.get_int("app.monitoring.service_failure_alert_minutes", 5),
                down_loud=settings.get_bool("app.monitoring.service_failure_alert_loud", True))


class _Service:
    def __init__(self, services) -> None:
        self._s = services

    def responding(self) -> bool:
        from awgbot.infra import awg
        return awg.awg_responding()

    def restart_pending(self) -> bool:
        pending = getattr(self._s, "migration_restart_pending", None)
        return bool(pending is not None and pending())

    def restart(self) -> None:
        from awgbot.infra import awg
        try:
            awg.restart_server()
        except Exception as e:                            # noqa: BLE001 — любой отказ: прежде его текст шёл в ответ кнопки
            raise Refused(str(e)) from e


class _Meter:
    def collect(self) -> Mapping[str, object]:
        from awgbot.infra import hostmetrics
        return hostmetrics.collect()


def ports(services) -> Ports:
    # после перезапуска по кнопке: метка старта — детектом прежнего слоя (при её смене он
    # переналагает блокировки и фильтр), затем сверка блокировок модулем пиров
    return Ports(service=_Service(services), metrics=_Meter(), conf=conf,
                 restarted=lambda: services.detect_and_handle_restart(),
                 blocks=lambda: services.reconcile_blocks())
