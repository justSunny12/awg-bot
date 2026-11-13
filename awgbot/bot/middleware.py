"""
middleware.py — охрана на входе. Бот реагирует только на тех, у кого есть роль:
администратор, администратор второго сервера, пользователь, держатель переданных
устройств. Одно место вместо проверок в каждом хендлере.

Кто это — решает агент (`access.whoami`): участник по аккаунту Telegram, его роли,
свой профиль и профиль-держатель. Ограждение кворумом и пульт у основы — его же
чтения (`reserve.fenced`, `reserve.pult`); имя аккаунта на привязке —
`identity.label_put` от имени самого человека.

Особый случай: /start {invite_code} и /code от НЕизвестного пропускаем — иначе
активация невозможна (пользователя ещё нет в whitelist). Всё прочее от чужих —
молчаливый дроп (return без вызова хендлера).

В data: роль (`role`), профиль прежнего вида для хендлеров (`client`), ответ «кто я»
(`who`) и вид своего профиля (`profile`, bot/screens/profile.py).

Пока не всё, что нужно охране, есть у агента, часть правил приходит от сборки
прежним путём: профиль прежнего вида (`client_of`), аккаунт администратора по
окружению установки (`install_admin` — участника с ролью на свежей установке ещё
может не быть) и аккаунты администратора второго сервера (`peer_admin_id`,
`peer_admin_ids` — роль считается, только пока строка пары есть: гостевому
экземпляру участник с этой ролью приезжает без пары).

Что охрана узнала, бот помнит короткий срок (`bot/agent/who.py`, `cache`); сбрасывает
память агент — точкой «состав доступа изменился». Срок «👤 Меню пользователя»
администратора второго сервера — отметка хранилища бота (`peer_menu`).
"""

from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import Message, TelegramObject, User

from awgbot.agent.enums import ActivationStatus
from awgbot.bot.agent import ids
from awgbot.bot.agent.who import Seen, cache, own_profile, whoami
from awgbot.common import codeform
from awgbot.proto.errors import ApiError

log = logging.getLogger("awgbot.bot")

_PEER_ADMIN_SLOT = -1        # ключ кэша для ADMIN_ID второго сервера: не tg_id, отрицательный не встречается
_PEER_ADMINS_SLOT = -4       # ключ кэша для всех аккаунтов администратора второго сервера
_PEER_SELF_SLOT = -5         # ключ кэша признака «администратор второго сервера — он же администратор этого»


def forget(uid: int) -> None:
    """Забыть, кто такой аккаунт `uid`: он только что сменил роль сам (предъявил код), и следующее
    его событие спросит агента заново, а не возьмёт прежнюю роль из записи охраны."""
    cache.drop(int(uid))


def _reading(uid: int):
    """Область вызовов охраны: от имени того, кто пишет, без ключа события. Ключ события —
    действиям хендлера: чтения его не берут, а запись имени на входе номер его действий не
    сдвигает. Охрана не полагается на внешнюю область и в тестах зовётся без неё."""
    return ids.scope(f"telegram:{int(uid)}", None)


