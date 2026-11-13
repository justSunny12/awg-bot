"""
blocks.py — блокировки: биты причин, ручные блокировки (админ/пользователь),
изменение лимитов потребления с авто-разблокировкой.

Причины блокировки и доступ в ядре исполняет модуль блокировок агента
(`self.agent.blocks`), он же говорит людям о ручной блокировке и её снятии
(событиями); здесь — прежние сигнатуры (биты масок), прежние отказы и пустой
список уведомлений. Пределы трафика — модулем трафика агента.
"""
from __future__ import annotations

import contextlib
from typing import Optional

import logging

from awgbot.common import config
from awgbot.agent.blocks import DeviceBlock, ClientBlock
from awgbot.agent.blocks.model import BITS, GATEWAY
from awgbot.agent.enums import PauseMode
from awgbot.domain.services.types import Notification, ServiceError
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Bytes
from awgbot.render import profile as _render

_WORD = {bit: word for word, bit in BITS.items()}     # бит маски базы → слово договора


def _words(bits) -> list:
    """Биты маски базы — словами договора, по порядку битов."""
    return [word for word, bit in BITS.items() if int(bits) & bit]


# слова уведомлений о доступе — render/profile (общие с шаблонами событий)
_friend_blocked_text = _render.friend_blocked_text
_friend_unblocked_text = _render.friend_unblocked_text
_friend_manual_blocked_text = _render.friend_manual_blocked_text
_friend_manual_unblocked_text = _render.friend_manual_unblocked_text


# ── Тексты ручных блокировок (админ/пользователь) ────────────────────────────

_manual_device_blocked_client = _render.manual_device_blocked_client
_manual_device_unblocked_client = _render.manual_device_unblocked_client


# Владельцу — кто из держателей заблокировал его переданное устройство
def _holder_blocked_owner_text(dev) -> str:
    from awgbot.util.textfmt.base import holder_link
    return _render.holder_blocked_owner_text(holder_link(dev), dev.name)


def _holder_unblocked_owner_text(dev) -> str:
    from awgbot.util.textfmt.base import holder_link
    return _render.holder_unblocked_owner_text(holder_link(dev), dev.name)


_manual_client_blocked = _render.manual_client_blocked
_manual_client_unblocked = _render.manual_client_unblocked

log = logging.getLogger("awgbot.services")


def _failed_why(e: ApiError) -> object:
    return e.data.get("why") if e.name == "failed" else None


