"""
rfacct.py — учёт РФ-трафика на сервере AWG: сторона агента.

Сколько байт сервер прогнал между туннелем пользователей и линками шлюзов —
в целом и по каждому устройству — считает таблица nft `inet awg_bot_acct`.
Читает и ставит её core (`fw.acct_get`, `fw.acct_put`): программу `nft`
запускает он, текст таблицы рендерит он же из состава, названного параметрами
(устройство таблицы и почему она отдельная — в `core/fw/acct.py`). Здесь —
прежний вид для вызывающих (`read`, `sync`, `AcctState`, `AcctError`), слова
отказа и правило дельт.

Показания только читаются, никогда не сбрасываются: дельты считает опрос по
базам и поколению `boot_id:handle таблицы` (перезагрузка, `flush ruleset` →
счётчики с нуля → всё текущее значение идёт в дельту). Поэтому «не узнать» —
не «нет»: `read` отдаёт `None`, только когда таблицы в ядре нет; отказ (core
недоступен или занят, nft не ответил, вывод не разобран) — `AcctError`. По
`None` опрос ставит таблицу заново, по ошибке — не пишет ничего и не трогает
базы.

Гостевой экземпляр (резерв: приложение основы в сетевом пространстве зоны)
учёт ведёт: пользователи основы ходят через её шлюзы линками зоны, и их байты
возвращаются основе счётчиками вместе с остальным трафиком. К core хоста гость
не ходит (тот принял бы его за бота хоста, и таблица легла бы в ядро хоста) —
таблицу зоны он читает и ставит сам, тем же кодом core над запуском команд
зоны, как политику и таблицу транзита (`infra/routing/inzone.py`).
"""
from __future__ import annotations

import ipaddress
import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, TypeVar

from awgbot.common import config
from awgbot.core.fw import model
from awgbot.proto.errors import ApiError
from awgbot.proto.types import SHAPES, Addr4, IfName, Net4
from awgbot.util import nets

T = TypeVar("T")

COUNTER_UP = model.ACCT_UP
COUNTER_DN = model.ACCT_DN
COUNTER_RFP_UP = model.ACCT_RFP_UP      # РФ-доступ через второй сервер: с линка пары в линки слотов и обратно
COUNTER_RFP_DN = model.ACCT_RFP_DN
RULES = model.ACCT_RULES                # правил в цепочке forward: по паре на направление (+2 при паре серверов)


class AcctError(RuntimeError):
    """Учёт не прочитан или не поставлен — опрос пишет ошибку в состояние, обычное потребление копится."""


@dataclass
class AcctState:
    """Что прочитано из ядра одним чтением таблицы."""
    handle: int = 0
    counters: dict[str, int] = field(default_factory=dict)      # имя → байты
    up: dict[str, str] = field(default_factory=dict)            # адрес → имя счётчика (карта ↑)
    dn: dict[str, str] = field(default_factory=dict)            # адрес → имя счётчика (карта ↓)
    rules: int = 0                                              # правил в цепочке


def is_device_counter(name: str) -> bool:
    """d<ID>_up — счётчик устройства (парный d<ID>_dn — по имени)."""
    return name.startswith("d") and name.endswith("_up")


def counter_names(device_id: int) -> tuple[str, str]:
    return f"d{int(device_id)}_up", f"d{int(device_id)}_dn"


def rules_count(pair_peer4: str = "") -> int:
    return RULES + (model.ACCT_PAIR_RULES if pair_peer4 else 0)


def _addr(a: Any) -> str:
    try:
        return str(ipaddress.IPv4Address(str(a).strip().split("/")[0]))
    except ValueError:
        return ""


# ── исполнитель: core хоста, у гостя — таблица зоны своими руками ────────────

_zone_lock = threading.Lock()
_zone: Any = None                        # учёт зоны гостя: один на процесс — помнит, какую статику ставил


def _in_zone() -> Any:
    """Учёт гостя: код core (`core/fw/acct.Acct`) над запуском команд зоны."""
    global _zone
    with _zone_lock:
        if _zone is None:
            from awgbot.core.fw.acct import Acct
            from awgbot.infra.routing.inzone import ZoneHost
            _zone = Acct(ZoneHost())             # type: ignore[arg-type]
        return _zone


def _fw() -> Any:
    from awgbot.infra import coreclient
    return coreclient.fw()


