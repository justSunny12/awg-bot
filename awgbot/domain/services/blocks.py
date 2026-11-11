"""
blocks.py — блокировки: биты причин, ручные блокировки (админ/пользователь),
изменение лимитов потребления с авто-разблокировкой.

Причины блокировки и доступ в ядре исполняет модуль блокировок агента
(`self.agent.blocks`); здесь — прежние сигнатуры (биты масок), прежние тексты
уведомлений и прежние отказы. Кому сказать, модуль отвечает фактами (`Tell`):
адрес — аккаунт Telegram профиля-адресата, текст — отсюда. Пределы трафика —
у прежнего слоя: их модуль ещё не переехал.
"""
from __future__ import annotations

import contextlib
from typing import Optional

import logging

from awgbot.common import config
from awgbot.agent.blocks import DeviceBlock, ClientBlock
from awgbot.agent.blocks.model import BITS, GATEWAY, Tell
from awgbot.agent.enums import PauseMode
from awgbot.domain.services.types import Notification, ServiceError
from awgbot.domain.services.base import _e
from awgbot.proto.errors import ApiError
from awgbot.proto import events as ev

_WORD = {bit: word for word, bit in BITS.items()}     # бит маски базы → слово договора


def _words(bits) -> list:
    """Биты маски базы — словами договора, по порядку битов."""
    return [word for word, bit in BITS.items() if int(bits) & bit]


def _friend_blocked_text(device_name: str, owner_link: str = "") -> str:
    """Держателю: подписка владельца кончилась. owner_link — имя владельца
    готовой разметкой (ссылка на профиль); без него — «у владельца»."""
    who = f"у профиля {owner_link}" if owner_link else "у владельца доступа"
    return f"🔴 Доступ к устройству «{_e(device_name)}» приостановлен: {who} закончилась подписка"


def _friend_unblocked_text(device_name: str) -> str:
    return f"🟢 Доступ к устройству «{_e(device_name)}» снова активен"


# Держателю при РУЧНОЙ блокировке — кто и что: не «закончилась подписка»
def _friend_manual_blocked_text(device_name: str, by_admin: bool = False) -> str:
    who = "администратором" if by_admin else "владельцем"
    return f"🔒 Доступ к устройству «{_e(device_name)}» приостановлен {who}"


def _friend_manual_unblocked_text(device_name: str) -> str:
    return f"🔓 Доступ к устройству «{_e(device_name)}» восстановлен"


def _skip_actor(notes: list, actor_tg) -> list:
    """Тому, кто нажал, о его же действии не сообщаем: итог он видит на экране."""
    return [n for n in notes if not (actor_tg and n.tg_id == actor_tg)]


# ── Тексты ручных блокировок (админ/пользователь) ────────────────────────────

def _manual_device_blocked_client(name: str, by_admin: bool = False) -> str:
    """Владельцу: кто заблокировал — из карточки через неделю не узнать."""
    return f"🔒 Устройство «{_e(name)}» заблокировано" + (" администратором" if by_admin else "")


def _manual_device_unblocked_client(name: str) -> str:
    return f"🔓 Устройство «{_e(name)}» разблокировано"


# Владельцу — кто из держателей заблокировал его переданное устройство:
# «владелец» у устройства один, а блок своей кнопкой на переданном ставит держатель
def _holder_blocked_owner_text(dev) -> str:
    from awgbot.util.textfmt.base import holder_link
    return f"🔒 Профиль {holder_link(dev)} заблокировал устройство «{_e(dev.name)}»"


def _holder_unblocked_owner_text(dev) -> str:
    from awgbot.util.textfmt.base import holder_link
    return f"🔓 Профиль {holder_link(dev)} разблокировал устройство «{_e(dev.name)}»"


# Пользователю сообщаем о его же блокировке — имя не подставляем (адресат и есть
# субъект), поэтому текст без параметров.
def _manual_client_blocked() -> str:
    return "🔒 Твой доступ приостановлен администратором"


def _manual_client_unblocked() -> str:
    return "🔓 Твой доступ восстановлен"

log = logging.getLogger("awgbot.services")


