"""eventq.py — общие слова очереди событий: адресат, исходы доставки, состояния строки.

Этими словами говорят агент (ядро очереди `agent/kernel/events`, модуль подписчиков
`agent/notify/eventq`) и интерфейс-подписчик (бот) — по проводу. Строка очереди и пачка
подписчику — типы договора `agent/notify/eventq/model.py` (бот договор модуля импортирует
вправе); здесь только то, что нужно ядру агента, которое договоров модулей не импортирует.

Событие в очереди — строка на адресата: одно событие для двух ролей лежит двумя строками с
общим номером события (`eid`), у каждой свой исход доставки. Адресат — роль и участник;
участник не назван — «держатели роли на момент доставки» (администратора могли сменить между
выпуском и доставкой — событие получит нынешний).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.proto.types import Min

# роли адресатов событий (те же имена, что роли участников у `access`)
Role = Literal["admin", "user", "holder"]

# исходы доставки, которые называет подписчик
Outcome = Literal["delivered", "failed_network", "failed_other"]
DELIVERED: Final = "delivered"                    # дошло хотя бы по одной привязке адресата
FAILED_NETWORK: Final = "failed_network"          # канал не ответил: событие ждёт дальше
FAILED_OTHER: Final = "failed_other"              # адресату в этом канале не доставить вовсе
OUTCOMES: Final = (DELIVERED, FAILED_NETWORK, FAILED_OTHER)

# состояния строки очереди
State = Literal["new", "acked", "failed", "expired", "replaced"]
NEW: Final = "new"                                # ждёт подтверждения или срока
ACKED: Final = "acked"                            # подтверждена подписчиком
FAILED: Final = "failed"                          # доставить нельзя
EXPIRED: Final = "expired"                        # срок жизни вышел раньше доставки
REPLACED: Final = "replaced"                      # вытеснена более поздним событием своей нити
STATES: Final = (NEW, ACKED, FAILED, EXPIRED, REPLACED)

# ответ приёма события другой установки (шлюза) в очередь сервера: строка легла; такой ключ повтора источника уже
# был — строки не прибавилось; такое же событие (имя и ключ «один раз» в пространстве источника) ещё ждёт —
# строка не легла, ключ повтора не запомнен; у источника и так ждёт потолок строк — не легла, источник пришлёт позже
Adopted = Literal["put", "known", "same", "full"]

# подписчик очереди: интерфейс Telegram, терминал, сервер (у шлюза: уведомления администратору едут серверу — `gw.notes`)
Channel = Literal["telegram", "cli", "server"]
Urgency = Literal["critical", "normal", "silent"]


@dataclass(frozen=True)
class To:
    """Адресат события: роль и участник (`None` — держатели роли на момент доставки)."""

    role: Role
    participant: Annotated[int, Min(1)] | None = None
