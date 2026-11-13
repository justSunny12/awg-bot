"""ops.py — бот шлюза на сервере: аварийная смена токена (кому можно, проверка «бот
не сервера и не другого шлюза», запись), кто такой бот слота (ответ Telegram по
отпечатку токена, без него — снимок канала).

Токен бота шлюза меняют только аварийно: утёк — отозвали в BotFather. Старый
токен к этому моменту мёртв, бот шлюза из Telegram пропал и сам ничего принять
не может, поэтому смена живёт на сервере («⚙️ Настройки → 🔧 Сервис → 🤖 Токен
бота»), а на шлюз токен везёт канал конфигурации (раздел token документа
конфигурации). Токен может быть и другого бота (тот же утёк целиком, завели
нового) — вся прежняя настройка шлюза остаётся; нельзя только бот сервера AWG и
бот, уже занятый другим шлюзом.

Шлюз может жить и без бота: «убрать бота» — тоже решение администратора на
сервере. Токен уходит из файла окружения, а отметка решения остаётся — по ней
шлюзу новой формы канала едет раздел `bot` «без бота». Новый токен отметку
снимает.

Сам токен лежит в файле окружения установки: читает и пишет его прежний пакет
(порт `Hooks`), модуль в Telegram не ходит.
"""
from __future__ import annotations

import hashlib
import json
from typing import Final, Optional

from awgbot.agent.kernel.clock import Clock
from awgbot.agent.kernel.db import Kernel
from awgbot.agent.kernel.transit import ServiceError
from awgbot.agent.slots.acts.model import BotMe, BotPut
from awgbot.agent.slots.link._ports import Ports, Rec, refuse
from awgbot.agent.slots.link.store import Store, slot_key
from awgbot.agent.slots.model import BOT, NO_SLOT, BotToken, SlotId
from awgbot.common.gwchan import gwsnapshot
from awgbot.common.gwchan.gwcfg import token_print
from awgbot.proto.errors import ApiError

__all__ = ["Token"]

TOKEN_PUSH_KEY = "gw_token_push"     # отпечаток токена, введённого кнопкой: только такой едет шлюзу
BOT_ME_KEY = "gw_bot_me"             # кто такой бот шлюза: username и имя из getMe по токену слота
BOT_OFF_KEY = "gw_bot_off"           # решение администратора «шлюз без бота»: едет разделом bot новой формы


