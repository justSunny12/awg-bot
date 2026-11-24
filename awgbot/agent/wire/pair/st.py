"""st.py — слово `st` канала пары: что сервер говорит о себе второму. Части — типами; собирает их одна функция
стороны (`reserve/session/st.py`) над чтениями своих подпакетов.

Причины — кодами; выпуск и линия отправителя — в первом слове сессии, не в `st`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, ClassVar, Literal

from awgbot.agent.wire.ident import Entry
from awgbot.agent.wire.quorum.timing import TimingDigits
from awgbot.proto.types import Max

Code = Annotated[str, Max(32)]
At = Annotated[str, Max(32)]

OutWord = Literal["home", "leaving", "away", "returning"]              # проекция автоматов `out` и `back`
InWord = Literal["idle", "taking", "serving", "releasing", "relaying"]  # проекция автомата `in`
InKind = Literal["button", "dead", "rf", "code"]
InBy = Literal["key", "share", "code"]
InTg = Literal["forced", "wait"]                                       # бот второй стороны у меня: взят без её
                                                                       # слова / VPN без бота
KeepKind = Literal["record", "serve", "relaunch", "tg"]
# почему сторона не может принять пользователей: план зоны не прочитан;
# нет dnsmasq; нет Python для состояния зоны; нет свободного порта вебхука (443, 80, 88, 8443); памяти мало
# (`zone_need`, `zone_free`, МБ)
ZoneWhy = Literal["plan", "dnsmasq", "python", "webhook_port", "memory"]
# почему запасной путь не предлагается; `peer` — сторона сама ходит через шлюзы второй (петли не будет)
RfWhy = Literal["off", "no_gw", "rt_off", "down", "peer"]


@dataclass(frozen=True)
class StPkg:
    gen: int
    fp: Annotated[str, Max(64)]


@dataclass(frozen=True)
class StKeep:
    """Приём сорвался после смены записи процессом открытия: что не доделано, код (`reserve.model.MoveFail`), когда."""
    k: KeepKind
    why: Code
    at: At


@dataclass(frozen=True)
class StMark:
    e: int
    upto: int


@dataclass(frozen=True)
class StDropped:
    """Сколько моих решений отброшено (`n`) после открытия второй стороной резерва аварийным кодом под её эпохой `e`:
    второй сервер говорит событие один раз на `e`."""
    e: int
    n: int


@dataclass(frozen=True)
class StJrnMine:
    line: Annotated[str, Max(16)]
    e: int
    holder: Literal["self", "peer"]
    applied: int
    acked: int
    c9: StMark | None = None              # каких правок бота на резерве жду
    gj_moved: StMark | None = None        # журнал гостя перенесён
    dropped: StDropped | None = None      # мои решения после открытия по коду отброшены


@dataclass(frozen=True)
class StJrnKeep:
    """Что я храню из журнала второй стороны."""
    line: Annotated[str, Max(16)]
    e: int
    last: int
    snap_i: int
    size: int
    snap: bool
    cnt_bn: int
    gap: int | None = None
    gj_e: int | None = None               # журнал гостя на диске без гостя: эпоха и последний номер
    gj_last: int | None = None
    guest_e: int | None = None            # мой гость (её бот у меня): эпоха, точка расхождения, последний номер
    guest_fork: int | None = None
    guest_last: int | None = None
    guest_cut: At | None = None           # открыт аварийным кодом: с этого момента её решения недействительны


@dataclass(frozen=True)
class StJrn:
    """Журнал данных: `on` — захват событий у меня работает (журнал направления идёт, когда он у обеих сторон)."""
    on: bool
    mine: StJrnMine
    keep: StJrnKeep | None = None


@dataclass(frozen=True)
class StQuo:
    """Кворум своей линии: действующий состав и его поколение (`g`, `members` — тот, по которому лидер считает один;
    предложенный и ещё не подтверждённый состав сюда не идёт — он едет только словом `qmem`: по `g` второй сервер
    узнаёт, что подтверждённое им предложение вступило в силу, и перестаёт считать по прежнему), включён ли и почему
    нет (`quorum.model.Off.wire()` — `код[:аргумент]`), порт ответчика, цифры лидера."""
    l: Literal["a", "b"]
    g: int
    members: Annotated[tuple[str, ...], Max(64)]
    active: bool
    why: Annotated[tuple[Annotated[str, Max(40)], ...], Max(8)]
    port: int
    tm: TimingDigits


@dataclass(frozen=True)
class StRfp:
    """РФ-доступ через мои шлюзы: даю ли второй стороне (`offer`, почему нет — `why`) и хожу ли через её (`use` — с
    какого момента; пусто — нет)."""
    offer: bool
    why: RfWhy | None
    use: At


@dataclass(frozen=True)
class StExposed:
    """Поколение ключа основы, известного мне без её ключа пакета: по точкам шлюзов / по аварийному коду."""
    share: int | None = None
    code: int | None = None


@dataclass(frozen=True)
class St:
    KIND: ClassVar = "st"
    ready: bool                           # «Готов быть резервом»
    name: Annotated[str, Max(64)]
    version: Annotated[str, Max(24)]
    gen: int                              # поколение AmneziaWG
    ports: Annotated[tuple[int, ...], Max(4)]
    host: Annotated[str, Max(253)]        # собственный адрес для пользователей; на проводе `self`
    you: Annotated[str, Max(253)]         # где я тебя вижу (адрес без порта; пусто — не вижу)
    admin: Annotated[tuple[Entry, ...], Max(16)]   # мой администратор описателем (`wire/ident`)
    admin_opened: bool                    # администратор второй стороны открывал бот этого сервера
    gw: bool                              # есть шлюз со своим агентом
    tg_path: bool                         # оболочка зоны с выходом шлюзов основы в Telegram стоит
    out: OutWord
    inn: InWord                           # на проводе `in`
    ep: Annotated[str, Max(16)]           # идущий эпизод переезда или возврата; пусто — нет
    pkg: StPkg
    healthy: bool                         # здоров дольше `reserve.healthy_seconds` (условие возврата «сразу»)
    can_return: bool
    online: int                           # устройств на связи здесь
    mem_free: int                         # памяти доступно, МБ (0 — не узнать)
    in_kind: InKind | None = None
    in_by: InBy | None = None
    in_tg: InTg | None = None
    in_keep: StKeep | None = None
    zone: ZoneWhy | None = None
    zone_need: int | None = None
    zone_free: int | None = None
    jrn: StJrn | None = None              # `None` — пары с журналом нет
    quo: StQuo | None = None
    rfp: StRfp | None = None
    exposed: StExposed | None = None
    tg_pult: At | None = None             # Telegram моего бота у меня, пользователи у тебя (пульт): с какого момента


__all__ = ["InBy", "InKind", "InTg", "InWord", "KeepKind", "OutWord", "RfWhy", "St", "StDropped", "StExposed", "StJrn",
           "StJrnKeep", "StJrnMine", "StKeep", "StMark", "StPkg", "StQuo", "StRfp", "ZoneWhy"]
