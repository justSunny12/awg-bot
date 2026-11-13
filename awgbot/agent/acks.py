"""acks.py — действия «после доставки» событий этой установки.

Событие каталога может назвать действие (`after_ack`): то, что делается, когда
событие дошло до адресата, а не когда выпущено, — отметка «сказано», взвод тревоги,
закрытие месяца копии. Не дошло — действия нет, и следующий такт скажет снова.
Здесь — таблица «имя действия → что сделать» сборки сервера AWG и сборки шлюза;
действие исполняется в транзакции подтверждения доставки (отказ действия —
подтверждения нет, событие доставят ещё раз).

Имя — `<модуль>.<действие>`; модуля в сборке нет (гостевой экземпляр, шлюз без
бота) — нет и его действий: событий этого модуля сборка не выпускает.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Final, Mapping

from awgbot.agent.health.model import Resource, ResourceWhat
from awgbot.agent.kernel.events import Event, Events
from awgbot.agent.kernel.events.queue import AfterAck

if TYPE_CHECKING:
    from awgbot.agent.gwserver import GwAgent
    from awgbot.agent.health.api import Api as HealthApi
    from awgbot.agent.server import Agent

log = logging.getLogger("awgbot.kernel.events")


def server(agent: "Agent") -> dict[str, AfterAck]:
    """Действия сборки сервера AWG."""
    table: dict[str, AfterAck] = {}
    backups = agent.backups
    if backups is not None:
        def missed_told(ev: Event) -> None:
            backups.missed_told(str(ev.fields["month"]))
        table["backups.missed_told"] = missed_told
    chan = agent.chan
    if chan is not None:
        # резолвер администратора: «тревога сказана» — по доставке тревоги, снята — по доставке отбоя
        def admin_alert_armed(ev: Event) -> None:
            chan.smb.dns_alert_put("1")

        def admin_alert_disarmed(ev: Event) -> None:
            chan.smb.dns_alert_put("0")
        table["resolver.admin_alert_armed"] = admin_alert_armed
        table["resolver.admin_alert_disarmed"] = admin_alert_disarmed
    health = agent.health
    if health is not None:
        # тревоги ресурсов хоста: «взведено» — по доставке тревоги, снято — по доставке отбоя; ресурс
        # называет вариант события
        def resource_armed(ev: Event) -> None:
            _resource_told(health, ev.variant, "high")

        def resource_disarmed(ev: Event) -> None:
            _resource_told(health, ev.variant, "recovered")
        table["health.resource_armed"] = resource_armed
        table["health.resource_disarmed"] = resource_disarmed
    fleet = agent.fleet
    if fleet is not None:
        # откат сервера сторожем: метка с моментом события — прочь и по доставке, и когда адресату
        # не доставить (тем же действием, `after_fail`): метку следующего отката не трогает
        def rolled_told(ev: Event) -> None:
            fleet.rolled_told(str(ev.fields["mark"]))
        table["updates.rolled_told"] = rolled_told
    firewall = agent.firewall
    if firewall is not None:
        # итог проверки входа сказан: такт его больше не отдаёт (уже отмеченный — ничего не меняет)
        def trial_told(ev: Event) -> None:
            firewall.told(int(str(ev.fields["trial"])))
        table["firewall.trial_told"] = trial_told
    reserve = agent.reserve
    if reserve is not None:
        # перенос своего хвоста: его отметка снимается доставкой сводки (номер отметки — в поле `mid`);
        # у сводок хвоста второй стороны и правок бота на резерве отметки нет — снимать нечего
        def own_moved_done(ev: Event) -> None:
            mid = ev.fields.get("mid")
            if mid:
                reserve.ns._own_moved_done(str(mid))
        table["reserve.own_moved_done"] = own_moved_done
    return table


# вариант тревоги ресурса → ресурс модуля здоровья
_RESOURCES: Final[Mapping[str, Resource]] = {"cpu": "cpu", "ram": "ram", "disk": "disk"}


def _resource_told(health: "HealthApi", variant: str, what: ResourceWhat) -> None:
    """«Взведено» / «снято» тревоги ресурса, который называет вариант события. Вариант вне
    перечня — строка ошибки: повторять подтверждение бесполезно, отметке ставиться некуда."""
    resource = _RESOURCES.get(variant)
    if resource is None:
        log.error("тревога ресурса с вариантом %r — «взведено» не поставлено", variant)
        return
    health.resource_told(resource, what)


def gateway(agent: "GwAgent") -> dict[str, AfterAck]:
    """Действия сборки шлюза."""
    table: dict[str, AfterAck] = {}
    mon = agent.mon
    if mon is not None:
        # серии монитора: «взведено» — по доставке тревоги, снято — по доставке отбоя; серию
        # называет событие (у шлюза без бота оба исполняются при выпуске — подтверждать некому)
        def streak_armed(ev: Event) -> None:
            mon.streak_told(ev.kind, ev.variant, True)

        def streak_disarmed(ev: Event) -> None:
            mon.streak_told(ev.kind, ev.variant, False)
        table["gw.streak_armed"] = streak_armed
        table["gw.streak_disarmed"] = streak_disarmed
    cfg = agent.cfg
    if cfg is not None:
        # бот на новом токене сказал о себе: метка «сказать на старте» прочь, затем висящие вопросы
        # того же документа — снова, уже этому боту (прежний, отозванный, их показывал). Диалог в новом
        # боте отмечает не это действие, а доставка на аккаунт администратора (колбэк интерфейса):
        # подтверждение показа в терминале диалога в боте не доказывает
        def token_note_shown(ev: Event) -> None:
            cfg.token_note_clear()
            cfg.announce(again=True)
        table["gw.token_note_shown"] = token_note_shown
    return table


def wire(events: Events, table: Mapping[str, AfterAck]) -> None:
    for name, fn in table.items():
        events.on_ack(name, fn)
