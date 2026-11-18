"""serves.py — исполнения портов соседей переходным пакетом. Привязку ставит блок `roles.upgrade42()`.

Сервер: `slots.ForeignHello` (приветствие чужой формы — стук шлюза 4.2.x), `slots.ForeignUpdate` (кнопка голой
карточки), `slots.Rider` семейства `u42` (слова шлюза 5.0.0 со снимком). Шлюз: `gw.channel.Part` семейства `u42`,
`gw.channel.ForeignServer` (первое слово сервера чужой формы). Каждый класс — тонкий: тело — вызовы хода
(`hod/*`) или стороны шлюза (`gwside/*`), правил в классе нет.
"""
from __future__ import annotations

from typing import Literal, Mapping, Sequence

from awgbot.agent.gw.channel.api import Handler
from awgbot.agent.gw.channel.model import Server
from awgbot.agent.slots.api import ForeignSession
from awgbot.agent.slots.model import SlotId, Version
from awgbot.agent.wire.gwchan.kinds import HelloPart, Json, Kind, Message
from awgbot.agent.wire.gwchan.snapshot import Snapshot
from awgbot.proto.types import Moment, Port


# ── сервер ───────────────────────────────────────────────────────────────────
class ForeignHello:
    """`slots.ForeignHello.take(slot, hello, session) -> bool`. Зовут слоты на каждое приветствие чужой формы с
    нонсом, после записи состояния «чужая линия», до закрытия; ответ — сразу (не ждёт шлюза):
    1. стук записывается всегда (`Member.knock_at` участника или одиночного обновления; проба G2 — нет);
    2. `True` (соединение взято, его ведёт задача `upgrade42.speaker`) — только если слот — участник в `sent`,
       `accepted`, `updating` нынешней фазы gateways (или одиночного обновления), и приветствие не проба;
    3. иначе `False` — слоты закрывают молча (в том числе фаза knock: стук засчитан, слова нет; фаза returning:
       стук — «вернулся»; голый шлюз вне хода; проба G2).
    Исключение внутри — `False` и строка журнала (слоты закроют молча)."""

    def take(self, slot: SlotId, hello: Json, session: ForeignSession) -> bool: ...


class ForeignUpdate:
    """`slots.ForeignUpdate`. `can(slot)` — слот чужой формы (`Channel.other.line is None`), его выпуск известен и
    4.2.x, общий ход не идёт или кончился (`done`, `abandoned`), одиночного по этому слоту нет, выпуск сервера из выпуска
    (`updates.installed().release_build`); иначе `False`. `start(slot)` — одиночное обновление (`why = card`):
    участник `queued`→`sent` сразу, своя фаза knock не нужна (стук и есть вход). Отказы — `ApiError`:
    `busy{why: hod}` (идёт общий ход или возврат), `failed{why: card_running}`, `failed{why: not_42}`
    (выпуск шлюза не 4.2.x или не известен), `failed{why: not_release}` (сервер не на сборке из выпуска)."""

    def can(self, slot: SlotId) -> bool: ...

    def start(self, slot: SlotId) -> None: ...


class Rider:
    """`slots.Rider` семейства `u42`: `family = "u42"`. Сессии — только шлюзов линии сервера (5.x).
    `opened` — ничего (шлюз говорит первым); `word` — слово `u42_state` (прочие слова семейства шлёт сервер,
    от шлюза они — порча: строка журнала, пусто) → ответ по таблице хода, ровно одно слово
    на `waiting`; `snapshot` — ничего; `closed` — отметка конца сессии участника (для `UPDATING_SILENT_S`)."""
    family: Literal["u42"] = "u42"

    def opened(self, slot: SlotId, version: Version) -> Sequence[tuple[Kind, Mapping[str, Json]]]: ...

    def word(self, slot: SlotId, msg: Message) -> Sequence[tuple[Kind, Mapping[str, Json]]]: ...

    def snapshot(self, slot: SlotId, snap: Snapshot) -> None: ...

    def closed(self, slot: SlotId) -> None: ...


# ── шлюз ─────────────────────────────────────────────────────────────────────
class Part:
    """`gw.channel.Part` семейства `u42`, последней в перечне сборки. `name()` — «upgrade42»; `hello()` — пусто
    (поля приветствия у пакета нет); `words()` — `u42_wait`, `u42_ok`, `u42_check`, `u42_back`; `urgent()` — те же
    четыре (от документа не зависят: мимо очереди обработки); `opened(server)` — если есть журнал шлюза
    (`journal.GW`) — `u42_state` его состояния первым словом через `gw.channel.send` (не ушло — повторит
    следующая сессия), отметка начала сессии формы 5.x для самоподтверждения; `closed()` — отметка; `port()` —
    `None`."""

    def name(self) -> str: ...

    def hello(self) -> Mapping[HelloPart, Json]: ...

    def words(self) -> Mapping[Kind, Handler]: ...

    def urgent(self) -> frozenset[Kind]: ...

    def opened(self, server: Server) -> None: ...

    def closed(self) -> None: ...

    def port(self) -> Port | None: ...


class ForeignServer:
    """`gw.channel.ForeignServer.seen(word, at)`: первое подписанное слово сервера чужой формы. Журнала шлюза нет
    или он `returning`/`returned` — ничего. `wire.role42(word)` узнал сервер 4.2.x: нет `seen42_at` — записать
    `at`; есть и `at - seen42_at ≥ SERVER42_GAP_S` — журнал `returning`, `why = server42` (исполнит сторож);
    чужая форма не 4.2.x — ничего. Мгновенная; исключение — строка журнала (сессия канала цела)."""

    def seen(self, word: Json, at: Moment) -> None: ...


__all__ = ["ForeignHello", "ForeignServer", "ForeignUpdate", "Part", "Rider"]
