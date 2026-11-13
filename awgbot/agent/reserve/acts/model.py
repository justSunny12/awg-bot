"""model.py — ответы действий раздела «🛟 Резерв»: тумблеры готовности и «Шлюзы для резерва», рычаг
возврата, аварийный код (показ, смена, письмо), «🌐 DNS-запись», приглашение и принятие, код
сопряжения, удаление пары.

Значения — как их отдают тела резерва: причины, которые тела говорят словами (занятость переезда,
пакеты гостевой зоны, итог проверки записи), идут словами; отказ тела словами — `failed{why: said}`
(простой текст) или `failed{why: said_html}` (размечено HTML) со словами в `data.detail`. Слова
рисует бот: эти — как есть.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.agent.reserve.views.model import Host, Iso, Name, Why, Word
from awgbot.proto.types import Max

# Причины отказа `failed` (`data.why`); пары нет — `NO_PAIR` модели модуля
SAID: Final = "said"                                     # тело отказало словами — `data.detail`, простой текст
SAID_HTML: Final = "said_html"                           # то же, слова размечены HTML
UNWRITABLE: Final = "unwritable"                         # файл настроек не разбирается на запись — `data.detail`
NO_CODE: Final = "no_code"                               # аварийного кода нет: пара не подключена
MAIL: Final = "mail"                                     # письмо не ушло — `data.detail`
GONE: Final = "gone"                                     # приглашения нет
FOREIGN: Final = "foreign"                               # кнопка прежнего приглашения: идёт другое

# строка из чата как её прислал человек: код сопряжения, токен провайдера записи, строка приглашения
Text = Annotated[str, Max(4096)]
Code = Annotated[str, Max(64)]                           # аварийный код, как его показывают человеку
MsgRef = Annotated[list[int], Max(2)]                    # [чат, сообщение]; пусто — сообщения нет


@dataclass(frozen=True)
class Toggles:
    """Тумблеры карточки и что о них нужно спросить до действия: есть ли пара и имя второго сервера,
    «Готов быть резервом», «Шлюзы для резерва», рычаг возврата «сразу»; мой РФ-доступ идёт через его
    шлюзы, его — через мои (с какого момента; `None` — не идёт); задан ли провайдер DNS-записи; почему
    пару удалить нельзя (пусто — можно)."""
    paired: bool
    peer: Name
    ready: bool
    rf_mine: bool
    ret_immediate: bool
    rf_use: bool
    rf_peer_use: Iso | None
    dns_set: bool
    unpair_why: Why


@dataclass(frozen=True)
class ReadyPut:
    """Готовность записана: что из пакетов гостевой зоны ставится в фоне (пусто — всё на месте или
    готовность выключена) и что сейчас идёт (переезд или возврат; пусто — ничего)."""
    tools: Why
    busy: Why


@dataclass(frozen=True)
class CodeShown:
    """Аварийный код для показа администратору, подключён ли ящик почты (кнопка письма) и почему код
    новый (пусто — показ прежнего)."""
    code: Code
    email: bool
    why: Why


@dataclass(frozen=True)
class CodeMailed:
    """Аварийный код ушёл письмом: сам код (сообщение с ним дописывается адресом) и адрес ящика."""
    code: Code
    addr: Host


@dataclass(frozen=True)
class DnsCheck:
    """Итог «🧪 Проверить»: прошла ли проверка и её слова — как их говорит тело."""
    ok: bool
    text: Why


@dataclass(frozen=True)
class InviteMsg:
    """Приглашение для его живого сообщения: номер, состояние, срок, адреса подключений, число сессий,
    прежний выпуск и имя сервера, который пытался подключиться, и само сообщение."""
    id: Word
    state: Word
    expires: Iso
    endpoints: list[Host]
    sessions: int
    old_peer_version: Word
    old_peer_name: Name
    msg: MsgRef


@dataclass(frozen=True)
class Invited:
    """Приглашение выпущено: оно, строка приглашения (несёт закрытый ключ линка — показывается один
    раз) и сообщение прежнего приглашения (пусто — его не было)."""
    invite: InviteMsg
    token: Text
    stale: MsgRef


# format — не похоже на код; wait — резерв не подключился; gone — приглашения нет; expired — срок вышел;
# wrong — не совпал (попытки остались); refused — не совпал трижды, приглашение закрыто; ok — верный
PairCodeResult = Literal["format", "wait", "gone", "expired", "wrong", "refused", "ok"]


@dataclass(frozen=True)
class PairCode:
    """Код сопряжения принят к сверке: итог, сколько попыток осталось и приглашение (`None` — без него:
    код не похож на код)."""
    result: PairCodeResult
    left: int
    invite: InviteMsg | None


PairRole = Literal["inviter", "acceptor"]


@dataclass(frozen=True)
class Cancelled:
    """Приглашение или подключение отменено: чьё (пригласившего или принявшего) и его сообщение."""
    role: PairRole
    invite: InviteMsg


@dataclass(frozen=True)
class AcceptInfo:
    """Строка приглашения разобрана: адрес и порт линка пригласившего, его выпуск, предупреждения,
    спросить ли о его более новом выпуске, есть ли у этого сервера шлюз с агентом новой линии."""
    host: Host
    port: int
    version: Word
    warn: list[Why]
    ask_version: bool
    has_gateway: bool


@dataclass(frozen=True)
class Accepting:
    """Подключение к пригласившему начато: его адрес."""
    host: Host


__all__ = [
    "AcceptInfo", "Accepting", "Cancelled", "Code", "CodeMailed", "CodeShown", "DnsCheck", "FOREIGN", "GONE",
    "InviteMsg", "Invited", "MAIL", "MsgRef", "NO_CODE", "PairCode", "PairCodeResult", "PairRole", "ReadyPut",
    "SAID", "SAID_HTML", "Text", "Toggles", "UNWRITABLE",
]
