"""_view.py — общее частей переезда: интерфейсы, пары «устройство — двойник», рукопожатия, имена, отказы.

Пара — старая запись и её двойник на интерфейсе окна (`Device.twin_of` двойника — номер старой). Переехало
устройство ⇔ у двойника было рукопожатие (`traffic.handshakes`: опрос ходит по всем интерфейсам, так что пара
видна, на каком бы интерфейсе двойник ни оказался). Живым считается устройство, чей последний выход на связь не
старше `LIVE_DAYS`: неактивированные, бесустройственные и никогда не подключавшиеся отсекаются тем же правилом —
у них рукопожатия нет вовсе.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Iterable, NoReturn

from awgbot.agent.devices.model import Device
from awgbot.agent.migration._ctx import Ctx
from awgbot.agent.migration.model import DeviceName
from awgbot.agent.peers.model import Iface
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Moment

LIVE_DAYS: Final = 14
CHUNK: Final = 4096                                     # записей в одном чтении рукопожатий (`DeviceSet`)
IF_CANDIDATES: Final = tuple(f"awg{i}" for i in range(1, 10))   # имена второго интерфейса по порядку


def failed(why: str, **data: object) -> ApiError:
    return ApiError("failed", {"why": why, **data})


def raise_failed(why: str, **data: object) -> NoReturn:
    raise failed(why, **data)


# ── интерфейсы ───────────────────────────────────────────────────────────────

def main(c: Ctx) -> Iface:
    ifaces = c.peers.ifaces()
    return next((i for i in ifaces if i.role == "main"), ifaces[0])


def window(c: Ctx) -> Iface | None:
    """Интерфейс окна переезда (второй), пока он заведён, — с подсетью и портом со слов службы хоста: только тем,
    кому они нужны (экран и обзор переезда, двойник). Есть ли окно и как его зовут — `window_name`."""
    return next((i for i in c.peers.ifaces() if i.role == "moving"), None)


def window_name(c: Ctx) -> str | None:
    """Имя интерфейса окна переезда, пока он заведён, — без службы хоста. `iface_names` отдаёт интерфейсы в порядке
    `ifaces`: основной первым, за ним — только окно, так что имя то же, что у `window`. Окно читают каждое чтение
    устройств и каждая проверка прав человека с профилем: подсеть и порт им не нужны, а зависшая служба хоста стоила
    бы каждому из них срок чтения на каждый интерфейс."""
    names = c.peers.iface_names()
    return str(names[1]) if len(names) > 1 else None


def prefix_of(net: str) -> str:
    """Первые три октета подсети «10.8.1.0/24» → «10.8.1»."""
    return ".".join(net.split("/", 1)[0].split(".")[:3])


# ── пары ─────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Pairs:
    by_id: dict[int, Device]
    twins: dict[int, int]                               # номер старой записи → номер двойника

    def twin(self, origin: int) -> Device | None:
        tid = self.twins.get(origin)
        return None if tid is None else self.by_id.get(tid)


def pairs(c: Ctx) -> Pairs:
    rows = c.devices.all()
    by_id = {int(d.id): d for d in rows}
    twins: dict[int, int] = {}
    for d in rows:
        if d.twin_of is not None and int(d.twin_of) in by_id:
            twins.setdefault(int(d.twin_of), int(d.id))
    return Pairs(by_id, twins)


def handshakes(c: Ctx, ids: Iterable[int]) -> dict[int, Moment | None]:
    """Последний выход на связь записей (`None` — ни разу)."""
    want = sorted(set(int(i) for i in ids))
    out: dict[int, Moment | None] = {}
    for at in range(0, len(want), CHUNK):
        for h in c.traffic.handshakes(want[at:at + CHUNK]):
            out[int(h.device)] = h.at
    return out


def seen_ts(c: Ctx, at: Moment | None) -> int:
    """Момент — секундами эпохи; не было — 0."""
    if at is None:
        return 0
    try:
        return int(c.clock.parse(at).timestamp())
    except ValueError:
        return 0


def live(c: Ctx, at: Moment | None) -> bool:
    if at is None:
        return False
    try:
        return (c.clock.now() - c.clock.parse(at)).total_seconds() <= LIVE_DAYS * 86400
    except ValueError:
        return False


def migratable(c: Ctx, p: Pairs, win: Iface | None) -> list[Device]:
    """Устройства, которым положен двойник: все, кроме карантина и служебного профиля. Мёртвым двойники
    тоже нужны: переезд задуман бесшовным, и оживший пир должен найти себя на новом интерфейсе без
    отдельного вмешательства. Пир без закрытого ключа у сервера (карантин) не наш: конфиг ему не собрать."""
    service = int(c.users.service())
    name = win.name if win is not None else None
    return [d for d in p.by_id.values()
            if int(d.profile) != service and d.twin_of is None and d.iface != name and d.keyed and not d.foreign]


def moved_people(c: Ctx, p: Pairs) -> list[int]:
    """Переехавшие устройства людей — двойники пар, на которых было рукопожатие; двойник шлюза — не устройство
    человека. Одно правило для подтверждения отмены (`moved_devices`) и её ответа: при двух двойниках одной записи
    (след гонки включения прежних выпусков) счёт по всем записям-двойникам разошёлся бы со счётом по парам.
    Рукопожатия читаются только для двойников людей."""
    people = sorted(t for t in p.twins.values() if t in p.by_id and not p.by_id[t].gateway)
    hs = handshakes(c, people)
    return [t for t in people if hs.get(t) is not None]


def moved(p: Pairs, hs: dict[int, Moment | None], origin: int) -> bool:
    twin = p.twin(origin)
    return twin is not None and hs.get(int(twin.id)) is not None


# ── имена ────────────────────────────────────────────────────────────────────

class Names:
    """Имена профилей на один проход (один запрос на профиль)."""

    def __init__(self, c: Ctx) -> None:
        self._c = c
        self._seen: dict[int, str] = {}

    def profile(self, profile: int) -> str:
        if profile not in self._seen:
            self._seen[profile] = str(self._c.users.person(profile).name)
        return self._seen[profile]

    def of(self, d: Device) -> DeviceName:
        return DeviceName(profile=self.profile(int(d.profile)), device=str(d.name), gateway=bool(d.gateway))


__all__ = ["CHUNK", "IF_CANDIDATES", "LIVE_DAYS", "Names", "Pairs", "failed", "handshakes", "live", "main",
           "migratable", "moved", "moved_people", "pairs", "prefix_of", "raise_failed", "seen_ts", "window",
           "window_name"]
