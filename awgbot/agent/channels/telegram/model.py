"""model.py — типы договора модуля channels.telegram.

Типы обратного направления (агент зовёт бота: `AdapterInfo`, `BotIdentity`, `UiLoaded`, `Token`)
объявлены здесь, а не в `bot/api.py`: агент части бота не импортирует, бот договор модуля — вправе.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.proto.types import Hidden, Max, Min

# отпечаток ждущей части интерфейса: первые 32 знака hex от sha256 содержимого — ровно такой выдаёт агент. Длину
# держит кодек; знаки сверяет тело (`PRINT_FORM`): словарь провода не знает формы по образцу у строки с пределами,
# а отпечаток становится именем файла в каталоге агента — `..` и `/` в нём не должны дойти до пути
Print = Annotated[str, Min(32), Max(32)]
PRINT_FORM: Final = re.compile(r"[0-9a-f]{32}")


# ── адаптер и интерфейс ──────────────────────────────────────────────────────
@dataclass(frozen=True)
class BotIdentity:
    """Кто бот в Telegram: номер, короткое имя и имя профиля — как назвал Telegram."""
    id: Annotated[int, Min(1)]
    username: Annotated[str, Max(64)]
    name: Annotated[str, Max(128)]


# форма токена бота: номер бота (5–20 цифр ASCII), двоеточие, тело — одна у агента и команды установки, та же,
# что у службы хоста (`core/unit/adapter.py`): токен, который пропустил агент, служба хоста не отвергнет формой
TOKEN_FORM: Final = re.compile(r"[0-9]{5,20}:[A-Za-z0-9_-]{20,}")

# токен бота — секрет на входе: в журнал действий, данные отказа и хранилище идемпотентности не идёт
Token = Annotated[str, Min(20), Max(128), Hidden()]


# что бот последним сказал о Telegram (`Adapter.heard`): ok — `getMe` или опрос прошли; refused — Telegram ответил и
# токен не принял; unreachable — Telegram не ответил
Heard = Literal["ok", "refused", "unreachable"]


@dataclass(frozen=True)
class Adapter:
    """Адаптер Telegram установки: `on` — включён (у шлюза «без бота» — нет; на шлюзе — токен положен и юнит
    части бота включён, а не «бот назвал себя»); `number`, `handle`, `name` — бот, как назвал себя после `getMe`
    (0 и пусто — ещё не называл; у положенного токена номер — из токена, имя — прежнее при том же номере).
    `waiting` — токен положен (`adapter_lay`), итога ещё нет: бот на нём не назвал себя этим номером и не сказал,
    что Telegram токен не принял. `refused` — Telegram не принял токен, положенный последним (`adapter_lay`):
    прежний возвращён или адаптер выключен; снимается следующей постановкой и выключением. `heard` — что бот
    последним сказал о Telegram (`Heard`); `None` — не узнать: бот этому процессу ещё не отвечал (или не ответил),
    не подключён (до ближайшего такта монитора — прежнее слово), адаптер выключен."""
    on: bool
    number: Annotated[int, Min(0)] = 0
    handle: Annotated[str, Max(64)] = ""
    name: Annotated[str, Max(128)] = ""
    waiting: bool = False
    refused: bool = False
    heard: Heard | None = None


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
# Часть — следы интерфейса для резервной копии (в копии — файлом `state/ui.json`). Содержимое — формат бота
# (`awg-bot-ui/2`): агент его не читает и не разбирает, только держит дескриптором, кладёт в копию и отдаёт обратно
@dataclass(frozen=True)
class UiPart:
    """Часть интерфейса ждёт бота: её отпечаток (им бот подтверждает приём)."""
    print: Print


@dataclass(frozen=True)
class UiLoaded:
    """Итог приёма части интерфейса ботом: `why` пусто — принята; `format` — часть не того формата."""
    why: Literal["", "format"]


# ── причины отказов ──────────────────────────────────────────────────────────
NO_ADAPTER: Final = "no_adapter"                         # `failed`: интерфейс не подключён или не ответил
NO_FILE: Final = "no_file"                               # `failed`: годного файла токена у службы хоста нет — включать нечем
NO_PART: Final = "no_part"                               # `failed`: ждущей части интерфейса с таким отпечатком нет
TOKEN: Final = "token"                                   # `failed`: токен не принят (`check`: shape | refused | unreachable)
# shape — не по форме токена; refused — Telegram токен не принял; unreachable — Telegram с хоста не ответил или бот на
# новом токене не назвал себя за срок (токен не проверен: прежний на место)
TokenCheck = Literal["shape", "refused", "unreachable"]