class AccessMiddleware(BaseMiddleware):
    def __init__(self, agent, *, client_of: Callable[[int], Any], install_admin: Callable[[], int] | None = None,
                 peer_admin_id: Callable[[], int] | None = None,
                 peer_admin_ids: Callable[[], frozenset[int]] | None = None,
                 peer_menu: Callable[[int], bool] | None = None,
                 fence: bool = False, pult: bool = False, admin_code: bool = False):
        self.agent = agent                                 # клиент агента сборки
        self._client_of = client_of                        # профиль прежнего вида по номеру (нет — None)
        self._install_admin = install_admin                # аккаунт администратора по окружению установки
        self._peer_admin_id = peer_admin_id                # основная привязка администратора второго сервера
        self._peer_admin_id_set = peer_admin_ids           # все его привязки
        self._peer_menu = peer_menu                        # идёт ли у аккаунта «👤 Меню пользователя» (хранилище бота)
        self._fence = fence                                # кворум: «лишён кворума» — Т-К9 не админу
        self._pult = pult                                  # пульт у основы: «бот на техработах» не админу
        self._admin_code = admin_code                      # текст по форме кода администратора — к активации
        self._fenced_told: dict[int, float] = {}

    @staticmethod
    async def _ask(uid: int, read) -> bool:
        """Чтение ограждения или пульта; не ответило — как «нет» (прежнее правило входа)."""
        try:
            with _reading(uid):
                return bool(await read())
        except Exception:                                 # noqa: BLE001
            return False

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

    def _by_account(self, who, uid: int):
        """Профиль прежнего вида, чья основная привязка Telegram — этот аккаунт (как искал его
        прежний вход): профиль участника по «кто я», если основная привязка — `uid`."""
        pid = who.profile if who.profile is not None else who.holder
        if pid is None:
            return None
        client = self._client_of(int(pid))
        if client is None or client.tg_id is None or int(client.tg_id) != int(uid):
            return None
        return client

    async def _touch_tg_name(self, client, user: User):
        """Имя Telegram-аккаунта на профиле — для ссылок на человека в текстах.
        Пишем только при изменении: запись сбрасывает кэш ролей."""
        if client is None:
            return None
        name = (user.full_name or user.username or "").strip()[:128]
        uname = (user.username or "").strip()[:64]
        if name and (name != client.tg_name or uname != client.tg_username):
            try:
                # своя область без ключа события: запись имени — не действие человека, и номер
                # следующего действия хендлера под ключом события от неё не сдвигается
                with _reading(int(client.tg_id)):
                    await self.agent.identity.label_put("telegram", str(int(client.tg_id)), name, uname)
            except ApiError as e:
                # решения этой базы пишет второй сервер (следование) — имя запишет держатель эпохи
                log.info("доступ: имя аккаунта %s не записано (%s)", int(client.tg_id), e.name)
                return client
            return self._client_of(int(client.id))
        return client

    def _peer_admin(self) -> int:
        """ADMIN_ID второго сервера пары (0 — пары нет) — основная его привязка; читается с
        коротким кэшем, как остальные роли, чтобы не ходить в БД на каждый апдейт (тот же
        слот читает фильтр экрана роли)."""
        hit = cache.get(_PEER_ADMIN_SLOT)
        if hit is not None:
            return int(hit[1] or 0)
        try:
            pid = int(self._peer_admin_id()) if self._peer_admin_id is not None else 0
        except Exception:                                 # noqa: BLE001 — таблицы нет (агент)
            pid = 0
        cache.put(_PEER_ADMIN_SLOT, "peer_admin", pid)
        return pid

    def _peer_admins(self) -> frozenset[int]:
        """Все аккаунты администратора второго сервера пары: роль узнаётся по любой его
        привязке Telegram, не только по основной (пусто — пары нет); кэш — как у основной."""
        hit = cache.get(_PEER_ADMINS_SLOT)
        if hit is not None:
            return hit[1] if isinstance(hit[1], frozenset) else frozenset()
        if not self._peer_admin():
            ids_: frozenset[int] = frozenset()            # пары нет — второй запрос ни к чему
        else:
            try:
                ids_ = frozenset(int(x) for x in self._peer_admin_id_set()) \
                    if self._peer_admin_id_set is not None else frozenset()
            except Exception:                             # noqa: BLE001 — таблицы нет (агент)
                ids_ = frozenset()
        cache.put(_PEER_ADMINS_SLOT, "peer_admin", ids_)
        return ids_

    def _installed_admin(self, uid: int) -> bool:
        return self._install_admin is not None and uid == self._install_admin()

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

        # Кэш «кто это»: TTL короткий, любая запись в БД сбрасывает его.
        # Без кэша каждый апдейт стоил обхода агента.
        hit = cache.get(uid)
        if hit is not None and not isinstance(hit[2], Seen):
            hit = None                                    # запись не охраны входа — как промах
        if hit is not None:
            seen: Seen = hit[2]
        else:
            with _reading(uid):
                seen = Seen(await whoami(self.agent))
        who = seen.who

        # 1) Админ — полный доступ. Имя его Telegram-аккаунта тоже нужно (он
        #    бывает дарителем) — обновляем не чаще TTL кэша, как у остальных.
        #    Аккаунтов у администратора может быть несколько: роль — у участника
        #    по любой его привязке; аккаунт из окружения установки — тоже он.
        if self._installed_admin(uid) or "admin" in who.roles:
            data["role"] = "admin"
            data["client"] = None
            data["who"] = who
            data["profile"] = None
            if hit is None:
                await self._touch_tg_name(self._by_account(who, uid), user)
                cache.put(uid, "admin", None, Seen(who))
            return await handler(event, data)

        # 1б) Админ второго сервера (резерв): его экран в этом боте — только
        #     чтение сведений о паре и ввод аварийного кода. Проверка — до
        #     разбора пользователей: тот же аккаунт пользователем быть не может
        #     (ему отвечает роль); без пары шага нет
        if uid in self._peer_admins() and not (self._peer_menu is not None and self._peer_menu(uid)):
            data["role"] = "peer_admin"
            data["client"] = None
            data["who"] = who
            data["profile"] = None
            return await handler(event, data)
        # 1в) Лишённый кворума лидер (кворум резерва): пользователям, гостям и новым по
        #     приглашению — Т-К9; решений бот сейчас не принимает
        if self._fence and await self._ask(uid, lambda: self.agent.reserve.fenced()):
            return await self._refuse_fenced(event, uid)
        # 1г) Пульт у основы (резерв): Telegram бота здесь, пользователи — на резерве, их VPN
        #     работает, а решения этот сервер не пишет (следует) — всем, кроме админа, короткий ответ
        if self._pult and await self._ask(uid, lambda: self.agent.reserve.pult()):
            from awgbot.bot.texts.reserve import pult as pt
            return await self._refuse_fenced(event, uid, pt.USER_MAINTENANCE)

        # 2) Роль пользователя из кэша
        if hit is not None and hit[0] in ("client", "invited"):
            data["role"] = hit[0]
            data["client"] = hit[1]
            data["who"] = who
            data["profile"] = seen.profile
            return await handler(event, data)
        cached_stranger = hit is not None and hit[0] == "stranger"   # отрицательный кэш: флуд — без обходов

        # 3) Профиль: владелец → client; гость → invited с его собственным
        #    гостевым профилем в client
        client = None if cached_stranger else self._by_account(who, uid)
        if (client is not None and not client.is_service
                and client.activation_status == ActivationStatus.ACTIVE):
            client = await self._touch_tg_name(client, user)
            role = "invited" if client.is_guest else "client"
            with _reading(uid):                           # у держателя — вид его профиля-держателя
                profile = await own_profile(self.agent, who)
            cache.put(uid, role, client, Seen(who, profile))
            data["role"] = role
            data["client"] = client
            data["who"] = who
            data["profile"] = profile
            return await handler(event, data)

        if not cached_stranger:
            cache.put(uid, "stranger", None, Seen(who))     # активация запишет в БД и сбросит

        # 5) Незнакомец: пропускаем только команды активации — /start (холодный
        #    вход или deep-link с кодом) и /code {код}. Любой другой текст —
        #    молчание (не реагируем на случайные сообщения посторонних).
        if isinstance(event, Message) and event.text:
            cmd = event.text.split(maxsplit=1)[0]
            cmd = cmd.split("@", 1)[0]        # /start@BotName → /start (нек. клиенты)
            if cmd in ("/start", "/code"):
                return await self._activation(handler, event, data, who)
            # код администратора (выпущен на сервере) — и от незнакомого: первому администратору
            # не с чего начать, кроме него
            if self._admin_code and codeform.admin_shaped(event.text):
                return await self._activation(handler, event, data, who)

        # 5) Всё остальное от чужих — молчание
        return None

    @staticmethod
    async def _activation(handler, event, data: dict[str, Any], who) -> Any:
        data["role"] = "activation"
        data["client"] = None
        data["who"] = who
        data["profile"] = None
        return await handler(event, data)


__all__ = ["AccessMiddleware", "forget"]