def month_used(rows) -> int:
    """Расход месяца по строкам — устройству и его двойнику в окне переезда
    (лимит пары — против суммы), или по всем строкам профиля без шлюзов.
    Одна функция у проверки лимита и у снятия блока при смене лимита:
    разъедутся — блок снимется при превышении по паре или не снимется при недобое."""
    return sum(int(d.traffic_rx_month) + int(d.traffic_tx_month) for d in rows if not d.is_gateway)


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

    @staticmethod
    def _tg_of(tell: Tell, dev) -> Optional[int]:
        """Аккаунт адресата слова об устройстве — из устройства, прочитанного до
        действия (так же его брал прежний текст)."""
        if tell.side == "holder":
            return dev.friend_tg_id if dev.holder_client_id == tell.to else None
        return dev.owner_tg_id if dev.client_id == tell.to else None

    def _device_notes(self, tells: list[Tell], dev, actor_tg, blocked: bool) -> list["Notification"]:
        notes: list[Notification] = []
        for t in tells:
            tg = self._tg_of(t, dev)
            if not tg:
                continue
            # «администратором» — только когда нажал администратор, и не на своём устройстве
            by_admin = t.by == "admin" and bool(actor_tg)
            if t.side == "owner" and blocked:
                text = _holder_blocked_owner_text(dev) if t.by == "holder" \
                    else _manual_device_blocked_client(dev.name, by_admin=by_admin)
            elif t.side == "owner":
                text = _holder_unblocked_owner_text(dev) if t.by == "holder" \
                    else _manual_device_unblocked_client(dev.name)
            else:
                text = _friend_manual_blocked_text(dev.name, by_admin=by_admin) if blocked \
                    else _friend_manual_unblocked_text(dev.name)
            if blocked:
                kind, variant = ev.evt_profile_blocked, f"device_by_{t.by}"
            else:
                kind, variant = ev.evt_profile_unblocked, "device_by_holder" if t.by == "holder" else "device"
            notes.append(Notification(tg, text, kind=kind, variant=variant))
        return _skip_actor(notes, actor_tg)

    def block_device_manual(self, device_id: int, bit: DeviceBlock,
                            notify: bool, actor_tg: int | None = None) -> list["Notification"]:
        """Ручной блок устройства заданным битом (ADMIN_SILENT/NOTIFIED/USER).
        notify=True → уведомить пользователя (пользователя-владельца и/или друга).
        Тихий блок (notify=False) уведомлений не шлёт."""
        dev = self.db.get_device(device_id)
        if dev is None:
            return []
        try:
            with self._acting_as(actor_tg):
                res = self.agent.blocks.device_block(device_id, _WORD[int(bit)], notify)
        except ApiError as e:
            if _failed_why(e) == GATEWAY:
                raise ServiceError(self._TXT_GATEWAY_LOCKED) from e
            if _failed_why(e) is not None:
                return []                              # устройства уже нет
            raise
        return self._device_notes(res.tell, dev, actor_tg, blocked=True)

    def unblock_device_manual(self, device_id: int, bit: DeviceBlock,
                              notify: bool, actor_tg: int | None = None) -> list["Notification"]:
        """Снять ручной бит с устройства. notify → уведомить, если после снятия
        устройство разблокировано полностью (не осталось других причин)."""
        dev = self.db.get_device(device_id)
        if dev is None:
            return []
        try:
            with self._acting_as(actor_tg):
                res = self.agent.blocks.device_unblock(device_id, _WORD[int(bit)], notify)
        except ApiError as e:
            if _failed_why(e) is not None:
                return []
            raise
        return self._device_notes(res.tell, dev, actor_tg, blocked=False)

    def _profile_notes(self, tells: list[Tell], client, devs: dict, blocked: bool) -> list["Notification"]:
        notes: list[Notification] = []
        kind, variant = ((ev.evt_profile_blocked, "profile_by_admin") if blocked
                         else (ev.evt_profile_unblocked, "profile"))
        for t in tells:
            if t.side == "owner":
                if client.tg_id:
                    notes.append(Notification(client.tg_id,
                                 _manual_client_blocked() if blocked else _manual_client_unblocked(),
                                 kind=kind, variant=variant))
                continue
            dev = devs.get(t.device)
            if dev is not None and dev.friend_tg_id and dev.holder_client_id == t.to:
                notes.append(Notification(dev.friend_tg_id,
                             _friend_manual_blocked_text(dev.name, by_admin=True) if blocked
                             else _friend_unblocked_text(dev.name), kind=kind, variant=variant))
        return notes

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
        devs = {d.id: d for d in self.db.list_devices(client_id)}
        try:
            res = self.agent.blocks.profile_block(client_id, _WORD[int(bit)], notify, pause=pause_days)
        except ApiError as e:
            if _failed_why(e) is not None:
                return []                # профиля нет или он администратора
            raise
        return self._profile_notes(res.tell, client, devs, blocked=True)

    def unblock_client_manual(self, client_id: int, bit: ClientBlock,
                             notify: bool) -> list["Notification"]:
        """Снять ручной бит с пользователя и каскадно с устройств (тем же типом).
        Если активна админская приостановка — сначала закрываем её через exit_pause
        (пересчёт периода по факту), затем снимаем биты."""
        client = self.db.get_client(client_id)
        if client is None:
            return []
        notes: list[Notification] = []
        had_admin_pause = (client.pause_active_since
                           and client.pause_mode in (PauseMode.ADMIN_FIXED, PauseMode.ADMIN_OPEN))
        if had_admin_pause:
            # приостановку закрываем здесь, а не модулем: держателям о ней — свой текст
            # («снова активен» после паузы), а слово модуля его от снятия блокировки не отличает
            _, _, _, pause_notes = self.exit_pause(client_id, auto=False)
            notes += pause_notes           # друзьям — о снятии паузы (из exit_pause)
        devs = {d.id: d for d in self.db.list_devices(client_id)}
        try:
            res = self.agent.blocks.profile_unblock(client_id, _WORD[int(bit)], notify)
        except ApiError as e:
            if _failed_why(e) is not None:
                return notes
            raise
        return notes + self._profile_notes(res.tell, client, devs, blocked=False)

    # ── Изменение лимитов потребления (с авто-разблокировкой) ────────────────

    def set_device_traffic_limit(self, device_id: int, limit_bytes: int) -> None:
        """Задать/изменить лимит устройства. Если новый лимит выше текущего
        расхода (или снят в безлимит) — снять причину TRAFFIC_USER (свой лимит
        устройства). Каскад пользователя (TRAFFIC_CLIENT) НЕ трогаем."""
        prev = self.db.get_device(device_id)
        if prev is not None and int(prev.traffic_limit) != int(limit_bytes):
            # аудит: снимок старого лимита перед изменением
            self.db.archive_device_quota(device_id, "limit_changed")
        if prev is not None:
            # Парно: проверка лимита считает СУММУ по паре против лимита пары,
            # и разъехавшиеся лимиты строк сделали бы её бессмысленной.
            for peer in self._device_pair(prev):
                self.db.update_device_fields(peer.id, traffic_limit=limit_bytes)
        else:
            self.db.update_device_fields(device_id, traffic_limit=limit_bytes)
        dev = self.db.get_device(device_id)
        if dev is None:
            return
        used = month_used(self._device_pair(dev))         # пара — как в check_traffic_limits
        if (limit_bytes == 0 or used < limit_bytes) and \
                (int(dev.block_reason) & int(DeviceBlock.TRAFFIC_USER)):
            self._device_clear_block(device_id, DeviceBlock.TRAFFIC_USER)
        # снятая метка «over» — чтобы уведомление могло прийти повторно при
        # новом исчерпании после поднятия лимита
        self._forget_traffic_marker(dev.client_id, f"dev_over:{device_id}")
        self._forget_traffic_marker(dev.client_id, f"dev80:{device_id}")

    def set_client_traffic_limit(self, client_id: int, limit_bytes: int) -> None:
        """Задать/изменить тотал-лимит пользователя. Если новый лимит выше текущего
        расхода — снять КАСКАДНУЮ причину (TRAFFIC_CLIENT) с пользователя и устройств.
        Собственный лимит устройства (DeviceBlock.TRAFFIC_USER) НЕ трогаем — его
        снимет только поднятие лимита самого устройства."""
        prev = self.db.get_client(client_id)
        if prev is not None and prev.tg_id == config.ADMIN_ID:
            return                       # пользователь админа не ограничивается (defense-in-depth)
        if prev is not None and int(prev.traffic_limit) != int(limit_bytes):
            # аудит: снимок старой квоты перед изменением
            self.db.archive_quota(client_id, "limit_changed")
        self.db.update_client_fields(client_id, traffic_limit=limit_bytes)
        client = self.db.get_client(client_id)
        if client is None:
            return
        # ОБЕ строки пары и без шлюза — как в check_traffic_limits
        devices = self.db.list_devices(client_id, all_rows=True)
        total = month_used(devices)
        effective = limit_bytes + int(client.bonus_bytes)
        if limit_bytes == 0 or total < effective:
            if int(client.block_reason) & int(ClientBlock.TRAFFIC_CLIENT):
                self._client_clear_block(client_id, ClientBlock.TRAFFIC_CLIENT)
            for dev in devices:
                if int(dev.block_reason) & int(DeviceBlock.TRAFFIC_CLIENT):
                    self._device_clear_block(dev.id, DeviceBlock.TRAFFIC_CLIENT)
            self._forget_traffic_marker(client_id, "cli_over")
            self._forget_traffic_marker(client_id, "cli80")

    def _forget_traffic_marker(self, client_id: int, marker: str) -> None:
        """Снять одну метку трафик-уведомления (чтобы уведомление могло прийти
        снова после поднятия лимита и повторного исчерпания)."""
        self.db.remove_traffic_notified(client_id, marker)
