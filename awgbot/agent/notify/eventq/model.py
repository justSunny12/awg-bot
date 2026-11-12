"""model.py — типы договора модуля notify.eventq: события очереди глазами терминала.

Строка очереди наружу идёт без полей события: слова о нём — только простая
форма его шаблона (поля бывают именами, адресами и номерами, и что из них
показать человеку, решает шаблон). Событие без шаблона или не по каталогу —
запасной строкой с именем.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.proto.types import Max, Min, Moment

PAGE: Final = 50                                  # строк за вызов: текст события — до 4096 знаков, строка провода — до 1 МБ
TEXT_MAX: Final = 4096                            # предел сообщения интерфейса: длиннее шаблоны не пишут

Seq = Annotated[int, Min(1)]
Name = Annotated[str, Min(1), Max(128)]
Area = Annotated[str, Max(32)]
Count = Annotated[int, Min(1), Max(PAGE)]
Role = Literal["admin", "peer_admin", "user", "holder"]
Urgency = Literal["critical", "normal", "silent"]
# снято по сроку — и строка, чей срок вышел, а очередь её ещё не сняла (её снимает забор интерфейса)
State = Literal["new", "acked", "failed", "expired", "replaced"]
Text = Annotated[str, Max(TEXT_MAX)]


@dataclass(frozen=True)
class Entry:
    """Строка очереди: событие одному адресату. `by` — подписчик, подтвердивший доставку
    (имя подписчика, у терминала — `cli`) или назвавший адресата недоставимым; пусто — никто. `mailed` — по
    событию ушло письмо. `text` — простая форма шаблона."""
    seq: Seq
    at: Moment
    name: Name
    role: Role
    pid: Annotated[int, Min(0)]
    urgency: Urgency
    state: State
    by: Annotated[str, Max(32)]
    mailed: bool
    text: Text


@dataclass(frozen=True)
class Waiting:
    """Ждущие события администратора по порядку выпуска: первые `PAGE` и сколько ещё за ними."""
    items: Annotated[tuple[Entry, ...], Max(PAGE)]
    more: Annotated[int, Min(0)]
