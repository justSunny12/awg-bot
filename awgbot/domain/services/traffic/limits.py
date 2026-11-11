"""limits.py — лимиты потребления: прежнее имя такта над модулем трафика агента
(решения — у него) и уведомления по его словам «кому и о чём» прежними текстами."""
from __future__ import annotations

from awgbot.common import settings
from awgbot.proto import events as ev
from awgbot.util import timeutil
from awgbot.agent.enums import FriendStatus
from awgbot.domain.services.types import Notification

from . import bonus
from awgbot.domain.notices.traffic import _cli_limit_off_text, _cli_limit_off_admin_text, _admin_dev_over_text, _admin_self_over_text, _cli_bonus_admin_text, _cli_bonus_text, _cli_over_admin_text, _cli_over_text, _cli_warn_text, _dev_over_text, _dev_warn_text, _friend_dev_over_host_text

_OVER = ("device_over", "profile_over", "profile_limit_off")
# факт модуля → (событие каталога, вариант): один факт разным адресатам — одно событие
_EVENT = {
    "admin_device_over": (ev.evt_traffic_quota_exceeded, "admin_device"),
    "admin_profile_over": (ev.evt_traffic_quota_exceeded, "admin_profile"),
    "device_over": (ev.evt_traffic_quota_exceeded, "device"),
    "profile_over": (ev.evt_traffic_quota_exceeded, "profile"),
    "profile_limit_off": (ev.evt_traffic_quota_exceeded, "profile_no_bonus"),
    "device_warn": (ev.evt_traffic_quota_warning, "device"),
    "profile_warn": (ev.evt_traffic_quota_warning, "profile"),
    "bonus": (ev.evt_traffic_bonus_granted, ""),
}


class LimitsMixin:
    # ── Лимиты потребления (ТЗ 7-8) ──────────────────────────────────────────

    def check_traffic_limits(self) -> list["Notification"]:
        """После накопления дельт: проверка лимитов устройств и тоталов пользователей.
        Возвращает уведомления (превышения, пред-уведомления 80%, доп.квота).

        Всё в рамках календарного месяца (счётчики _month сбрасываются 1-го).
        Меряем против СУММЫ up+down. Блокировки — битом TRAFFIC (не трогая EXPIRY).
        """
        tells = self.agent.traffic.limits_tick().tell
        until = timeutil.first_of_next_month_str()
        return [n for t in tells if (n := self._traffic_note(t, until)) is not None]

    def _traffic_note(self, t, until: str):
        """Слово модуля → прежнее уведомление. Держателю — только переданного
        устройства с Telegram (иначе модуль держателя не называет)."""
        from awgbot.domain.services.agentports_traffic import admin_tg
        kind, variant = _EVENT[t.what]
        client = self.db.get_client(t.profile) if t.to != "holder" else None
        dev = self.db.get_device(t.device) if t.device is not None else None
        if t.to == "admin":
            if t.what == "admin_device_over":
                return Notification(admin_tg(), _admin_dev_over_text(self.dev_link(dev)), kind=kind, variant=variant)
            if t.what == "admin_profile_over":
                return Notification(admin_tg(), _admin_self_over_text(), kind=kind, variant=variant)
            if t.what == "bonus":
                amount = bonus.gb_text(int(t.amount))
                note = bonus.admin_note(bonus.current(settings), int(t.amount), int(t.limit))
                return Notification(admin_tg(), _cli_bonus_admin_text(self.cl_link(client), amount, note), kind=kind, variant=variant)
            if t.what == "profile_over":
                return Notification(admin_tg(), _cli_over_admin_text(self.cl_link(client)), kind=kind, variant=variant)
            if t.what == "profile_limit_off":
                return Notification(admin_tg(), _cli_limit_off_admin_text(self.cl_link(client)), kind=kind, variant=variant)
            return None
        if t.to == "holder":
            if dev is None:
                return None
            if t.what in _OVER:
                return Notification(dev.friend_tg_id, _dev_over_text(self.dev_link(dev), until), kind=kind, variant=variant)
            if t.what == "device_warn":
                return Notification(dev.friend_tg_id, _dev_warn_text(self.dev_link(dev), t.percent), kind=kind, variant=variant)
            return None
        tg = client.tg_id if client is not None else None
        if t.what == "device_over":
            # переданное устройство — владельцу своим текстом с пометкой о держателе
            held = dev is not None and dev.friend_status == FriendStatus.ACTIVE and dev.friend_tg_id
            if held:
                variant = "handed_device"
            return Notification(tg, _friend_dev_over_host_text(self.dev_link(dev), until) if held
                                else _dev_over_text(self.dev_link(dev), until), kind=kind, variant=variant)
        if t.what == "device_warn":
            return Notification(tg, _dev_warn_text(self.dev_link(dev), t.percent), kind=kind, variant=variant)
        if t.what == "bonus":
            return Notification(tg, _cli_bonus_text(bonus.gb_text(int(t.amount)), until), kind=kind, variant=variant)
        if t.what == "profile_over":
            return Notification(tg, _cli_over_text(until), kind=kind, variant=variant)
        if t.what == "profile_limit_off":
            return Notification(tg, _cli_limit_off_text(until), kind=kind, variant=variant)
        if t.what == "profile_warn":
            return Notification(tg, _cli_warn_text(t.percent), kind=kind, variant=variant)
        return None