class BlocksMixin:
    # ── Блокировки (битовые маски причин) ────────────────────────────────────
    # is_blocked как отдельного поля нет: заблокирован ⇔ block_reason != 0.
    # IP физически режем/снимаем по ИТОГОВОМУ состоянию маски: DROP ставим, когда
    # появляется хоть один бит; снимаем — только когда сброшены ВСЕ.

    def _device_pair(self, dev, twins: Optional[dict] = None) -> list:
        """Устройство и его двойник по переезду — в порядке [сам, второй].

        Вне окна переезда список из одного элемента, и все операции ведут себя
        ровно как прежде. Внутри окна у устройства ДВА пира на двух интерфейсах,
        и мутации обязаны быть парными: заблокировать один, сняв другой,
        значит подарить доступ; удалить один — оставить призрачный.
        """
        pair = [dev]
        if dev.twin_of:
            other = self.db.get_device(dev.twin_of)
            if other is not None:
                pair.append(other)
            return pair
        twin_id = (twins if twins is not None else self.db.twins_by_origin()).get(dev.id)
        if twin_id:
            other = self.db.get_device(twin_id)
            if other is not None:
                pair.append(other)
        return pair

    # Причина ставится и снимается модулем блокировок: маска одной записью, DROP по
    # итоговой маске, пара переезда целиком. `twins` — прежняя заготовка карты пар для
    # циклов; пару модуль находит сам. Бит может прийти сложенным из нескольких — тогда
    # каждая причина по очереди.
    def _device_set_block(self, device_id: int, bit: DeviceBlock, twins: Optional[dict] = None) -> None:
        """Установить причину блокировки устройства (бит) и наложить DROP."""
        for word in _words(bit):
            self.agent.blocks.device_put(device_id, word, True)

    def _device_clear_block(self, device_id: int, bit: DeviceBlock, twins: Optional[dict] = None) -> None:
        """Снять причину (бит). Если не осталось причин — снять DROP."""
        for word in _words(bit):
            self.agent.blocks.device_put(device_id, word, False)

    def _client_set_block(self, client_id: int, bit: ClientBlock) -> None:
        """Установить причину блокировки пользователя (только маска пользователя; физически
        трафик режется по устройствам — этим занимается вызывающий код)."""
        for word in _words(bit):
            self.agent.blocks.profile_put(client_id, word, True)

    def _client_clear_block(self, client_id: int, bit: ClientBlock) -> None:
        """Снять причину; снята последняя — эпизод блокировки уходит в историю."""
        for word in _words(bit):
            self.agent.blocks.profile_put(client_id, word, False)

    # ── Ручные блокировки (админ / пользователь) ─────────────────────────────

    _TXT_GATEWAY_LOCKED = ("Это устройство — шлюз РФ-доступа: его нельзя "
                           "заблокировать, удалить, передать или выдать ему ссылку. "
                           "Сначала «🛑 Не шлюз?» в карточке устройства.")

    def _refuse_if_gateway(self, dev) -> None:
        if dev is not None and dev.is_gateway:
            raise ServiceError(self._TXT_GATEWAY_LOCKED)

    def _acting_as(self, actor_tg):
        """Вызов модуля от имени нажавшего; не назван — от прежнего слоя."""
        from awgbot.domain.services.agentwire import acting
        return acting(f"telegram:{int(actor_tg)}") if actor_tg else contextlib.nullcontext()

    def block_device_manual(self, device_id: int, bit: DeviceBlock,
                            notify: bool, actor_tg: int | None = None) -> list["Notification"]:
        """Ручной блок устройства заданным битом (ADMIN_SILENT/NOTIFIED/USER).
        notify=True → уведомить пользователя (пользователя-владельца и/или друга).
        Тихий блок (notify=False) уведомлений не шлёт."""
        try:
            with self._acting_as(actor_tg):
                self.agent.blocks.device_block(device_id, _WORD[int(bit)], notify)
        except ApiError as e:
            if _failed_why(e) == GATEWAY:
                raise ServiceError(self._TXT_GATEWAY_LOCKED) from e
            if _failed_why(e) is not None:
                return []                              # устройства уже нет
            raise
        return []

    def unblock_device_manual(self, device_id: int, bit: DeviceBlock,
                              notify: bool, actor_tg: int | None = None) -> list["Notification"]:
        """Снять ручной бит с устройства. notify → уведомить, если после снятия
        устройство разблокировано полностью (не осталось других причин)."""
        try:
            with self._acting_as(actor_tg):
                self.agent.blocks.device_unblock(device_id, _WORD[int(bit)], notify)
        except ApiError as e:
            if _failed_why(e) is not None:
                return []
            raise
        return []

    def block_client_manual(self, client_id: int, bit: ClientBlock,
                           notify: bool, pause_days=None) -> list["Notification"]:
        """Ручной блок пользователя админом. Каскадит ТЕМ ЖЕ типом (silent/notified) на
        все устройства (физический DROP). notify → уведомить пользователя и друзей.
        pause_days: None — без приостановки подписки; 0 — бессрочная приостановка
        (admin_open); N>0 — срочная (admin_fixed). Приостановка тикания подписки
        реализуется через enter_admin_pause + бит PAUSED."""
        client = self.db.get_client(client_id)
        if client is None or client.is_service:
            return []
        if client.tg_id == config.ADMIN_ID:
            return []                    # пользователь админа не блокируется (defense-in-depth)
        try:
            self.agent.blocks.profile_block(client_id, _WORD[int(bit)], notify, pause=pause_days)
        except ApiError as e:
            if _failed_why(e) is not None:
                return []                # профиля нет или он администратора
            raise
        return []

    def unblock_client_manual(self, client_id: int, bit: ClientBlock,
                             notify: bool) -> list["Notification"]:
        """Снять ручной бит с пользователя и каскадно с устройств (тем же типом).
        Если активна админская приостановка — сначала закрываем её через exit_pause
        (пересчёт периода по факту), затем снимаем биты."""
        client = self.db.get_client(client_id)
        if client is None:
            return []
        had_admin_pause = (client.pause_active_since
                           and client.pause_mode in (PauseMode.ADMIN_FIXED, PauseMode.ADMIN_OPEN))
        if had_admin_pause:
            # приостановку закрываем здесь, а не модулем: держателям о ней — свой текст
            # («снова активен» после паузы), а слово модуля его от снятия блокировки не отличает;
            # держателям — событием снятия администратором, до слов о снятии блокировки
            self.exit_pause(client_id, auto=False, by="admin")
        try:
            self.agent.blocks.profile_unblock(client_id, _WORD[int(bit)], notify)
        except ApiError as e:
            if _failed_why(e) is not None:
                return []
            raise
        return []

    # ── Изменение лимитов потребления (с авто-разблокировкой) ────────────────

    def set_device_traffic_limit(self, device_id: int, limit_bytes: int) -> None:
        """Задать/изменить лимит устройства (модуль трафика агента): на обеих
        записях пары переезда; расход ниже нового лимита или лимит снят —
        причина своего лимита устройства снимается, каскад профиля не трогается;
        отметки уведомлений об устройстве сбрасываются. Устройства нет — ничего."""
        from awgbot.agent.traffic import model as tm
        try:
            self.agent.traffic.limit_device_put(int(device_id), Bytes(int(limit_bytes)))
        except ApiError as e:
            if _failed_why(e) != tm.NO_DEVICE:
                raise

    def set_client_traffic_limit(self, client_id: int, limit_bytes: int, notify: bool = False) -> None:
        """Задать/изменить тотал-лимит пользователя (модуль трафика агента):
        расход ниже лимита с добавкой или лимит снят — каскадная причина
        снимается с профиля и устройств, собственный лимит устройства не
        трогается. Профиль администратора не ограничивается; профиля нет — ничего.
        `notify` — тумблер «уведомить» экрана правки: владельцу о смене предела
        скажет модуль трафика."""
        from awgbot.agent.traffic import model as tm
        try:
            self.agent.traffic.limit_profile_put(int(client_id), Bytes(int(limit_bytes)), notify=notify)
        except ApiError as e:
            if _failed_why(e) not in (tm.NO_PROFILE, tm.ADMIN_PROFILE):
                raise
