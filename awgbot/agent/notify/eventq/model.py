"""model.py — типы договора модуля notify.eventq: события очереди глазами подписчика.

Адресат, исходы доставки, состояния строки, подписчики — общие слова `proto/eventq.py` (их же
берёт ядро очереди); здесь — строка очереди, сводка и пачка подписчику, строка для терминала, и
тихие часы уведомлений: ключи объявляет и исполняет очередь (признак `quiet` строки и сводки);
читает и меняет их интерфейс — `settings.get` / `settings.set`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.settings.model import Limits, Setting
from awgbot.proto.eventq import Adopted, Channel, Outcome, Role, State, To, Urgency
from awgbot.proto.events_records import FIELDS_MAX
from awgbot.proto.types import Max, Min, Moment

PAGE: Final = 50                                  # строк за вызов
TEXT_MAX: Final = 4096

Seq = Annotated[int, Min(1)]
Kind = Annotated[str, Min(5), Max(48)]            # имя записи каталога (`evt_…` или `sig_…`)
Variant = Annotated[str, Max(48)]
Area = Annotated[str, Max(32)]
Last = Annotated[int, Min(1), Max(PAGE)]           # сколько последних записей отдать (страница — не больше PAGE)
Text = Annotated[str, Max(TEXT_MAX)]
# источник события — слот шлюза, чьё событие приняла очередь сервера (потолок — как у номера слота `slots`; модуль
# слотов здесь не импортируется); у событий этой установки источника нет
Slot = Annotated[int, Min(1), Max(64)]
SourceKey = Annotated[str, Min(1), Max(64)]       # ключ повтора источника (`adopt`)
# поля события: JSON-объект по схеме каталога (виды — `proto/events_types.py`); разбирает шаблон по виду
FieldsJson = Annotated[str, Max(FIELDS_MAX)]          # тот же предел проверяет выпуск события
# чем событие не сошлось с каталогом: kind — имени нет; variant — варианта нет; to — роль вне audience;
# actions — кнопка вне допустимых; fields — поле не по схеме; показывать запасным шаблоном («stage» снят
# вместе с полем каталога `stage`)
FlawCode = Literal["", "kind", "variant", "to", "actions", "fields"]


@dataclass(frozen=True)
class Event:
    """Строка очереди подписчику-интерфейсу. `eid` — номер события (одно событие двум
    адресатам — две строки с общим `eid`); `fields` — поля события JSON-объектом; `thread` — ключ
    нити (пусто — нет; длиннее 128 знаков очередь сворачивает при выпуске — началом и хэшем, так что
    ключ различает нити и годится для `withdraw`; так же — `live`); `until` — срок жизни; `mailed` — момент письма по этому событию;
    `by_mail` — событие вправе уйти письмом (каталог: эскалация, `mail_now` или `mail_always`, и
    адресат — администратор); `flaw` — чем событие не сошлось с каталогом (показывать запасным
    шаблоном); `actions` — кнопки события из допустимых по каталогу; `live` — ключ обновляемого
    сообщения (пусто — событие шлётся новым сообщением): номер сообщения по ключу держит интерфейс;
    `live_end` — событие закрывает обновляемое сообщение. `quiet` — доставить без звука: считает
    очередь при каждой выдаче (`wait`, `waiting`) — `silent` всегда; `normal` — в окне тихих часов
    по поясу показа; `critical` — никогда (звучит и ночью). `slot` — событие шлюза этого слота, принятое
    очередью сервера (`adopt`; ключи `thread` и `live` такого события уже в пространстве слота); нет — событие
    этой установки."""
    seq: Seq
    eid: Seq
    at: Moment
    kind: Kind
    variant: Variant
    to: To
    urgency: Urgency
    fields: FieldsJson
    thread: Annotated[str, Max(128)] = ""
    until: Moment | None = None
    mailed: Moment | None = None
    by_mail: bool = False
    flaw: FlawCode = ""
    actions: Annotated[tuple[Annotated[str, Max(32)], ...], Max(8)] = ()
    live: Annotated[str, Max(128)] = ""
    live_end: bool = False
    quiet: bool = False
    slot: Slot | None = None


@dataclass(frozen=True)
class Signal:
    """Служебный сигнал клиенту интерфейса (запись каталога `sig_<область>_<что>`): без слов,
    без адресата, без подтверждения. `n` — номер от старта процесса агента: подписчик помнит
    последний и называет его в `wait`. Номера в пределах соединения идут подряд, с единицы от старта
    агента; ответ несёт не больше 256 последних; первый номер ответа больше названного `signal` + 1 —
    сигналы пропущены (подписчик отстал больше кольца либо ответ потерялся): сбросить всю память, как
    после нового привета. Номер живёт до разрыва соединения: клиент сбрасывает свой номер в 0 на
    каждом привете (перезапуск агента всегда рвёт соединение); ответ `wait`, начатого до сброса, номер
    не поднимает."""
    n: Annotated[int, Min(1)]
    name: Kind
    fields: FieldsJson


@dataclass(frozen=True)
class Group:
    name: Annotated[str, Max(32)]                 # группа сводки каталога (`digest`)
    count: Annotated[int, Min(1)]


@dataclass(frozen=True)
class Digest:
    """Сводка после простоя одному адресату от одного источника (`slot` — события шлюза этого слота; нет —
    события этой установки; источники в одну сводку не сводятся): сколько событий в каждой группе; `seqs` —
    строки, которым сводка даёт общий исход; `mailed` — сколько из них уже ушло письмом. `quiet` —
    доставить без звука: правило `Event.quiet` по старшей срочности свёрнутых строк (`silent` <
    `normal` < `critical`) — все `silent` — без звука; есть `normal` — в окне тихих часов по поясу
    показа; есть `critical` — со звуком всегда."""
    to: To
    groups: Annotated[tuple[Group, ...], Max(32)]
    seqs: Annotated[tuple[Seq, ...], Max(5000)]
    mailed: Annotated[int, Min(0)] = 0
    quiet: bool = False
    slot: Slot | None = None


@dataclass(frozen=True)
class Batch:
    """Ответ `wait`: ждущие события по одному, сводки и сигналы."""
    events: Annotated[tuple[Event, ...], Max(PAGE)]
    digests: Annotated[tuple[Digest, ...], Max(64)] = ()
    signals: Annotated[tuple[Signal, ...], Max(256)] = ()


@dataclass(frozen=True)
class Entry:
    """Строка очереди для терминала: без полей, словами — простая форма шаблона (`render.events`).
    `by` — подписчик, подтвердивший доставку или назвавший адресата недоставимым; пусто — никто; `slot` —
    событие шлюза этого слота (`Event.slot`)."""
    seq: Seq
    at: Moment
    kind: Kind
    variant: Variant
    to: To
    urgency: Urgency
    state: State
    by: Annotated[str, Max(32)]
    mailed: bool
    text: Text
    slot: Slot | None = None


@dataclass(frozen=True)
class Waiting:
    """Ждущие события администратора: первые `PAGE` и сколько ещё за ними."""
    items: Annotated[tuple[Entry, ...], Max(PAGE)]
    more: Annotated[int, Min(0)]


# причины отказов
AREA: Final = "area"                              # `failed{why}`: такой области в каталоге нет
CHANNEL: Final = "channel"                        # `invalid{why}`: подписчик не того входа (бот назвал `cli` и наоборот)
FORM: Final = "form"                              # `invalid{why}`: событие шлюза не по форме (`adopt`, `forget`)

# ── настройки: тихие часы уведомлений ────────────────────────────────────────
# Умолчания: тихие часы выключены, 20…7.
# Объявляет агент (исполнение — у очереди: признак `quiet` строки и сводки при выдаче, `wait`, `waiting`). Файл —
# каталога агента, строки исключения раскладки `common/conflayout` (как `notifications.email_fallback`). Шлюзу
# тихие часы не едут: уведомления шлюза выдаёт очередь сервера.
_NOTIF: Final = "agent/notifications.yaml"
QUIET_ON: Final = Setting("quiet_hours.quiet_hours_enabled", False, Limits("bool"), _NOTIF, settable=True)
QUIET_START: Final = Setting("quiet_hours.quiet_hours_start", 20, Limits("int", 0, 23), _NOTIF, settable=True)
QUIET_END: Final = Setting("quiet_hours.quiet_hours_end", 7, Limits("int", 0, 23), _NOTIF, settable=True)
SETTINGS: Final = (QUIET_ON, QUIET_START, QUIET_END)

__all__ = ["AREA", "Adopted", "Area", "Batch", "CHANNEL", "Channel", "Digest", "Entry", "Event", "FORM", "FieldsJson",
           "FlawCode", "Group", "Kind", "Last", "Outcome", "PAGE", "QUIET_END", "QUIET_ON", "QUIET_START", "Role", "SETTINGS",
           "Seq", "Signal", "Slot", "SourceKey", "State", "TEXT_MAX", "Text", "To", "Urgency", "Variant", "Waiting"]
