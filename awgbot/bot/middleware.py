"""
middleware.py — охрана на входе. Бот реагирует только на whitelist:
админ (из конфига) + активные пользователи (из БД). Одно место вместо проверок
в каждом хендлере.

Особый случай: /start {invite_code} и /code от НЕизвестного пропускаем — иначе
активация невозможна (пользователя ещё нет в whitelist). Всё прочее от чужих —
молчаливый дроп (return без вызова хендлера).

Роль и запись пользователя прокидываются в data: data["role"], data["client"].
"""

from __future__ import annotations

import sqlite3
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import Message, TelegramObject, User

from awgbot.agent import access_cache
from awgbot.common import config
from awgbot.agent.enums import ActivationStatus


_PEER_ADMIN_SLOT = -1        # ключ кэша для ADMIN_ID второго сервера: не tg_id, отрицательный не встречается
_PEER_ADMINS_SLOT = -4       # ключ кэша для всех аккаунтов администратора второго сервера
_PEER_SELF_SLOT = -5         # ключ кэша признака «администратор второго сервера — он же администратор этого»


class AccessMiddleware(BaseMiddleware):
    def __init__(self, db, fenced=None, pult=None, admins=None, admin_code=None):
        self.db = db
        self._admins = admins                              # аккаунты Telegram администратора (все привязки)
        self._admin_code = admin_code                      # текст — по форме кода администратора
        self._fenced = fenced                              # кворум: «лишён кворума» (сервисы) — Т-К9 не админу
        self._pult = pult                                  # пульт у основы (сервисы): «бот на техработах» не админу
        self._fenced_told: dict[int, float] = {}

    @staticmethod
    def _ask(fn) -> bool:
        try:
            return bool(fn()) if fn is not None else False
        except Exception:                                 # noqa: BLE001
            return False

    def _fenced_now(self) -> bool:
        return self._ask(self._fenced)

    async def _refuse_fenced(self, event: TelegramObject, uid: int, text: str = "") -> None:
        """Т-К9 (или «бот на техработах», пока пульт у основы): кнопка — всплывашка, сообщение —
        ответ не чаще раза в минуту на человека."""
        import time as _t
        from aiogram.types import CallbackQuery
        from awgbot.bot.texts.reserve import quorum as qt
        text = text or qt.USER_FENCED
        if isinstance(event, CallbackQuery):
            try:
                await event.answer(text, show_alert=True)
            except Exception:                             # noqa: BLE001
                pass
            return
        if isinstance(event, Message):
            now = _t.monotonic()
            if now - self._fenced_told.get(uid, -1e9) < 60:
                return
            self._fenced_told[uid] = now
            try:
                await event.answer(text)
            except Exception:                             # noqa: BLE001
                pass

    def _touch_tg_name(self, client, user: User):
        """Имя Telegram-аккаунта на профиле — для ссылок на человека в текстах.
        Пишем только при изменении: запись сбрасывает кэш ролей."""
        if client is None:
            return None
        name = (user.full_name or user.username or "").strip()[:128]
        uname = (user.username or "").strip()[:64]
        if name and (name != client.tg_name or uname != client.tg_username):
            try:
                self.db.set_tg_identity(client.id, name, uname)
            except sqlite3.IntegrityError as e:
                from awgbot.util import rsvjrn
                if not rsvjrn.is_refusal(e):
                    raise
                return client                              # следование: имя запишет держатель эпохи
            return self.db.get_client(client.id)
        return client

    def _second_admin(self, uid: int) -> bool:
        """Не основной аккаунт администратора: по кэшу ролей, иначе — по его привязкам."""
        hit = access_cache.get(uid)
        if hit is not None:
            return hit[0] == "admin"
        if self._admins is None:
            return False
        try:
            return uid in self._admins()
        except Exception:                                 # noqa: BLE001 — привязки не прочитались: не администратор
            return False

    def _peer_admin_id(self) -> int:
        """ADMIN_ID второго сервера пары (0 — пары нет) — основная его привязка; читается с
        коротким кэшем, как остальные роли, чтобы не ходить в БД на каждый апдейт (тот же
        слот читает фильтр экрана роли)."""
        hit = access_cache.get(_PEER_ADMIN_SLOT)
        if hit is not None:
            return int(hit[1] or 0)
        try:
            pid = int(self.db.reserve_peer_admin_id())
        except Exception:                                 # noqa: BLE001 — таблицы нет (агент)
            pid = 0
        access_cache.put(_PEER_ADMIN_SLOT, "peer_admin", pid)
        return pid

    def _peer_admin_ids(self) -> frozenset[int]:
        """Все аккаунты администратора второго сервера пары: роль узнаётся по любой его
        привязке Telegram, не только по основной (пусто — пары нет); кэш — как у основной."""
        hit = access_cache.get(_PEER_ADMINS_SLOT)
        if hit is not None:
            return hit[1] if isinstance(hit[1], frozenset) else frozenset()
        if not self._peer_admin_id():
            ids: frozenset[int] = frozenset()             # пары нет — второй запрос ни к чему
        else:
            try:
                ids = frozenset(int(x) for x in self.db.reserve_peer_admin_ids())
            except Exception:                             # noqa: BLE001 — таблицы нет (агент)
                ids = frozenset()
        access_cache.put(_PEER_ADMINS_SLOT, "peer_admin", ids)
        return ids

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user: User | None = data.get("event_from_user")
        if user is None:
            return None                                   # нет пользователя — дроп
        chat = data.get("event_chat")
        if chat is not None and getattr(chat, "type", "private") != "private":
            return None                                   # группы и каналы: экраны и файлы туда не ходят

        uid = user.id

        # 1) Админ — полный доступ. Имя его Telegram-аккаунта тоже нужно (он
        #    бывает дарителем) — обновляем не чаще TTL кэша, как у остальных.
        #    Аккаунтов у администратора может быть несколько: основной — число установки,
        #    остальные — его привязки в идентичности.
        if uid == config.ADMIN_ID or self._second_admin(uid):
            data["role"] = "admin"
            data["client"] = None
            if access_cache.get(uid) is None:
                self._touch_tg_name(self.db.get_client_by_tg(uid), user)
                access_cache.put(uid, "admin", None)
            return await handler(event, data)

        # 1б) Админ второго сервера (резерв): его экран в этом боте — только
        #     чтение сведений о паре и ввод аварийного кода. Проверка — до
        #     разбора пользователей: тот же аккаунт пользователем быть не может
        #     (ему отвечает роль); без пары шага нет
        if uid in self._peer_admin_ids() and not access_cache.peer_client_active(uid):
            data["role"] = "peer_admin"
            data["client"] = None
            return await handler(event, data)
        # 1в) Лишённый кворума лидер (кворум резерва): пользователям, гостям и новым по
        #     приглашению — Т-К9; решений бот сейчас не принимает
        if self._fenced_now():
            return await self._refuse_fenced(event, uid)
        # 1г) Пульт у основы (резерв): Telegram бота здесь, пользователи — на резерве, их VPN
        #     работает, а решения этот сервер не пишет (следует) — всем, кроме админа, короткий ответ
        if self._ask(self._pult):
            from awgbot.bot.texts.reserve import pult as pt
            return await self._refuse_fenced(event, uid, pt.USER_MAINTENANCE)

        # 2) Кэш «кто это»: TTL короткий, любая запись в БД сбрасывает его.
        #    Без кэша каждый апдейт стоил 1–3 запроса синхронно в event loop.
        hit = access_cache.get(uid)
        if hit is not None and hit[0] != "stranger":
            role, client, _device = hit
            data["role"] = role
            data["client"] = client
            return await handler(event, data)
        if hit is None:
            cached_stranger = False
        else:
            cached_stranger = True                      # отрицательный кэш: флуд
            client = None                               # посторонних — 0 SQL

        # 3) Профиль из БД: владелец → client; гость →
        #    invited с его собственным гостевым профилем в client
        client = None if cached_stranger else self.db.get_client_by_tg(uid)
        if (client is not None and not client.is_service
                and client.activation_status == ActivationStatus.ACTIVE):
            client = self._touch_tg_name(client, user)
            if client.is_guest:
                access_cache.put(uid, "invited", client)
                data["role"] = "invited"
                data["client"] = client
                return await handler(event, data)
            access_cache.put(uid, "client", client)
            data["role"] = "client"
            data["client"] = client
            return await handler(event, data)

        if not cached_stranger:
            access_cache.put(uid, "stranger", None)     # активация запишет в БД и сбросит

        # 5) Незнакомец: пропускаем только команды активации — /start (холодный
        #    вход или deep-link с кодом) и /code {код}. Любой другой текст —
        #    молчание (не реагируем на случайные сообщения посторонних).
        if isinstance(event, Message) and event.text:
            cmd = event.text.split(maxsplit=1)[0]
            cmd = cmd.split("@", 1)[0]        # /start@BotName → /start (нек. клиенты)
            if cmd in ("/start", "/code"):
                data["role"] = "activation"
                data["client"] = None
                return await handler(event, data)
            # код администратора (выпущен на сервере) — и от незнакомого: первому администратору
            # не с чего начать, кроме него
            if self._admin_code is not None and self._ask(lambda: self._admin_code(event.text)):
                data["role"] = "activation"
                data["client"] = None
                return await handler(event, data)

        # 5) Всё остальное от чужих — молчание
        return None


__all__ = ["AccessMiddleware"]
