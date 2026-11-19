"""model.py — типы договора модуля channels.telegram.

У бота установки в Telegram в каждый момент один получатель сообщений: сама установка (опрос)
либо вторая сторона пары (приём на её адресе). Договор говорит словами «чей канал»,
«подготовить», «передать», «забрать»; как это делается в Telegram, знают модуль и интерфейс.
Кому канал положен сейчас, решает пара (автомат права отвечать `right` у `reserve`) — не этот
модуль: он исполняет механизмы и пересказывает слова интерфейса.

Типы обратного направления (агент зовёт бота: `HookInfo`, `AdapterInfo`, `BotIdentity`,
`UiLoaded`, `UiScope`, `Token`) объявлены здесь, а не в `bot/api.py`: агент части бота не
импортирует, бот договор модуля — вправе.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.settings.model import Limits, Setting
from awgbot.proto.types import Hidden, Max, Min, Moment, Net4, Port, SysText

PeerName = Annotated[str, Max(64)]
Epoch = Annotated[int, Min(0)]                           # эпоха решений пары, под которой идёт передача
TakeStep = Annotated[str, Max(16)]                       # шаг пары, который забирает канал: счёт попыток — по шагу
Print = Annotated[str, Min(8), Max(64)]                  # отпечаток ждущей части интерфейса


@dataclass(frozen=True)
class PeerRef:
    """Вторая сторона пары, которой готовится канал."""
    name: PeerName


# ── чей канал по словам Telegram ─────────────────────────────────────────────
# mine — отвечает эта установка; peer — сообщения идут второй стороне; none — получателя нет;
# unknown — интерфейс или Telegram не ответили
Owner = Literal["mine", "peer", "none", "unknown"]


@dataclass(frozen=True)
class Verdict:
    """Чей канал по словам Telegram сейчас. `pending` — сообщений в очереди (`None` —
    неизвестно); `error`, `error_at` — последняя ошибка доставки, названная Telegram."""
    owner: Owner
    pending: Annotated[int, Min(0)] | None = None
    error: SysText = ""
    error_at: Moment | None = None


# ── передача ─────────────────────────────────────────────────────────────────
# ready — вторая сторона может принимать; wait — адреса Telegram ещё не собраны (повторить); failed — вход
# не открыт (`why`: pool — нет адресов Telegram, firewall — вход не открылся, peer — вторая сторона не ответила)
ReadyState = Literal["ready", "wait", "failed"]
ReadyWhy = Literal["pool", "firewall", "peer"]


@dataclass(frozen=True)
class Ready:
    state: ReadyState
    port: Port | None = None
    sources: Annotated[int, Min(0)] = 0
    why: ReadyWhy | None = None


# handed — установка перестала отвечать, последняя пачка подтверждена; idle — и не отвечала; failed —
# `why`: no_adapter — интерфейс не подключён или не ответил, poll_stop — опрос не остановился
HandedState = Literal["handed", "idle", "failed"]
HandedWhy = Literal["", "no_adapter", "poll_stop"]


@dataclass(frozen=True)
class Handed:
    state: HandedState
    why: HandedWhy = ""


# taken — канал снова у этой установки, очередь цела; retry — Telegram или интерфейс не ответили;
# refused — вторая сторона законно держит канал и передача не принудительная
TakenState = Literal["taken", "retry", "refused"]


@dataclass(frozen=True)
class Taken:
    """`tries` — попыток подряд под ключом (эпоха, шаг); `stuck` — это попытка, на которой пора
    сказать человеку (`tell_at` вызова)."""
    state: TakenState
    tries: Annotated[int, Min(0)] = 0
    stuck: bool = False


# ── слово интерфейса об опросе (модуль его не толкует — передаёт паре) ────────
PollWord = Literal["mine", "away"]
# webhook — опрос отказал из-за чужого адреса приёма; webhook_info — ответ на вопрос перед опросом
PollWhy = Literal["", "webhook", "webhook_info"]


# ── сети Telegram ────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Networks:
    """Адреса, с которых Telegram доставляет сообщения: `core` — документированные диапазоны
    Bot API (`DEFAULT_TG_POOL`), `learned` — выученные по анонсам и стуку в порт приёма. `out`
    — куда интерфейс ходит сам (Bot API, `TG_OUT4`)."""
    core: Annotated[tuple[Net4, ...], Max(64)]
    learned: Annotated[tuple[Net4, ...], Max(256)]
    out: Annotated[tuple[Net4, ...], Max(64)]


PoolError = Literal["", "fetch", "parse", "empty"]


@dataclass(frozen=True)
class Pool:
    """Состояние выученного: когда анонсы обновлялись, сколько выучено, код последней неудачи
    (пусто — нет), устарели ли анонсы, какая часть ядра больше не анонсируется."""
    fetched_at: Moment | None
    learned: Annotated[int, Min(0)]
    error: PoolError
    stale: bool
    core_lost: Annotated[tuple[Net4, ...], Max(64)]


# ── адаптер и интерфейс ──────────────────────────────────────────────────────
@dataclass(frozen=True)
class BotIdentity:
    """Кто бот в Telegram: номер, короткое имя и имя профиля — как назвал Telegram."""
    id: Annotated[int, Min(1)]
    username: Annotated[str, Max(64)]
    name: Annotated[str, Max(128)]


# токен бота — секрет на входе: в журнал действий, данные отказа и хранилище идемпотентности не идёт
Token = Annotated[str, Min(20), Max(128), Hidden()]


@dataclass(frozen=True)
class Adapter:
    """Адаптер Telegram установки: `on` — включён (у шлюза «без бота» — нет); `number`,
    `handle`, `name` — бот, как назвал себя после `getMe` (0 и пусто — ещё не называл);
    `connects` — сколько раз интерфейс подключался к этому процессу агента (память процесса,
    растёт с каждым `adapter_up`): сменился — интерфейс перезапущен (он перезапускается
    отдельно от агента)."""
    on: bool
    number: Annotated[int, Min(0)] = 0
    handle: Annotated[str, Max(64)] = ""
    name: Annotated[str, Max(128)] = ""
    connects: Annotated[int, Min(0)] = 0


Mode = Literal["poll", "webhook", "off"]


@dataclass(frozen=True)
class Want:
    """Желаемое Telegram: `poll` — опрашивать; `webhook` — принимать на адресе `url`
    (гостевой экземпляр), `pool` — с каких адресов Telegram ждать сообщения; `off` — не
    принимать (канал у второй стороны). Интерфейс читает на старте (после приёма ждущей части
    интерфейса) и по сигналу `sig_telegram_want_changed`; без ответа не опрашивает."""
    mode: Mode
    url: Annotated[str, Max(256)] = ""
    pool: Annotated[tuple[Net4, ...], Max(320)] = ()


@dataclass(frozen=True)
class HookInfo:
    """Что Telegram говорит о получателе сообщений бота (ответ интерфейса): адрес приёма
    (пусто — нет), очередь, последняя ошибка доставки."""
    url: Annotated[str, Max(256)]
    pending: Annotated[int, Min(0)]
    error: SysText = ""
    error_at: Moment | None = None


# почему бот не назвал себя (`AdapterInfo.why`): refused — Telegram ответил на `getMe` и токен не принял (токен
# отозван или неверен: 401, 404); unreachable — Telegram не ответил (сеть, срок запроса, ответ 5xx)
AdapterWhy = Literal["", "refused", "unreachable"]


@dataclass(frozen=True)
class AdapterInfo:
    """Кто бот в своём канале: поставщик, бот и прошёл ли `getMe` текущего токена.

    Что обязан сказать бот (ответ `Ui.identity`): `getMe` текущего токена прошёл — `ok` истина,
    `bot_id`, `username`, `name` — как назвал Telegram, `why` пусто; не прошёл — `ok` ложь и `why`:
    `refused`, если Telegram ответил и токен не принял, `unreachable`, если Telegram не ответил. По
    `why` смена токена (`adapter_put`) отличает неверный токен (`failed{why: token, check: refused}` —
    установщик просит другой) от непроверенного (`check: unreachable` — «повторить / прервать /
    настроить позже»); `ok` ложь без причины считается непроверенным."""
    provider: Literal["telegram"]
    bot_id: Annotated[int, Min(1)] | None
    username: Annotated[str, Max(64)]
    name: Annotated[str, Max(128)]
    ok: bool
    why: AdapterWhy = ""


# ── часть интерфейса, ждущая бота ────────────────────────────────────────────
# menus — живые меню чатов (пакет резерва, возврат пользователей); all — следы интерфейса для резервной
# копии (в копии — файлом `state/ui.json`). Содержимое части — формат бота (`awg-bot-ui/2`): агент его не
# читает и не разбирает, только держит дескриптором, кладёт в копию и отдаёт обратно
UiScope = Literal["menus", "all"]


@dataclass(frozen=True)
class UiPart:
    """Часть интерфейса ждёт бота: что это за часть и её отпечаток (им бот подтверждает приём)."""
    scope: UiScope
    print: Print


@dataclass(frozen=True)
class UiLoaded:
    """Принятая часть интерфейса: сколько легло; `why` — код отказа (часть не того вида)."""
    menus: Annotated[int, Min(0)]
    marks: Annotated[int, Min(0)]
    snaps: Annotated[int, Min(0)]
    why: Literal["", "format", "scope"]


# ── причины отказов ──────────────────────────────────────────────────────────
NO_PAIR: Final = "no_pair"                               # `failed`: пары нет — передавать канал некому
STALE_EPOCH: Final = "stale_epoch"                       # `failed`: передача названа эпохой, которая уже не действует
NO_ADAPTER: Final = "no_adapter"                         # `failed`: интерфейс не подключён или не ответил
NO_PART: Final = "no_part"                               # `failed`: ждущей части интерфейса с таким отпечатком нет
TOKEN: Final = "token"                                   # `failed`: токен не принят (`check`: shape | refused | unreachable)
# shape — не по форме токена; refused — Telegram токен не принял; unreachable — Telegram с хоста не ответил или бот на
# новом токене не назвал себя за срок (токен не проверен: прежний на место)
TokenCheck = Literal["shape", "refused", "unreachable"]

# ── настройки (ключи остаются под основой `reserve`: файлы установок не переименовываются) ──
# пределы в таблице допустимого не
# названы (с экрана не пишутся) — только вид и нижняя граница, как `max(1, …)` тела
_RSV: Final = "agent/reserve.yaml"
POOL_ASNS: Final = Setting("reserve.tg_pool_asns", (62041, 62014, 59930, 44907, 211157), Limits("list"), _RSV)
POOL_URL: Final = Setting("reserve.tg_pool_url",
                          "https://stat.ripe.net/data/announced-prefixes/data.json?resource=AS{asn}",
                          Limits("str", max=512), _RSV)
POOL_HOURS: Final = Setting("reserve.tg_pool_hours", 24, Limits("int", 1, unit="h"), _RSV)
POOL_MAX: Final = Setting("reserve.tg_pool_max", 256, Limits("int", 1), _RSV)
POOL_LEARN_SYN: Final = Setting("reserve.tg_pool_learn_syn", 3, Limits("int", 1), _RSV)
POOL_STALE_DAYS: Final = Setting("reserve.tg_pool_stale_days", 3, Limits("int", 1, unit="d"), _RSV)
SETTINGS: Final = (POOL_ASNS, POOL_URL, POOL_HOURS, POOL_MAX, POOL_LEARN_SYN, POOL_STALE_DAYS)
