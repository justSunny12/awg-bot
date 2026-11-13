"""
clients.py — инвайты и пользователи: создание, активация, апгрейд гостя,
запись админа как пользователя.

Профили исполняет модуль профилей агента (`self.agent.users`), приглашение
предъявляется у идентичности (`self.agent.identity.claim`); здесь — прежние
сигнатуры, прежние типы ответа и прежние слова отказов. Срок подписки и предел
трафика нового профиля задаёт сама операция создания — той же транзакцией, что и
профиль.
"""
from __future__ import annotations

import secrets
import string
from typing import Optional

from awgbot.common import config
from awgbot.agent.enums import FriendStatus
from awgbot.agent.identity.model import PREFIX
from awgbot.agent.users.model import ACTIVE, HAS_ACCESS, NO_PROFILE, SERVICE
from awgbot.domain.services.types import (
    ActivationResult, ClientCreated, DeviceCreated, GuestUpgrade, ServiceError,
)
from awgbot.proto.errors import ApiError


def _why(e: ApiError) -> object:
    return e.data.get("why")


class ClientsMixin:
    # ── Инвайты / пользователи ───────────────────────────────────────────────

    # Формат инвайт-кода: префикс (C=пользователь / F=друг) + 11 символов [A-Za-z0-9].
    # Всего 12. Префикс определяет тип при активации — без сверки по таблицам.
    _CODE_ALPHABET = string.ascii_letters + string.digits   # 62 символа
    _CODE_BODY_LEN = 11

    def _gen_code_body(self) -> str:
        return "".join(secrets.choice(self._CODE_ALPHABET) for _ in range(self._CODE_BODY_LEN))

    def set_device_limit(self, client_id: int, new_limit: int, notify: bool = False) -> int:
        """Лимит устройств профиля; возвращает занятые места — для итога, который
        остаётся за обработчиком. `notify` — тумблер «уведомить» экрана правки:
        владельцу о смене числа скажет модуль профилей."""
        used = self.db.count_devices(client_id)
        try:
            self.agent.users.limit_put(client_id, int(new_limit), notify=notify)
        except ApiError as e:
            if _why(e) != NO_PROFILE:                   # профиля нет — записывать некуда, как прежде
                raise
        return used

    def delete_client_with_devices(self, client_id: int) -> dict:
        """Удалить профиль вместе с устройствами: {failed: имена устройств,
        чей пир не снялся, removed: [(tg держателя | None, устройство)], n}.
        Пир не снялся с сервера — профиль НЕ удаляем: доступ работал бы, а
        записи, по которой его найти, не стало бы. Держателям снятых говорит
        сама операция удаления (событием); `removed` — прежняя форма ответа,
        устройства для неё читаются до удаления."""
        devices = self.db.list_devices(client_id)
        try:
            res = self.agent.users.remove(client_id)
        except ApiError as e:
            if _why(e) == NO_PROFILE:
                return {"failed": [], "removed": [], "n": len(devices)}
            if _why(e) == SERVICE:
                raise ValueError("Нельзя удалить служебного пользователя") from e
            raise
        by_id = {d.id: d for d in devices}
        removed = [(d.friend_tg_id if d.friend_status == FriendStatus.ACTIVE else None, d)
                   for d in (by_id.get(r.device) for r in res.gone) if d is not None]
        failed = [by_id[k].name for k in res.kept if k in by_id]
        return {"failed": failed, "removed": removed, "n": len(devices)}

    def create_client(self, name: str, device_limit: int, period_kind: str,
                      traffic_limit: int = 0) -> ClientCreated:
        """Профиль, его первый период и предел трафика — одной операцией модуля профилей
        (срок и предел он задаёт модулями подписок и трафика той же транзакцией)."""
        if period_kind not in config.PERIOD_CHOICES:
            raise ServiceError(f"Неизвестный период: {period_kind}")
        from awgbot.agent.subscription.model import KIND
        from awgbot.domain.services.subscription.notes import end_of
        from awgbot.proto.types import Bytes
        try:
            created = self.agent.users.create(name, device_limit, period_kind, Bytes(int(traffic_limit)))
        except ApiError as e:
            if e.name == "failed" and _why(e) == KIND:
                raise ServiceError(f"Неизвестный период: {period_kind}") from None
            raise
        cid = int(created.profile.id)
        return ClientCreated(client_id=cid, invite_code=created.invite.code,
                             period_end=end_of(self.agent.subscription.get(cid).end))

    def activate_client(self, invite_code: str, tg_id: int) -> ActivationResult:
        """Предъявить приглашение от аккаунта `tg_id` — один вызов идентичности:
        держатель переданных устройств становится владельцем, наборы доступа
        через шлюзы сводит агент после коммита. Что переехало и от кого
        (`upgrade`), читается до предъявления — его ответ этого не несёт.
        Решения базы пишет второй сервер пары — отказ наверх, как и прежде."""
        from awgbot.agent.identity.model import AWAY
        from awgbot.domain.services.agentwire import acting
        existing = self.db.get_client_by_tg(tg_id)
        if existing is not None and not existing.is_service and not existing.is_guest:
            return ActivationResult(ok=False, reason="already_has_access", client=existing)
        if not str(invite_code or "").startswith(PREFIX["profile"]):
            return ActivationResult(ok=False, reason="invalid")   # код передачи устройства — не приглашение
        guest = existing if existing is not None and existing.is_guest else None
        held = self.db.list_held_devices(guest.id) if guest is not None else []
        donor = self.db.get_client(held[0].client_id) if held else None
        try:
            with acting(f"telegram:{int(tg_id)}"):
                claimed = self.agent.identity.claim(invite_code)
        except ApiError as e:
            if e.name != "failed" or _why(e) == AWAY:
                raise
            if _why(e) == HAS_ACCESS:
                return ActivationResult(ok=False, reason="already_has_access",
                                        client=self.db.get_client_by_tg(tg_id))
            return ActivationResult(ok=False, reason="invalid")
        upgrade = GuestUpgrade(donor=donor, moved=held) if guest is not None else None
        return ActivationResult(ok=True, reason="ok", client=self.db.get_client(claimed.target),
                                upgrade=upgrade)

    def regenerate_invite(self, client_id: int) -> str:
        """Перевыпуск инвайта для pending-пользователя (потерял ссылку до активации)."""
        try:
            return self.agent.users.invite(client_id).code
        except ApiError as e:
            if _why(e) == NO_PROFILE:
                raise ServiceError("Пользователь не найден") from e
            if _why(e) == ACTIVE:
                raise ServiceError("Пользователь уже активирован — инвайт не нужен") from e
            raise

    # ── запись админа как пользователя ───────────────────────────────────────

    def ensure_admin_client(self) -> int:
        """Гарантирует существование записи админа как пользователя (он тоже юзер VPN).
        Бессрочная (period_end NULL), безлимит (device_limit 0), сразу active,
        привязана к ADMIN_ID. Опознаётся по tg_id == ADMIN_ID (без новой колонки),
        скрыта из списка пользователей. Идемпотентно — зовётся при старте.
        Профиля нет — сначала роль администратора участнику этого аккаунта, затем
        профиль ему заводит модуль профилей (без приглашения: профиль сразу активен)."""
        admin = config.ADMIN_ID
        existing = self.db.get_client_by_tg(admin)
        if existing is not None:
            self._admin_role_sync(admin)
            return existing.id
        self._admin_role_sync(admin)
        return int(self.agent.users.admin_ensure().id)

    def _admin_role_sync(self, admin: int) -> None:
        """Роль администратора и привязка терминала — участнику из окружения установки
        (свежая база, смена администратора перенастройкой). Решения этой базы сейчас пишет
        вторая сторона (пользователи у резерва, гостевой экземпляр) — не трогаю: роль
        приехала вместе с данными, а разойдётся с окружением — поправит старт после возврата."""
        from awgbot.util import rsvjrn
        try:
            self.db.admin_sync(admin)
        except Exception as e:                            # noqa: BLE001 — отказ базы приходит IntegrityError
            if not rsvjrn.is_refusal(e):
                raise

    _ADMIN_BOOTSTRAP_KEY = "admin_bootstrap_device"

    def bootstrap_admin_device(self) -> Optional["DeviceCreated"]:
        """Первое устройство админа заводим САМИ, ровно один раз.

        Прямое следствие карантина: пир, созданный в обход бота, больше не
        усыновляется, а становится тревогой. Значит взять доступ «снаружи» —
        приложением или руками в конфиге — больше нельзя, а он нужен: админ
        ходит в Telegram через этот же VPN, и без устройства он не достучится
        до бота, чтобы завести себе устройство. Замкнутый круг размыкаем здесь.

        Ровно один раз, и по двум признакам сразу: метка в state И отсутствие
        устройств. Метка одна не годится для уже работающих установок (её там
        нет, а устройства есть — получили бы лишнее). Отсутствие устройств одно
        не годится для админа, который СОЗНАТЕЛЬНО удалил у себя всё: бот
        возвращал бы удалённое на каждом рестарте.

        Метку ставим только после успеха: не поднялся awg — повторим на
        следующем старте, а не потеряем бутстрап навсегда.
        """
        if self.db.get_state(self._ADMIN_BOOTSTRAP_KEY) == "1":
            return None
        cid = self.ensure_admin_client()
        if self.db.count_devices(cid):
            self.db.set_state(self._ADMIN_BOOTSTRAP_KEY, "1")   # уже есть — считаем сделанным
            return None
        created = self.add_device(cid, "Админ")
        self.db.set_state(self._ADMIN_BOOTSTRAP_KEY, "1")
        return created

    def admin_client(self):
        """Запись админа как пользователя (или None, если ещё не создана)."""
        return self.db.get_client_by_tg(config.ADMIN_ID)

    def has_free_slot(self, client_id: int) -> bool:
        client = self.db.get_client(client_id)
        if client is None:
            return False
        if client.device_limit == 0:            # 0 = безлимит
            return True
        return self.db.count_devices(client_id) < client.device_limit
