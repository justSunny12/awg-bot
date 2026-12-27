"""Как тесты поднимают модуль `updates` — все догадки о том, чего договор не называет, в одном месте.

Что взято из договора (`updates/api.py`, `updates/model.py`, докстрока `updates/build.py`):
- сборка сервера: `build(base, *, host, net, slots, routing, migration, telegram, lock)`;
  шлюза — `slots`, `routing`, `migration` равны `None`;
  сторона хоста — `updates/_host/core.py::Core(host, data_dir=<каталог меток>)` над клиентом службы хоста
  (`update.apply/state/alive/commit/revert/revert_ready/prev_sweep`, `unit.restart`); сеть наружу —
  `updates/_net.py::GitHub()` (IPv4, соединение 5 с, запрос 10 с, повтор соединения); `slots` — `list`, `get`,
  `channel`, `channel_alive`, `rekey_state`, `joins`, `say`; `routing` — `active`; `telegram` — `adapter`
  (шаг `updates.alive_self`);
- исполнения портов нижних (`updates/serves.py`): `Releases(updates_api)` — порт `slots.Releases`, `Rider(updates_api)`
  — порт `slots.Rider` семейства `upd`;
- такты `updates.check`, `updates.check_start`, `updates.fleet`, `updates.prev_sweep`; шаги старта `updates.on_start`
  (`after_listen=False`) и `updates.alive_self` (`after_listen=True`, только сервер); действия «после доставки»
  `updates.rolled_told`; отметка «один раз» `updates.notified`;
- слова канала семейства `upd` — словарь `agent/wire/gwchan/kinds.py` (`upd`, `upd_commit`, `upd_revert`, `upd_ack`);
  `slots.say` — подставным `fake` (операция в своём процессе с деревом JSON сверяется обвязкой по частям);
- метки установщика — файлы каталога данных агента (формы 4.2.0): `installed-digest` — «<версия> <sha256>»;
  `update-guard` — взведён, пока файл есть (снимает служба хоста по отметке жизни — стенд снимает сам);
  `update-ok` — «<версия> <момент>»; `update-rolled-back` — JSON `{version, prev, at, minutes}` (+ `taken`, `tag`);
  `update-first-failed` — файл есть, его снимает новая попытка установщика, взявшая замок (`accept_apply` — так
  же); `update-aborted` — JSON `{variant, at}`.

Подставной GitHub лежит рядом, в `_github.py` (его форма — в догадках ниже).

Догадки (на стыке правятся только этот файл и `_github.py`):
- установленный выпуск стенда — внутри своей линии (`VERSION` — первый хотфикс-патч линии `LINE`): отметка версии
  дерева в ветках выпуска ниже своей линии, и с ней своя версия выпадала бы из своей же линии; `OLDER` — сама линия;
- сеть — настоящая `_net.GitHub()`, а соединение — подменённый `awgbot.common.net4.urlopen` (опенер «только IPv4»,
  которым ходил и прежний модуль): тест видит адрес, заголовок `Accept` и срок каждого запроса; сеть «лежит» —
  HTTP 503 (ответ HTTP не повторяется, пауз повтора тест не ждёт);
- выпуски GitHub — по его API: список `GET /repos/<repo>/releases?per_page=100` (теги `tag_name`, `draft`,
  `prerelease`, `body`, ассеты с `name`, `url`, `browser_download_url`, `digest` = «sha256:<hex>»); архив
  `updates.asset_name`, подпись — ассет `<архив>.sig`, описание выпуска — `updates.meta_asset_name` (форма 2:
  `version`, `awg_gen`, `compat_floor`, `requires`);
- «перезапуск агента» — новая сборка над той же базой и тем же каталогом меток; «встал новый выпуск» — подмена
  `awgbot.proto.release.VERSION` (`release_as` обвязки): модули пакета читают его атрибутом модуля;
- второй стенд в одном тесте (`make` второй раз) — в своём подкаталоге: база стенда — файл каталога.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any, Mapping, Sequence

from awgbot.agent.channels.telegram import api as telegram_api
from awgbot.agent.channels.telegram.model import Adapter
from awgbot.agent.kernel.events import Row
from awgbot.agent.migration import api as migration_api
from awgbot.agent.migration.model import MigrationState
from awgbot.agent.routing import api as routing_api
from awgbot.agent.routing.model import Active
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import Channel, I1, Link, OtherLine, Rekey, Slot
from awgbot.agent.updates import model as updates_model
from awgbot.agent.wire.gwchan.kinds import Message
from awgbot.common import net4
from awgbot.core.update.model import Accepted, UpdateState
from awgbot.proto import release
from awgbot.proto.errors import ApiError
from awgbot.proto.eventq import To
from awgbot.proto.types import Moment
from tests5.kit import FakeClock, FakeHost, Stand, T0, fake, release_as, stand
from tests5.kit.stand import Bind

from ._github import Asked, GitHub, archive_of, sha_of

ORIGINAL = release.VERSION                       # отметка дерева: в ветках выпуска она ниже своей линии
LINE = release.LINE
# Установленный выпуск стенда — внутри своей линии (как у любой поставки: инструмент выпуска не выпустит версию ниже её
# `compat_floor`). Отметка дерева ветки ниже своей линии, и с ней «своя версия» выпадала бы из своей же линии —
# стенд ставит выпуск линии (`release_as` в `updates_stand`).
VERSION = LINE.rsplit(".", 1)[0] + "." + str(int(LINE.rsplit(".", 1)[1]) + 1)   # «5.0.1» при линии «5.0.0»
REPO = str(updates_model.REPO.default)
ASSET = str(updates_model.ASSET.default)
META = str(updates_model.META_ASSET.default)


def _bump(version: str, *, patch: int = 0, minor: int = 0) -> str:
    a, b, c = (int(x) for x in version.split(".")[:3])
    if minor:
        return f"{a}.{b + minor}.0" if b + minor >= 0 else f"{a - 1}.9.0"
    return f"{a}.{b}.{c + patch}"


NEWER = _bump(VERSION, patch=1)                  # следующий выпуск своей линии
NEWEST = _bump(VERSION, patch=2)
OLDER = LINE                                     # выпуск своей линии старше установленного
OTHER_LINE = "9.0.0"                             # выпуск и линия, которых у этой поставки нет


def bare(tag: str) -> str:
    """Версия без «v»: тег договора записан как у GitHub («v4.2.0») или версией — сверяется версия."""
    return tag[1:] if tag.startswith("v") else tag


def moment(at: Any = None) -> Moment:
    return Moment((at or T0).isoformat(timespec="seconds"))


# ── метки установщика ────────────────────────────────────────────────────────

class Marks:
    """Каталог данных агента с метками установщика."""

    def __init__(self, root: Path) -> None:
        self.root = root
        root.mkdir(parents=True, exist_ok=True)

    def put(self, name: str, text: str) -> None:
        (self.root / name).write_text(text, encoding="utf-8")

    def put_json(self, name: str, value: Mapping[str, Any]) -> None:
        self.put(name, json.dumps(dict(value)))

    def has(self, name: str) -> bool:
        return (self.root / name).exists()

    def text(self, name: str) -> str:
        return (self.root / name).read_text(encoding="utf-8")

    def json(self, name: str) -> Any:
        return json.loads(self.text(name))

    def drop(self, name: str) -> None:
        (self.root / name).unlink(missing_ok=True)

    def installed(self, tag: str) -> None:
        """Сервер на сборке из выпуска `tag`: digest его архива в метке установщика — «<версия> <sha256>» (форма
        4.2.0: `install/awg-bot-install.sh`)."""
        self.put("installed-digest", f"{bare(tag)} {sha_of(archive_of(tag))}\n")

    def guard(self, version: str = NEWER) -> None:
        self.put("update-guard", f"VERSION={version}\n")

    def rolled(self, version: str = NEWER, prev: str = VERSION, minutes: int = 10, at: Any = None,
               **extra: Any) -> dict[str, Any]:
        mark = {"version": version, "prev": prev, "at": moment(at), "minutes": minutes, **extra}
        self.put_json("update-rolled-back", mark)
        return mark


# ── слоты шлюзов за договором `slots` ────────────────────────────────────────

@dataclass
class Gw:
    id: int
    version: str = VERSION
    online: bool = True
    usable: bool = True
    seen_at: Any = None
    since: Any = T0                              # момент открытия сессии (`Channel.since`); `None` — не назван


@dataclass
class Fleet:
    """Слоты шлюзов глазами набора: подставной `slots` (чтения слотов и `say`), `routing.active`, сопряжения и
    смены ключей. `said` — слова, отправленные шлюзам: (слот, вид, тело)."""
    gws: dict[int, Gw] = field(default_factory=dict)
    active: int | None = None
    joining: bool = False
    rekeying: set[int] = field(default_factory=set)
    said: list[tuple[int, str, dict[str, Any]]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.slots = fake(slots_api.Api, "slots.Api")
        self.slots.fleet = self                          # `upd_ack` меняет версию ответившего шлюза
        self.slots.answer_with("list", lambda: [self._slot(g) for g in self.gws.values()])
        self.slots.answer_with("get", self._get)
        self.slots.answer_with("channel", self._channel_of)
        self.slots.answer_with("channels", lambda: [self._channel(g) for g in self.gws.values()])
        self.slots.answer_with("channel_alive", lambda slot: slot in self.gws and self.gws[slot].online)
        self.slots.answer_with("joins", lambda: [] if not self.joining else [self._join()])
        self.slots.answer_with("link", lambda slot: self._link(slot))
        self.slots.answer_with("rekey_slots", lambda: sorted(self.rekeying))
        self.slots.answer_with("rekey_state", lambda slot: self._link(slot).rekey)
        self.slots.answer_with("say", self._say)
        self.routing = fake(routing_api.Api, "routing.Api")
        self.routing.answer_with("active", lambda: Active(slot=self.active, switched_at=None, hold=None))

    def add(self, *gws: Gw) -> "Fleet":
        for g in gws:
            self.gws[g.id] = g
        return self

    def _get(self, slot: int) -> Slot:
        """Строка слота; слота нет — отказ `failed{no_slot}`, как у настоящего `slots.get`."""
        if slot not in self.gws:
            raise ApiError("failed", {"why": "no_slot"})
        return self._slot(self.gws[slot])

    def _channel_of(self, slot: int) -> Channel:
        """Канал слота; слота нет — отказ `failed{no_slot}`, как у настоящего `slots.channel`."""
        if slot not in self.gws:
            raise ApiError("failed", {"why": "no_slot"})
        return self._channel(self.gws[slot])

    def _slot(self, g: Gw) -> Slot:
        return Slot(id=g.id, device=100 + g.id, name=f"gw{g.id}", label="", link=f"awgl{g.id}",  # type: ignore[arg-type]
                    lan_mode=False, lan_subnets=[], replacing=False, usable=g.usable,
                    created_at=moment())

    def _channel(self, g: Gw) -> Channel:
        other = None if g.usable else OtherLine(version=g.version, line=OTHER_LINE, need=LINE, gateway=False,  # type: ignore[arg-type]
                                                since=moment())
        since = moment(g.since) if g.online and g.since is not None else None
        return Channel(slot=g.id, online=g.online, link_fresh=g.online, since=since,  # type: ignore[arg-type]
                       seen_at=moment(g.seen_at), ever=True, has_snap=True, snapshot_at=moment(),
                       version=g.version, awg_generation=1, outdated=False, other=other, clock_skew=None,
                       egress_ok=True, lan_addr=None,
                       srv_ep=None, fault=None)

    def _link(self, slot: int) -> Link:
        busy = slot in self.rekeying
        return Link(slot=slot, iface=f"awgl{slot}", port=51900 + slot, cidr="192.0.2.0/30",  # type: ignore[arg-type]
                    server_addr="192.0.2.1", gateway_addr="192.0.2.2", ok=True, handshake_at=moment(), ext_ip=None,
                    port_live=None, ping=None, ping_failed=False,
                    rekey=Rekey(stage="going" if busy else "", since=None, print="", auto="", busy=busy),  # type: ignore[arg-type]
                    i1=I1(state="set", tries=0, next_at=None))

    def _join(self) -> Any:
        from awgbot.agent.slots.model import Join
        return Join(slot=9, id="0123456789abcdef", kind="new", state="waiting", name="gw9", row=False,  # type: ignore[arg-type]
                    version=VERSION, kit=False, expires_at=moment(), hosts=[], left=3)

    def _say(self, slot: int, kind: str, body: Mapping[str, Any]) -> bool:
        g = self.gws.get(slot)
        if g is None or not g.online or not g.usable:
            return False
        self.said.append((slot, kind, dict(body)))
        return True

    def words(self, kind: str = "upd") -> list[tuple[int, dict[str, Any]]]:
        return [(s, b) for s, k, b in self.said if k == kind]

    def order(self) -> list[int]:
        """Кому по порядку ушли команды шага (`upd`)."""
        return [s for s, _ in self.words("upd")]


# ── стенд ────────────────────────────────────────────────────────────────────

class Sweep:
    """Порт `updates.SweepGate` сборки шлюза: ответ `gate` задаёт тест (`answer`), `asked` — сколько раз спросили."""

    def __init__(self) -> None:
        self.answer = "yes"
        self.asked = 0

    def gate(self) -> str:
        self.asked += 1
        return self.answer


@dataclass
class Ports:
    host: FakeHost
    gh: GitHub
    marks: Marks
    fleet: Fleet
    migration: Any
    telegram: Any
    sweep: Sweep = field(default_factory=Sweep)


def ports(tmp_path: Path) -> Ports:
    host = FakeHost()
    host.answer("update.state", UpdateState(busy=False, jobs=()))
    migration = fake(migration_api.Api, "migration.Api")
    migration.answer("state", MigrationState(stage="off"))
    telegram = fake(telegram_api.Api, "channels.telegram.Api")
    telegram.answer("adapter", Adapter(on=True, number=7000000001))
    marks = Marks(Path(tmp_path) / "data")
    marks.installed("v" + VERSION)                       # сервер на сборке из выпуска (снимает тест, которому не нужно)
    return Ports(host=host, gh=GitHub(), marks=marks, fleet=Fleet(),
                 migration=migration, telegram=telegram)


def side(p: Ports) -> Any:
    """Догадка: сторона хоста над подставной службой хоста и каталогом меток."""
    from awgbot.agent.updates._host import core as updates_host
    return updates_host.Core(p.host, data_dir=p.marks.root)


def net() -> Any:
    """Сеть наружу модуля — настоящая; соединения подменены (`GitHub.urlopen` вместо `net4.urlopen`)."""
    from awgbot.agent.updates import _net as updates_net
    return updates_net.GitHub()


def _deps(p: Ports, role: str) -> dict[str, Any]:
    deps: dict[str, Any] = {"host": side(p), "net": net(), "telegram": p.telegram,
                            "slots": None, "routing": None, "migration": None}
    if role == "server":
        deps.update(slots=p.fleet.slots, routing=p.fleet.routing, migration=p.migration)
    else:                                                # у шлюза порт уборки снимка обязателен (поздняя привязка)
        from awgbot.agent.kernel.wiring import Bind as Place
        place: Place[Any] = Place("updates.sweep")
        place.put(p.sweep)
        deps["sweep"] = place
    return deps


def updates_stand(tmp_path: Path, monkeypatch: Any, *, role: str = "server", p: Ports | None = None,
                  settings: dict[str, object] | None = None, clock: FakeClock | None = None) -> tuple[Stand, Ports]:
    """Модуль своей сборкой; сеть GitHub подменена на `p.gh`."""
    from awgbot.agent.updates import build as updates_build
    p = p or ports(tmp_path)
    release_as(monkeypatch, VERSION)
    monkeypatch.setattr(net4, "urlopen", p.gh.urlopen)
    st = stand(updates_build.build, "updates", tmp_path, role=role, settings=settings, clock=clock,  # type: ignore[arg-type]
               **_deps(p, role))
    return st, p


def aged(st: Stand) -> None:
    """Процесс стенда запущен раньше окна старта набора (`START_GRACE_S`): такт не ждёт шлюзы без сессии, если
    тест сам не перезапускал агент. Сборка ставит запуск «сейчас» — стенд сдвигает его назад, часы не трогает."""
    from awgbot.agent.updates._fleet.common import START_GRACE_S
    st.api._c.mem.started = st.base.clock.now() - timedelta(seconds=START_GRACE_S)


def restart(st: Stand, p: Ports) -> Stand:
    """Перезапуск агента: новая сборка над той же базой, часами, каталогом меток и службой хоста; такты — заново.
    Процесс запущен сейчас: окно старта набора открыто."""
    from awgbot.agent.updates import build as updates_build
    made = updates_build.build(st.base, **_deps(p, st.base.role))
    built = made[0] if isinstance(made, tuple) else made
    st.sched.jobs.clear()
    st.sched.add_all(built.jobs)
    st.events.clear()
    return Stand(built, (), st.base, st.kernel, st.clock, st.events, st.conf, st.sched, st.definition, st._actor)


# ── служба хоста ─────────────────────────────────────────────────────────────

@dataclass
class Applied:
    """Что ушло службе хоста в `update.apply`: байты архива (прочитаны из дескриптора), подпись, шаг, sha256."""
    archive: bytes
    sig: str
    hold: str
    sha256: str


def accept_apply(p: Ports, version: str = NEWER, *, signed: bool = True) -> list[Applied]:
    """Служба хоста принимает архив; ответ — журнал принятого."""
    got: list[Applied] = []

    def take(archive: int, sig: str, hold: str, sha256: str) -> Accepted:
        os.lseek(archive, 0, os.SEEK_SET)
        chunks = []
        while True:
            b = os.read(archive, 1 << 16)
            if not b:
                break
            chunks.append(b)
        data = b"".join(chunks)
        p.marks.drop("update-first-failed")             # новая попытка взяла замок: метка прошлой — не о ней
        got.append(Applied(data, sig, hold, sha256))
        return Accepted(version=version, sha256=sha_of(data), signed=signed)
    p.host.answer_with("update.apply", take)
    return got


def host_state(p: Ports, *, busy: bool = False, jobs: tuple[str, ...] = ()) -> None:
    """Модель установщика: замок установки (`busy`) и виды идущих заданий службы хоста (`jobs`) — ответ
    `update.state` с этого момента."""
    p.host.reset("update.state").answer("update.state", UpdateState(busy=busy, jobs=jobs))  # type: ignore[arg-type]


# ── события и порты ──────────────────────────────────────────────────────────

def row(kind: str, variant: str = "", fields: Mapping[str, object] | None = None) -> Row:
    return Row(seq=1, eid=1, at=moment(), kind=kind, variant=variant, to=To("admin"), urgency="normal",
               fields=dict(fields or {}))


def ack(st: Stand, name: str, emitted: Any) -> None:
    """Исполнить действие «после доставки» `name` над доставленным событием `emitted` (из `st.events`)."""
    st.built.acks[name].run(row(emitted.kind, emitted.variant, emitted.fields))


def rider(st: Stand) -> Any:
    """Исполнение порта `slots.Rider` семейства `upd` — как его ставит сборка роли."""
    from awgbot.agent.updates import serves as updates_serves
    return updates_serves.Rider(st.api)


def releases_port(st: Stand) -> Any:
    from awgbot.agent.updates import serves as updates_serves
    return updates_serves.Releases(st.api)


def upd_ack(st: Stand, slot: int, cmd: Mapping[str, Any], state: str, *, version: str = "", why: Any = None,
            step: str = "") -> Sequence[Any]:
    """Шлюз ответил на команду `cmd` словом `upd_ack`: состояние, версия на шлюзе, причина (`{"c": код, …}`)."""
    body: dict[str, Any] = {"id": cmd["id"], "state": state, "step": step,
                            "version": version or str(cmd.get("target", "")).lstrip("v")}
    if why is not None:
        body["why"] = why
    if state in ("done", "reverted") and version:        # такой ответ шлюз даёт из сессии, открытой этой версией
        g = st.api._c.slots.fleet.gws.get(slot)
        if g is not None:
            g.version = version
    return rider(st).word(slot, Message(kind="upd_ack", body=body))  # type: ignore[arg-type]


def job(st: Stand, name: str) -> Any:
    return st.sched.jobs[name]


def step(st: Stand, name: str) -> Any:
    found = [s for s in st.built.starts if s.name == name]
    assert found, f"у модуля нет шага старта {name} (есть {[s.name for s in st.built.starts]})"
    return found[0]


def code(e: Any) -> tuple[str, object]:
    """Код и причина отказа `ApiError`."""
    return e.name, e.data.get("why")


_ = (Bind,)

__all__ = ["ORIGINAL", "ASSET", "Applied", "bare", "Asked", "Fleet", "GitHub", "Gw", "LINE", "META", "Marks", "NEWER", "NEWEST", "OLDER",
           "OTHER_LINE", "Ports", "REPO", "VERSION", "accept_apply", "ack", "archive_of", "code", "host_state", "job",
           "moment", "ports", "release_as", "releases_port", "restart", "rider", "row", "sha_of", "side", "step", "upd_ack",
           "updates_stand"]