class Token:
    def __init__(self, kernel: Kernel, *, clock: Clock, ports: Ports) -> None:
        self.store: Final = Store(kernel)
        self.clock: Final = clock
        self.p: Final = ports

    # ── аварийная смена токена ──────────────────────────────────────────────
    def replace(self, slot_id: int, token: str) -> None:
        """Новый токен слота — в env ВПС и метка «введён кнопкой»: раздел token
        документа едет только с ним. Токен, лежащий в env с настройки, мог
        устареть (меняли на шлюзе руками) — слать его шлюзу незачем."""
        self.p.h.set_gw_bot_token(token, slot_id)
        with self.store.tx():
            self.store.put(slot_key(TOKEN_PUSH_KEY, slot_id), token_print(token.strip()))
            if self.off(slot_id):
                self.store.put(slot_key(BOT_OFF_KEY, slot_id), "")     # новый токен — решение «без бота» снято
        self.p.h.backup_event(slot_id, "token")

    def off(self, slot_id: int) -> bool:
        """Администратор решил: шлюз слота — без бота."""
        return (self.store.get(slot_key(BOT_OFF_KEY, slot_id)) or "") == "1"

    def turn_off(self, slot_id: int) -> None:
        """Убрать бота шлюза: токен слота — прочь из env сервера (с памятью о том,
        кто этот бот), отметка «введён кнопкой» снята, решение «без бота» записано.
        Шлюзу новой формы канала оно едет разделом документа; шлюз прежней формы
        раздела не получает и своего бота не теряет."""
        self.p.h.forget_gw_bot_token(slot_id)
        with self.store.tx():
            self.store.put(slot_key(TOKEN_PUSH_KEY, slot_id), "")
            self.store.put(slot_key(BOT_ME_KEY, int(slot_id or 1)), "")
            self.store.put(slot_key(BOT_OFF_KEY, slot_id), "1")
        self.p.h.backup_event(slot_id, "token")

    def pushed(self, slot_id: int, token: str) -> bool:
        mark = self.store.get(slot_key(TOKEN_PUSH_KEY, slot_id)) or ""
        return bool(token) and mark == token_print(token.strip())

    def slots(self) -> list[tuple[int, str]]:
        """Шлюзы, которым токен можно довезти каналом (агент не ниже 3.3.0):
        [(слот, «имя (подпись)»)]."""
        return [(gw.id, self.p.h.gw_display(gw)) for gw in self.p.rows.gateways()
                if gw.device_id and not self.p.nb.gwlink_agent_outdated(gw.id)]

    def check(self, slot_id: int, token: str, bot_id: int, username: str) -> Rec:
        """Новый токен (getMe уже ответил — токен живой: bot_id, username)
        годится этому слоту: бот не сервера AWG и не занят другим шлюзом (два
        агента на одном боте перехватывали бы апдейты друг у друга). Бот может
        быть и новым — тогда шлюз продолжит со всей прежней настройкой под
        другим ботом. Нет — ServiceError с причиной словами. Возвращает
        {"new_bot": бот сменился, "username"}."""
        h = self.p.h
        bot = str(bot_id)
        if str(token).split(":", 1)[0] != bot:
            raise refuse("Telegram назвал другого бота, чем в токене", BOT, bot="refused")
        server = self.p.setup.server_token()
        if server and server.split(":", 1)[0] == bot:
            raise refuse("это токен бота сервера AWG — шлюзу нужен свой бот", BOT, bot="server")
        name = str(username or "").lower()
        for gw in self.p.rows.gateways():
            if gw.id == int(slot_id):
                continue
            other_token = h.gw_bot_token(gw.id)
            other_name = str(self.identity(gw.id).get("username") or "").lower()
            if (other_token and other_token.split(":", 1)[0] == bot) or (name and other_name == name):
                raise refuse(f"этот бот уже у шлюза {h.gw_display(gw)} — нужен свой бот для каждого шлюза", BOT,
                             bot="taken")
        old = h.gw_bot_token(slot_id)
        old_name = str(self.identity(slot_id).get("username") or "").lower()
        if old:
            new_bot = old.split(":", 1)[0] != bot
        else:
            new_bot = bool(old_name) and old_name != name
        return {"new_bot": new_bot, "username": str(username or "")}

    # ── кто такой бот шлюза ─────────────────────────────────────────────────
    def token_id(self, slot_id: Optional[int]) -> str:
        token = self.p.h.gw_bot_token(slot_id)
        return hashlib.sha256(token.encode()).hexdigest()[:12] if token else ""

    def identity(self, slot_id: Optional[int]) -> Rec:
        """{'username', 'name'} бота шлюза слота: из кэша getMe по токену, а без
        него — из снимка канала (агент знает своего бота сам). Слот, заведённый
        до того, как токен стал спрашиваться на сервере, иначе остался бы без
        ссылки: токен задаётся при настройке, а меняется только аварийно («🔧 Сервис → 🤖 Токен бота»).
        Пусто — не спрашивали, токен сменился или канал ещё не поднимался."""
        me = self.identity_cached(slot_id)
        if me.get("username"):
            return me
        snap = gwsnapshot.bot_of(self.p.nb.gwlink_snapshot(int(slot_id or 1)))   # снимок любой формы канала
        if isinstance(snap, dict) and snap.get("username"):
            return {"username": str(snap["username"]), "name": str(snap.get("name") or "")}
        return {}

    def identity_cached(self, slot_id: Optional[int]) -> Rec:
        data = self.store.get_json(slot_key(BOT_ME_KEY, int(slot_id or 1)), {})
        if data.get("token_id") != self.token_id(slot_id):
            return {}
        return {"username": str(data.get("username") or ""), "name": str(data.get("name") or "")}

    def set_identity(self, slot_id: Optional[int], username: str, name: str) -> None:
        self.store.put(slot_key(BOT_ME_KEY, int(slot_id or 1)),
                       json.dumps({"username": username, "name": name[:64],
                                   "token_id": self.token_id(slot_id)}, ensure_ascii=False))

    def identity_missing(self) -> list[int]:
        """Слоты, у которых токен есть, а ответа Telegram ещё нет (снимок
        канала не в счёт: ответ по токену точнее и переживает смену агента)."""
        return [g.id for g in self.p.rows.gateways()
                if self.p.h.gw_bot_token(g.id) and not self.identity_cached(g.id)]

    # ── договор ─────────────────────────────────────────────────────────────
    def bot_put(self, slot: SlotId, token: BotToken, me: BotMe | None = None) -> BotPut:
        """Ответа Telegram у модуля нет — его приносит вызывающий (`me`): по нему бот сверяется
        (номер в токене и номер ответа, бот сервера, бот другого слота по номеру и по имени) и
        запоминается, кто он (ссылка карточки — с первого показа). Без ответа бот сверяется по
        номеру в токене. Токен не той формы или не записан — `refused`. Документ с токеном — шлюзу
        сразу, без ожидания такта."""
        if self.p.rows.gateway(int(slot)) is None:
            raise ApiError("failed", {"why": NO_SLOT})
        text = str(token).strip()
        head = text.split(":", 1)[0]
        got: Rec = {}
        try:
            if me is not None:
                got = self.check(int(slot), text, int(me.id), me.username)
            elif head.isdigit():                          # номера нет — токен не той формы: об этом скажет запись
                got = self.check(int(slot), text, int(head), "")
            self.replace(int(slot), text)
        except ServiceError as e:
            data: dict[str, object] = {"bot": "refused", **dict(getattr(e, "data", None) or {})}
            raise ApiError("failed", {"why": BOT, **data, "detail": str(e)}) from None
        if me is not None:
            self.set_identity(int(slot), me.username, me.name)
        self.p.nb.channel_touch()                         # документ с новым токеном — без ожидания такта
        return BotPut(new_bot=bool(got.get("new_bot")), online=bool(self.p.nb.channel_online(int(slot))))

    def join_bot_put(self, slot: SlotId, token: BotToken, me: BotMe | None = None) -> None:
        """Токен бота шлюза при подключении командой — до кода, строки слота может ещё не быть (номер
        нового слота): только в env ВПС. Шлюзу его повезёт документ после верного кода (сопряжение
        помечает токен слота «введён кнопкой»), поэтому ни метки, ни доставки здесь нет; проверки
        «не бот сервера, не бот другого шлюза» при подключении не было и нет. `me` — ответ мессенджера
        по этому токену (спрашивает бот сервера): по нему запоминается, кто этот бот; без ответа —
        не запоминается (спросит такт). Токен не той формы или не записан — `failed{why: bot}`."""
        try:
            self.p.h.set_gw_bot_token(str(token).strip(), int(slot))
        except ServiceError as e:
            raise ApiError("failed", {"why": BOT, "bot": "refused", "detail": str(e)}) from None
        if me is not None:
            self.set_identity(int(slot), me.username, me.name)

    def bot_off(self, slot: SlotId) -> bool:
        """Шлюз слота — без бота (см. `turn_off`); документ «без бота» — шлюзу сразу. Ответ — шлюз
        на связи."""
        if self.p.rows.gateway(int(slot)) is None:
            raise ApiError("failed", {"why": NO_SLOT})
        self.turn_off(int(slot))
        self.p.nb.channel_touch()                         # документ «без бота» — без ожидания такта
        return bool(self.p.nb.channel_online(int(slot)))
