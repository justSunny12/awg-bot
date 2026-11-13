"""limits.py — лимиты потребления: прежнее имя такта над модулем трафика агента
(решения — у него) и события по его словам «кому и о чём»."""
from __future__ import annotations

from datetime import datetime

from awgbot.common import settings
from awgbot.proto import events as ev
from awgbot.util import timeutil
from awgbot.agent.enums import FriendStatus

from . import bonus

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
# о чём говорится какой стороне (прочие слова этой стороне — молча, как прежде)
_SAID = {
    "admin": ("admin_device_over", "admin_profile_over", "bonus", "profile_over", "profile_limit_off"),
    "holder": (*_OVER, "device_warn"),
    "owner": ("device_over", "device_warn", "bonus", "profile_over", "profile_limit_off", "profile_warn"),
}


def _month_end() -> str:
    """1-е число следующего месяца в поясе показа — до него приостановлен доступ
    и до него действует добавка (то же, что `timeutil.first_of_next_month_str`)."""
    n = timeutil.now().astimezone(timeutil.TZ)
    year, month = (n.year + 1, 1) if n.month == 12 else (n.year, n.month + 1)
    return timeutil.to_iso(datetime(year, month, 1, tzinfo=timeutil.TZ))


class LimitsMixin:
    # ── Лимиты потребления (ТЗ 7-8) ──────────────────────────────────────────

    def check_traffic_limits(self) -> list:
        """После накопления дельт: проверка лимитов устройств и тоталов пользователей.
        Превышения, пред-уведомления 80%, доп.квота — событиями; уведомлений не
        возвращает (пустой список).

        Всё в рамках календарного месяца (счётчики _month сбрасываются 1-го).
        Меряем против СУММЫ up+down. Блокировки — битом TRAFFIC (не трогая EXPIRY).
        """
        tells = self.agent.traffic.limits_tick().tell
        until, at = _month_end(), timeutil.now_iso()
        for t in tells:
            self._traffic_say(t, until, at)
        return []

    def _traffic_say(self, t, until: str, at: str) -> None:
        """Слово модуля → событие. Держателю — только переданного устройства с
        Telegram (иначе модуль держателя не называет); у кого аккаунта Telegram
        нет, тому и прежде не писали; администратору — по умолчанию."""
        from awgbot.domain.services import eventto      # пакет services сам собирается из этого миксина
        if t.what not in _SAID.get(t.to, ()):
            return
        kind, variant = _EVENT[t.what]
        client = self.db.get_client(t.profile)
        dev = self.db.get_device(t.device) if t.device is not None else None
        fields: dict = {"profile": eventto.ref(client) if client is not None else {"id": int(t.profile), "name": ""}}
        if dev is not None:
            fields["device"] = eventto.ref(dev)
        if kind == ev.evt_traffic_quota_warning:
            fields["percent"] = int(t.percent or 0)
        else:
            fields.update(until=until, at=at)
        if t.what == "bonus":
            spec = bonus.current(settings)
            # предел профиля модуль называет только администратору; владельцу — тот же предел из профиля
            limit = t.limit if t.limit is not None else getattr(client, "traffic_limit", 0)
            fields.update(amount=int(t.amount or 0), limit=int(limit or 0), bonus_kind=spec.kind,
                          bonus_pct=int(spec.pct), bonus_cap=int(spec.cap))
        if t.to == "admin":
            self.agent.events.emit(kind, variant, fields)
            return
        if t.to == "holder":
            to = None if dev is None else eventto.holder(self, dev)
        else:
            if t.what == "device_over" and dev is not None and dev.friend_status == FriendStatus.ACTIVE \
                    and dev.friend_tg_id:
                variant = "handed_device"              # переданное устройство — владельцу с пометкой о держателе
            to = eventto.user(self, client)
        if to is not None:
            self.agent.events.emit(kind, variant, fields, to=[to])
