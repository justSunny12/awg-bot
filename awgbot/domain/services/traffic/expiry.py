"""expiry.py — сроки подписок, истекающие, блокировка по сроку.

Переходник: сроки решает и пишет модуль подписок агента
(`self.agent.subscription`); здесь прежние имена, прежние типы ответа и
уведомления по фактам такта."""
from __future__ import annotations

import logging

from awgbot.agent.blocks import DeviceBlock, ClientBlock
from awgbot.agent.enums import FriendStatus
from awgbot.agent.subscription import _expiry
from awgbot.domain.services.types import Notification
from awgbot.proto import events as ev
from awgbot.domain.services.blocks import _friend_blocked_text
from awgbot.domain.services.subscription.notes import notes

log = logging.getLogger("awgbot.services")


class ExpiryMixin:
    # ── Проверка сроков + уведомления (поток из ТЗ 7) ────────────────────────

    def _block_client(self, client) -> list["Notification"]:
        """Блокирует все устройства пользователя по причине EXPIRY (подписка истекла).
        Ставит бит и пользователю. Возвращает уведомления друзьям переданных (active)
        устройств — доступ приостановлен. Такт сроков и правка дат делают то же
        внутри модуля подписок; здесь — для прежних мест вызова."""
        notes_: list[Notification] = []
        self._client_set_block(client.id, ClientBlock.EXPIRY)
        twins = self.db.twins_by_origin()
        for dev in self.db.list_devices(client.id):
            self._device_set_block(dev.id, DeviceBlock.EXPIRY, twins)
            if dev.friend_status == FriendStatus.ACTIVE and dev.friend_tg_id:
                notes_.append(Notification(dev.friend_tg_id, _friend_blocked_text(dev.name, self.cl_link(client)),
                                           kind=ev.evt_subscription_expired))
        return notes_

    # ── истекающие подписки (панель админа) ──────────────────────────────────

    @staticmethod
    def expiring_limit_days(length_days: int) -> int | None:
        """Порог «истекает» по длине периода L (дней): L < 12 — всегда в списке
        (None); иначе остаток ≤ max(⌊L/12⌋, 7) дней. Год → 30, месяц → 7."""
        return _expiry.limit_days(length_days)

    def expiring_subscriptions(self) -> list[tuple]:
        """[(client, секунд до конца)] — активные с конечным периодом, попавшие
        под порог; ближайшие сверху. Это НЕ пороги уведомлений: у панели своё
        правило, у уведомлений своё."""
        out = []
        for e in self.agent.subscription.expiring():
            client = self.db.get_client(e.profile)
            if client is not None:
                out.append((client, e.left_s))
        return out

    def check_expiry(self) -> list[Notification]:
        return notes(self, self.agent.subscription.expiry_tick().tell)
