"""attn.py — есть ли у шлюза свой канал к администратору и сколько событий ждёт его без канала.

Свой канал — бот шлюза включён, и администратор в нём активирован: бот не может первым писать
тому, кто его не запускал, поэтому активацию отмечает только то, что доказывает диалог, — `/start`
администратора, удачная первая панель, доставка события на его аккаунт. Отметка хранится парой
«бот — аккаунты» (ключ — поставщик и номер бота из токена). Снимать её не нужно: смена бота, «без
бота» и смена привязок администратора сами дают несовпадение — отметка прежнего бота или прежних
аккаунтов нынешнему не подходит.

Без своего канала сервер видит число ждущих событий шлюза (`attn` снимка новой формы) — без
содержания; со своим каналом поля в снимке нет вовсе (и когда бот временно не на связи: тогда
работает письмо по эскалации). Показ ждущих в терминале шлюза меняет число — снимок серверу уходит
сразу, а не тактом монитора.
"""
from __future__ import annotations

import json
import logging
from typing import Annotated, Callable, Final, Protocol

from awgbot.agent.identity.model import Participant
from awgbot.agent.kernel import state, storebase
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.notify.eventq.api import Api as EventqApi
from awgbot.agent.notify.eventq.model import PAGE, Area, Count, Entry, Seq, Waiting
from awgbot.common import idwire
from awgbot.common.gwchan import gwsnapshot
from awgbot.proto.types import Max, Min

log = logging.getLogger("awgbot.gateway")

KEY: Final = "gw_admin_active"                 # {"<поставщик>:<номер бота>": [аккаунты администратора]}
FIRST_PANEL_KEY: Final = "gw_first_panel_sent"   # прежняя отметка «диалог есть» — без бота и аккаунта
ADMIN: Final = "admin"
ATTN_MAX: Final = gwsnapshot.ATTN_MAX          # потолок числа в снимке — тот же, что принимает сервер
BOTS_MAX: Final = 4                            # ботов в отметке — не больше (последние; нынешний — последним)
ACCOUNTS_MAX: Final = idwire.MAX * 2           # аккаунтов на бота — не больше (последние)


class Admin(Protocol):
    def admin(self) -> Participant | None: ...


class Counter(Protocol):
    def waiting_count(self, role: str = ...) -> int: ...


def bot_number(token: str) -> str:
    """Номер бота — начало токена до двоеточия (его же называет поставщик в ответе о боте); токена
    нет или он не того вида — пусто: бота нет."""
    head = str(token or "").strip().split(":", 1)[0]
    return head if head.isascii() and head.isdigit() and len(head) <= 20 else ""


class Attn:
    def __init__(self, kernel: Kernel, *, identity: Admin, events: Counter, token: Callable[[], str],
                 push: Callable[[], None] | None = None) -> None:
        """`token` — токен бота из настроек процесса (пусто — бота нет); `push` — снимок серверу
        сейчас (клиент канала процесса), не назван — уйдёт тактом монитора."""
        self._db: Final = storebase.Store(kernel)
        self._identity: Final = identity
        self._events: Final = events
        self._token: Final = token
        self._push: Final = push

    # ── отметка ──────────────────────────────────────────────────────────────

    def _bot(self) -> str:
        number = bot_number(self._token())
        return f"{idwire.PROVIDER}:{number}" if number else ""

    def _marks(self) -> dict[str, list[int]]:
        try:
            raw = json.loads(state.get(self._db.conn(), KEY) or "{}")
        except ValueError:
            return {}
        if not isinstance(raw, dict):
            return {}
        return {str(k): [int(a) for a in v if isinstance(a, int) and not isinstance(a, bool)]
                for k, v in raw.items() if isinstance(v, list)}

    def _accounts(self) -> list[int]:
        """Нынешние аккаунты администратора у поставщика бота — по порядку привязок."""
        who = self._identity.admin()
        if who is None:
            return []
        return [int(b.subject) for b in who.bindings if b.provider == idwire.PROVIDER and str(b.subject).isdigit()]

    def own_channel(self) -> bool:
        """Свой канал есть: бот включён и его отметка называет хоть один нынешний аккаунт
        администратора."""
        bot = self._bot()
        if not bot:
            return False
        marked = set(self._marks().get(bot, ()))
        return bool(marked and marked & set(self._accounts()))

    def mark(self, account: int) -> bool:
        """Диалог с аккаунтом в нынешнем боте доказан. Ответ — записана ли новая отметка."""
        bot, account = self._bot(), int(account)
        if not bot or account <= 0 or account in self._marks().get(bot, ()):
            return False                                  # без замка записи: зовут на каждую доставку
        with self._db.tx(immediate=True):
            marks = self._marks()
            have = marks.pop(bot, [])
            if account in have:
                return False
            marks[bot] = (have + [account])[-ACCOUNTS_MAX:]
            keep = dict(list(marks.items())[-BOTS_MAX:])        # нынешний бот — последним
            state.put(self._db.conn(), KEY, json.dumps(keep))
        log.info("gateway: диалог в боте шлюза отмечен — аккаунт %s", account)
        return True

    def adopt(self) -> bool:
        """Перенос прежней отметки «диалог есть»: она ставилась нынешнему боту и основной привязке
        администратора — отметка для них, прежний ключ прочь. Бота или привязки нет — ключ
        остаётся (перенести не на что). Ответ — перенесено ли."""
        with self._db.tx(immediate=True):
            if (state.get(self._db.conn(), FIRST_PANEL_KEY) or "") != "1":
                return False
            accounts = self._accounts()
            if not self._bot() or not accounts:
                return False
            self.mark(accounts[0])
            state.put(self._db.conn(), FIRST_PANEL_KEY, "")
        log.info("gateway: отметка первой панели перенесена в отметку активации администратора")
        return True

    # ── счётчик ──────────────────────────────────────────────────────────────

    def field(self) -> int | None:
        """Поле `attn` снимка: число ждущих администратора событий, чей срок не вышел; при своём
        канале — `None` (поля нет)."""
        if self.own_channel():
            return None
        return min(self._events.waiting_count(ADMIN), ATTN_MAX)

    def shown(self) -> None:
        """Ждущие показаны в терминале и подтверждены: число в снимке сменилось — серверу сейчас."""
        if self._push is None or self.own_channel():
            return
        try:
            self._push()
        except Exception as e:                            # noqa: BLE001 — отправка не роняет подтверждение
            log.warning("gateway: снимок после показа ждущих событий не поставлен: %s", e)


class Shown:
    """Очередь глазами терминала шлюза — та же, что у модуля `notify.eventq`; подтверждённый показ
    ждущих двигает счётчик снимка."""

    def __init__(self, inner: EventqApi, attn: Attn) -> None:
        self._q: Final = inner
        self._attn: Final = attn

    def recent(self, last: Count = 20, area: Area = "", before: Annotated[int, Min(0)] = 0) -> list[Entry]:
        return self._q.recent(last, area, before)

    def pending(self, area: Area = "") -> Waiting:
        return self._q.pending(area)

    def ack(self, seqs: Annotated[list[Seq], Min(1), Max(PAGE)]) -> int:
        done = self._q.ack(seqs)
        if done:
            self._attn.shown()
        return done
