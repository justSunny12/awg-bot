"""model.py — типы договора gw.channel: канал конфигурации со стороны шлюза.

Форма канала одна (`wire/gwchan/kinds.py`). В `hello` шлюз называет версию своего выпуска; сервер другой линии
отвечает одним типизированным отказом «нужен выпуск X», шлюз — тем же, если в `role` пришла версия сервера другой
линии: сессия закрывается, факт держит `State.need`. Первое слово сервера не формы 5.x договор не разбирает:
сессия закрывается, как при любом первом слове не по форме, — `need` пуст.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Literal

from awgbot.proto.types import Bytes, Max, Moment, Net4
from awgbot.proto.types import Version

Role = Literal["active", "standby"]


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


# отказы входа `backup_relay`: failed{why}. big — больше предела передачи `wire.gwchan.relay.MAX_BYTES`; empty — файл
# пуст; foreign — не наш файл (бот молчит). Связи нет — `unavailable{why: offline}`: причина пройдёт сама
RelayWhy = Literal["big", "empty", "foreign"]
# исход принятой передачи — поле `reason` события `evt_gateway_copy_relay.failed`: cut — связь оборвалась посреди
# передачи (ушло не всё); no_answer — все части ушли, а ответа сервера нет (срок `RELAY_WAIT_S` от последней части
# вышел или сессия кончилась): сервер мог успеть принять копию и задать вопрос в чате своего бота; refused — сервер
# отказал (поле `code` — его код `wire.gwchan.reasons.RstWhy`)
RelayEnd = Literal["cut", "no_answer", "refused"]
RELAY: Final = "relay"                           # busy{why}: одна передача за раз
OFFLINE: Final = "offline"                       # unavailable{why}: сессии с сервером нет


@dataclass(frozen=True)
class Relay:
    """Передача копии серверу идёт: части уходят (`sending`) либо все ушли и ждётся ответ сервера (`answer`);
    `since` — момент приёма передачи."""
    phase: Literal["sending", "answer"]
    since: Moment


# доставки сервера, которые можно просить повторить: свои списки и записи сервисов соседей (фиды VPN-транзита — нет:
# слова, которым шлюз попросил бы их снова, в проводе нет; фиды доезжают со следующей сверкой сервера)
Delivery = Literal["own", "peer_svc"]
# поломка на шлюзе при применении присланного: нет места / диск только для чтения / ошибка ввода-вывода / обвязка
# выставлена не целиком / нет помощника. На провод — кодами `wire.gwchan.reasons` (`write`, `no_helper`, `host`)
Broken = Literal["", "no_space", "read_only", "io", "old_plumbing", "no_helper"]


def broken_of(detail: str) -> Broken:
    """Поломка записи по тексту системы из отказа службы хоста или исхода скрипта: первое слово — имя ошибки
    системы (`ENOSPC` — нет места, `EROFS` — диск только для чтения), иное и пустое — ввод-вывод: запись не
    удалась, а другого слова система не дала."""
    word = detail.split(" ", 1)[0] if detail else ""
    return "no_space" if word == "ENOSPC" else "read_only" if word == "EROFS" else "io"


RELAY_WAIT_S: Final = 180                        # ответ сервера на переданную копию — от ухода последней части
RETRY_AFTER_S: Final = 600                       # просить повтор доставки — отказ стоит дольше и с прошлой просьбы прошло
QUEUE_PER_KIND: Final = 8                        # слов, которые обязаны дойти, — не больше на вид
# паузы переподключения (со сдвигом ±40 %): короткие — сервер, вернувшийся после остановки, застаёт шлюз в паузе
# не дольше минуты; ровный ритм сдвиг и так ломает
SESSION_PAUSES_S: Final = (5, 15, 45)
LINK_GONE_S: Final = 600                         # конфиг линка пропал дольше — клиент гасится, пока конфиг не вернётся
# проба жизни сервера (`ping`): тишина сервера в открытой обычной сессии дольше порога (со сдвигом ±40 %, заново на
# каждую пробу и на каждую сессию) — проба; ни одного слова сервера за `PONG_S` — сессия закрыта. Роль аварийная:
# жёсткий отказ сервера без FIN; порог вдвое короче срока «сессии не быть» у сервера — шлюз узнаёт раньше, чем сервер
# снял бы сессию сам. `PONG_S` с запасом: сервер разбирает слова сессии по одному, занятый обработчик задержит ответ
PROBE_QUIET_S: Final = 300
PONG_S: Final = 60
SETTINGS: Final = ()

__all__ = ["Broken", "Delivery", "LINK_GONE_S", "MSG_OVERHEAD", "OFFLINE", "PONG_S", "PROBE_QUIET_S",
           "QUEUE_PER_KIND", "RELAY", "RELAY_WAIT_S", "RETRY_AFTER_S", "Relay", "RelayEnd", "RelayWhy", "Role",
           "SESSION_PAUSES_S", "SETTINGS", "Server", "State", "Traffic", "broken_of"]