def _words(what: str, e: ApiError) -> str:
    """Отказ словами: у хоста — общим переводом отказа core, у гостя — про зону
    (core там не участвует); дальше — что сказала программа."""
    why = str(e.data.get("why") or "")
    if config.GUEST:
        text = f"{what}: отказ в зоне ({', '.join(w for w in (e.name, why) if w)})"
    else:
        from awgbot.infra import corewords
        text = corewords.refusal(what, e)
    if e.name == "unavailable" and (e.data.get("cmd") == "nft" or why == "program"):
        return text + " — nft не найден, поставь пакет nftables"
    said = " ".join(str(e.data.get("tail") or "").split())
    return text + (f" — nft: {said[:200]}" if said else "")


def _call(what: str, call: Callable[[], T]) -> T:
    try:
        return call()
    except ApiError as e:                          # отказ core (`RemoteError`) и тот же отказ кода core в зоне гостя
        raise AcctError(_words(what, e)) from None
    except ValueError as e:                        # аргумент не по договору — до core не дошёл
        raise AcctError(f"{what}: {e}") from None


def _state(image: Any) -> Optional[AcctState]:
    if image is None:
        return None
    return AcctState(handle=int(image.handle), counters=dict(image.counters), up=dict(image.up), dn=dict(image.dn),
                     rules=int(image.rules))


def read() -> Optional[AcctState]:
    """Состояние таблицы из ядра; None — таблицы нет. Не прочиталась — `AcctError`,
    а не None: по «нет» опрос счёл бы счётчики обнулёнными."""
    if config.GUEST:
        return _state(_call("таблица учёта", lambda: _in_zone().get()))
    return _state(_call("таблица учёта", lambda: _fw().acct_get()))


def _args(links: list[str], subnets: list[str], devices: list[tuple[int, str]], pair_peer4: str) -> tuple[Any, ...]:
    """Состав по формам договора core: подсети в каноне, устройство без читаемого
    адреса — мимо (элемент карты «пустота → счётчик» nft отверг бы, и учёт встал
    бы целиком). Имя линка и адрес второго сервера уходят в текст таблицы как
    есть — их форма проверяется здесь: у хоста её же держит договор до отправки,
    у гостя договора на пути нет."""
    for name in links:
        if not SHAPES[IfName](name):
            raise ValueError(f"имя линка не по форме: {name[:32]!r}")
    if pair_peer4 and not SHAPES[Addr4](pair_peer4):
        raise ValueError(f"адрес второго сервера не по форме: {pair_peer4[:32]!r}")
    devs = tuple(model.AcctDevice(int(dev_id), Addr4(a)) for dev_id, addr in devices if (a := _addr(addr)))
    if len(devs) > model.ACCT_DEVICES:
        raise ValueError(f"устройств со счётчиками {len(devs)} — больше предела {model.ACCT_DEVICES}")
    return (tuple(IfName(x) for x in links), tuple(Net4(n) for n in nets.normalize(subnets)),
            Addr4(pair_peer4) if pair_peer4 else None, devs)


def sync(state: Optional[AcctState], links: list[str], subnets: list[str],
         devices: list[tuple[int, str]], pair_peer4: str = "") -> bool:
    """Привести таблицу к желаемому составу. Статика (наборы, цепочка,
    правила) переписывается, только когда изменилась с последней постановки
    или таблицы нет; счётчики и карты — по разнице с ядром. Возвращает,
    было ли что писать. `state` — прежний снимок вызывающего: исполнитель
    читает ядро сам, под своим замком."""
    links = [str(x) for x in links if x]
    if not links:
        return False
    peer = str(pair_peer4 or "")
    if config.GUEST:
        return _call("состав учёта", lambda: bool(_in_zone().put(*_args(links, subnets, devices, peer))))
    return _call("состав учёта", lambda: bool(_fw().acct_put(*_args(links, subnets, devices, peer))))


def delta(prev_gen: str, gen: str, prev: Optional[int], cur: int) -> int:
    """Сколько прибавить к месяцу по одному счётчику:
    поколения не было — только база; поколение другое — всё текущее; базы нет
    — всё текущее; показание упало — всё текущее; иначе разность."""
    if not prev_gen:
        return 0
    if prev_gen != gen or prev is None or cur < prev:
        return max(0, int(cur))
    return int(cur) - int(prev)
