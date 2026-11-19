"""model.py — типы договора gw.channel: канал конфигурации со стороны шлюза.

Форма канала одна (`wire/gwchan/kinds.py`). В `hello` шлюз называет версию своего выпуска; сервер другой линии
отвечает одним типизированным отказом «нужен выпуск X», шлюз — тем же, если в `role` пришла версия сервера другой
линии: сессия закрывается, факт держит `State.need`. Первое слово сервера не формы 5.x (сторона выпуска до 5.0.0)
договор не разбирает: оно уходит поставщику `api.ForeignServer`, если он привязан, и сессия закрывается, как при
порче слова, — `need` пуст.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.proto.types import Bytes, Max, Moment, Net4

Role = Literal["active", "standby"]
Version = Annotated[str, Max(24)]                # X.Y.Z[.P]


@dataclass(frozen=True)
class State:
    """Сессия канала: открыта ли и с какого момента; сопряжение ли это; `need` — вторая сторона другой линии
    выпусков: какой выпуск нужен этой стороне (`None` — линии сошлись, сессии не было или сервер говорил не формой
    5.x); кто из двух должен обновиться — `need_here` (этот шлюз) или нет (сервер)."""
    online: bool
    since: Moment | None
    joining: bool
    need: Version | None
    need_here: bool


@dataclass(frozen=True)
class Server:
    """Что сервер сказал о себе и об этом шлюзе последним `role`: роль слота (сессии не было — `None`), несёт ли
    шлюз трафик пользователей сейчас (роль активная и линк жив — `gw.host.link().alive`), есть ли другие шлюзы
    (`None` — не говорил), имя слота, версия выпуска сервера, бот сервера (короткое имя и подпись; пусто — бота
    сервер не поднял), адреса своей сети в туннеле (только показ)."""
    role: Role | None
    carries: bool
    standby: bool | None
    slot_name: Annotated[str, Max(64)]
    version: Version | None
    bot: Annotated[str, Max(32)]
    bot_name: Annotated[str, Max(64)]
    lan_virtual: tuple[Net4, ...]


@dataclass(frozen=True)
class Traffic:
    """Байты самого канала поверх счётчиков линка: монитор вычитает их из улик выхода наружу. С накладными: каждое
    слово канала в любую сторону прибавляет `MSG_OVERHEAD` к обоим счётчикам."""
    rx: Bytes
    tx: Bytes


# накладные на слово канала поверх строки — заголовки TCP/IP, конверт AWG, встречный ACK, с запасом: без них ответы
# канала серверу и его фиды набегали бы на линке сверх своих строк и сходили бы за трафик пользователей
MSG_OVERHEAD: Final = 200


# отказы `backup_relay`: failed{why}. offline — сессии нет; cut — связь оборвалась посреди передачи (ушло не всё);
# no_answer — все части ушли, а ответа сервера нет (срок `RELAY_WAIT_S` вышел или сессия кончилась): сервер мог
# успеть принять копию и задать вопрос в чате своего бота; big — больше 20 МБ; empty — файл пуст; refused — сервер
# отказал (`data.code` — его код `wire.gwchan.reasons.RstWhy`); gw_backup — резервная копия шлюза прежних версий;
# gw_bundle — файл конфигурации шлюза (конфигурацию шлюз получает только каналом); foreign — не наш файл (бот молчит)
RelayWhy = Literal["offline", "cut", "no_answer", "big", "empty", "refused", "gw_backup", "gw_bundle", "foreign"]
RELAY: Final = "relay"                           # busy{why}: одна передача за раз

# доставки сервера, которые можно просить повторить: свои списки и записи сервисов соседей (фиды VPN-транзита — нет:
# слова, которым шлюз попросил бы их снова, в проводе нет; фиды доезжают со следующей сверкой сервера)
Delivery = Literal["own", "peer_svc"]
# поломка на шлюзе при применении присланного: нет места / диск только для чтения / ошибка ввода-вывода / обвязка
# старого образца / нет помощника. На провод — кодами `wire.gwchan.reasons` (`write`, `no_helper`, `host`)
Broken = Literal["", "no_space", "read_only", "io", "old_plumbing", "no_helper"]

RELAY_MAX: Final = 20 * 1024 * 1024              # файл резервной копии: предел Bot API (= `wire.gwchan.relay.MAX_BYTES`)
RELAY_WAIT_S: Final = 180                        # ответ сервера на переданную копию
RETRY_AFTER_S: Final = 600                       # просить повтор доставки — отказ стоит дольше и с прошлой просьбы прошло
QUEUE_PER_KIND: Final = 8                        # слов, которые обязаны дойти, — не больше на вид
SESSION_PAUSES_S: Final = (5, 15, 45, 135, 300)  # паузы переподключения (со сдвигом ±40 %)
LINK_GONE_S: Final = 600                         # конфиг линка пропал дольше — клиент гасится, пока конфиг не вернётся
SETTINGS: Final = ()

__all__ = ["Broken", "Delivery", "LINK_GONE_S", "MSG_OVERHEAD", "QUEUE_PER_KIND", "RELAY", "RELAY_MAX",
           "RELAY_WAIT_S", "RETRY_AFTER_S", "RelayWhy", "Role", "SESSION_PAUSES_S", "SETTINGS", "Server", "State", "Traffic",
           "Version"]
