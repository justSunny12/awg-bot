"""
devices.py — устройства: добавление/удаление с откатом, конфиги, друзья
(держатели), перевыпуск ключей, перепривязка к другому профилю.

Устройства исполняет модуль устройств агента (`self.agent.devices`), код
передачи предъявляется у идентичности (`self.agent.identity.claim`), конфиг
собирает модуль конфигов; здесь — прежние сигнатуры, прежние типы ответа и
прежние слова отказов.
"""
from __future__ import annotations

import logging
from typing import Optional

from awgbot.common import config
from awgbot.agent.devices import model as dm
from awgbot.agent.enums import FriendStatus
from awgbot.domain.services.types import (
    DeviceCreated, FriendActivation, LimitReached, ServiceError,
)
from awgbot.proto.errors import ApiError


log = logging.getLogger("awgbot.services")

_NOT_FOUND = "Устройство не найдено"
_NO_SLOT = "У пользователя нет свободного слота — привязка отклонена"
_REKEY_NO_KEY = "Это устройство создавал не бот — перевыпустить ключи нельзя"


def _why(e: ApiError) -> object:
    return e.data.get("why") if e.name == "failed" else None


class DevicesMixin:
    # ── Устройства ───────────────────────────────────────────────────────────

    def add_device(self, client_id: int, name: str, traffic_limit: int = 0) -> DeviceCreated:
        """Поток 2: генерация ключей → аллокация IP → БД → пир → конфиг (модуль
        агента devices). При сбое применения — откат БД. Предел трафика нового
        устройства — у прежнего слоя: ставится обеим записям пары переезда."""
        client = self.db.get_client(client_id)
        if client is None:
            raise ServiceError("Пользователь не найден")
        try:
            dev = self.agent.devices.add(client_id, name)
        except ApiError as e:
            why = _why(e)
            if why == dm.NO_PROFILE:
                raise ServiceError("Пользователь не найден") from None
            if why == dm.RESTART_PENDING:
                raise ServiceError("Бот ожидает перезапуска после завершения переезда — "
                                   "перезапусти его в меню «🔧 Сервис» и повтори") from None
            if why == dm.NO_SEAT:
                raise LimitReached("Достигнут лимит устройств") from None
            if why == dm.ADDRESS_BUSY:
                raise ServiceError(f"Конфликт при создании устройства, попробуй ещё раз: {e.data.get('via')}") \
                    from None
            if why == dm.CORE:
                raise ServiceError(f"Не удалось применить конфиг на сервере: {e.data.get('via')}") from None
            raise
        if traffic_limit:
            made = self.db.get_device(dev.id)
            for peer in self._device_pair(made) if made is not None else []:
                self.db.update_device_fields(peer.id, traffic_limit=traffic_limit)
        cfg = self.generate_config(dev.id)
        # новое устройство админа: SSH-к-хосту и записи резолвера ставит сам модуль
        # (порт `admin_added` его сборки — `_admin_device_added` ниже)
        return DeviceCreated(device_id=dev.id, address=dev.address, vpn=cfg["vpn"], conf=cfg["conf"])

    def _admin_device_added(self) -> None:
        """Порт `admin_added` модуля устройств — новое устройство админа: набор
        admin4 в файерволе и обратная зона его адреса в записях резолвера админа
        (по ней macOS ищет домен обзора SMB) — сразу, а не с ближайшего такта: человек импортирует конфиг и
        подключается в ту же минуту."""
        self.reconcile_ssh_access()
        try:
            self.smb_tunnel_sync()
        except Exception as e:                           # noqa: BLE001
            log.warning("SMB в туннеле: записи после добавления устройства админа не обновлены: %s", e)

    def remove_device(self, device_id: int, notify: bool = False) -> Optional[int]:
        """Удаление устройства: сервер → БД (в таком порядке, чтобы не осталось
        записи в БД без реального снятия пира).
        Возвращает friend_tg_id, если у устройства был активный друг, иначе None.
        `notify` — держателю «удалено администратором» скажет модуль устройств."""
        dev = self.db.get_device(device_id)
        if dev is None:
            return None
        self._refuse_if_gateway(dev)
        friend_tg = dev.friend_tg_id if dev.friend_status == FriendStatus.ACTIVE else None
        try:
            self.agent.devices.remove(device_id, notify=notify)
        except ApiError as e:
            why = _why(e)
            if why == dm.NO_DEVICE:
                return None
            if why == dm.GATEWAY:
                raise ServiceError(self._TXT_GATEWAY_LOCKED) from None
            if why == dm.CORE:
                raise ServiceError(f"Не удалось снять устройство на сервере: {e.data.get('via')}") from None
            raise
        return friend_tg

    def generate_config(self, device_id: int, *, for_bundle: bool = False) -> dict:
        """Перевыпуск конфига устройства (модуль агента configs). Только для
        устройств, созданных ботом: приватный ключ есть лишь у них. Шлюзу ссылку
        не выдаём: его конфиг едет только внутри конфигурации шлюза (for_bundle)."""
        from awgbot.agent.configs import model as cm
        configs = self.agent.configs
        try:
            cfg = configs.of_gateway(device_id) if for_bundle else configs.of_device(device_id)
        except ApiError as e:
            why = e.data.get("why") if e.name == "failed" else None
            if why == cm.NO_DEVICE:
                raise ServiceError(_NOT_FOUND) from None
            if why == cm.GATEWAY:
                raise ServiceError(self._TXT_GATEWAY_LOCKED) from None
            if why == cm.LATER:
                from awgbot.domain.services.reserve.guest import DEVICE_CONFIG_LATER
                raise ServiceError(DEVICE_CONFIG_LATER) from None
            if why == cm.NO_KEY:
                raise ServiceError(
                    "Это устройство создавал не бот — приватного ключа у него нет, "
                    "выдать ссылку не из чего. Удали его и добавь новое через бота."
                ) from None
            raise
        return {"conf": cfg.conf, "vpn": cfg.vpn}

    def rename_device(self, device_id: int, new_name: str) -> None:
        """Переименование устройства. Имя живёт только в нашей БД: сервер про
        имена не знает, в конфиге пира их нет. Парно — у модуля: иначе отмена
        переезда вернула бы старую строку со старым именем."""
        new_name = new_name.strip()
        if not new_name:
            raise ServiceError("Имя не может быть пустым")
        try:
            self.agent.devices.rename(device_id, new_name)
        except ApiError as e:
            if _why(e) == dm.NO_DEVICE:
                raise ServiceError(_NOT_FOUND) from None
            raise

    # ── Друзья (роль invited): приглашение на управление одним устройством ────

    def make_device_friendly(self, device_id: int) -> str:
        """Помечает СУЩЕСТВУЮЩЕЕ устройство гостевым: выпускает код передачи.
        Возвращает код для пересылки. Требует bot-устройство (у app нет
        ссылки — другу нечего было бы выдать)."""
        return self._handover(device_id)

    def reissue_friend_code(self, device_id: int) -> str:
        """Перевыдать код друга — только пока приглашение не активировано (модуль агента devices)."""
        try:
            return self.agent.devices.handover_regenerate(device_id).code
        except ApiError as e:
            why = _why(e)
            if why == dm.NO_DEVICE:
                raise ServiceError(_NOT_FOUND) from None
            if why == dm.NO_HANDOVER:
                raise ServiceError("Перевыдать код можно только для неактивированного приглашения") from None
            raise

    def _handover(self, device_id: int) -> str:
        try:
            return self.agent.devices.handover(device_id).code
        except ApiError as e:
            why = _why(e)
            if why == dm.NO_DEVICE:
                raise ServiceError(_NOT_FOUND) from None
            if why == dm.GATEWAY:
                raise ServiceError(self._TXT_GATEWAY_LOCKED) from None
            if why == dm.NO_KEY:
                raise ServiceError("Это устройство создавал не бот — передать его нельзя: "
                                   "у бота нет ссылки, которую можно было бы выдать другу") from None
            if why == dm.HELD:
                raise ServiceError("Устройством уже управляет друг") from None
            raise

    def activate_friend(self, code: str, tg_id: int, tg_name: str = "") -> "FriendActivation":
        """Активация кода F… от аккаунта `tg_id` — предъявление у идентичности,
        держателя ставит модуль устройств. Держателем становится профиль этого
        аккаунта: гость (заводится при первом коде, имя — из Telegram) или
        обычный пользователь. Правило одного дарителя: у держателя уже есть
        устройства от другого владельца → отказ other_donor, код не сгорает.
        Админ и своё устройство — отказ. Имя из Telegram — подпись привязки,
        которую заводит предъявление; наборы доступа через шлюзы сводит агент
        после коммита. Что показать — читается после предъявления."""
        from awgbot.agent.identity.model import AWAY
        from awgbot.domain.services.agentwire import acting
        dev = self.db.get_device_by_friend_code(code)
        if dev is None or dev.friend_status != FriendStatus.PENDING:
            return FriendActivation(ok=False, reason="invalid")
        if tg_id == config.ADMIN_ID:
            return FriendActivation(ok=False, reason="already_user")
        try:
            with acting(f"telegram:{int(tg_id)}"):
                self.agent.identity.claim(code, tg_name or "")
        except ApiError as e:
            if e.name != "failed" or _why(e) == AWAY:
                raise
            holder = self.db.get_client_by_tg(tg_id)
            if holder is not None and holder.is_service:
                holder = None
            why = _why(e)
            if why == dm.ADMIN:
                return FriendActivation(ok=False, reason="already_user")
            if why == dm.OWN_DEVICE:
                return FriendActivation(ok=False, reason="own_device", device_id=dev.id,
                                        device_name=dev.name, holder=holder)
            if why == dm.OTHER_DONOR:
                return FriendActivation(ok=False, reason="other_donor", device_id=dev.id,
                                        device_name=dev.name, holder=holder,
                                        donor=self.db.get_client(int(e.data["profile"])),
                                        held=self.db.list_held_devices(holder.id) if holder is not None else [])
            return FriendActivation(ok=False, reason="invalid")
        now = self.db.get_device(dev.id)
        holder = self.db.get_client(now.holder_client_id) if now is not None and now.holder_client_id else None
        return FriendActivation(ok=True, reason="ok", device_id=dev.id, device_name=dev.name,
                                holder=holder, donor=self.db.get_client(dev.client_id),
                                held=self.db.list_held_devices(holder.id) if holder is not None else [])

    def rekey_device(self, device_id: int) -> None:
        """Перевыпустить ключи устройства: прежний конфиг у людей перестаёт
        работать, имя и адрес те же. Нужно, когда устройство уходит от
        держателя к другому владельцу: иначе прежний держатель сохранил бы
        доступ по чужому теперь устройству. У пары — каждому пиру свои ключи;
        отказ на втором возвращает прежние первому (модуль)."""
        try:
            self.agent.devices.rekey(device_id)
        except ApiError as e:
            raise self._rekey_refusal(e) from None

    def _rekey_refusal(self, e: ApiError) -> Exception:
        why = _why(e)
        if why == dm.NO_DEVICE:
            return ServiceError(_NOT_FOUND)
        if why == dm.GATEWAY:
            return ServiceError(self._TXT_GATEWAY_LOCKED)
        if why == dm.NO_KEY:
            return ServiceError(_REKEY_NO_KEY)
        if why == dm.CORE:
            return ServiceError(f"Не удалось перевыпустить ключи на сервере: {e.data.get('via')}")
        return e

    def reassign_device(self, device_id: int, new_client_id: int,
                        add_slot: bool = False, notify: bool = False) -> dict:
        """Перепривязка устройства к пользователю (модуль агента devices). Если
        add_slot — заодно поднимаем лимит на 1 (когда у получателя не было
        свободного слота). Возвращает данные об обеих сторонах:
          name, donor{tg_id,count,limit}, recipient{tg_id,count,limit},
          added_slot. `notify` — получателю, прежнему владельцу и прежнему
          держателю скажет модуль устройств."""
        dev = self.db.get_device(device_id)
        try:
            moved = self.agent.devices.move(device_id, new_client_id, add_slot, notify=notify)
        except ApiError as e:
            why = _why(e)
            if why == dm.NO_PROFILE:
                raise ServiceError("Пользователь не найден") from None
            if why == dm.NO_SEAT:
                raise LimitReached(_NO_SLOT) from None
            raise self._rekey_refusal(e) from None
        donor = self.db.get_client(moved.donor.profile) if moved.donor is not None else None
        client = self.db.get_client(new_client_id)
        return {
            "name": dev.name,
            "added_slot": moved.slot_added,
            "donor": None if moved.donor is None else {
                "tg_id": donor.tg_id if donor is not None else None,
                "count": moved.donor.used, "limit": moved.donor.limit,
            },
            "recipient": {
                "tg_id": client.tg_id if client is not None else None,
                "count": moved.recipient.used, "limit": moved.recipient.limit,
            },
            # прежний держатель (если был и не стал владельцем) — ему сказать
            "holder_tg": dev.holder_tg_id if moved.holder is not None else None,
        }
