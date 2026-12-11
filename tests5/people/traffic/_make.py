"""Стенд верха области «люди» (`traffic`, `subscription`, `people`) и догадки о сборке модуля traffic.

Стенд — продолжение стенда области снизу вверх (`tests5/people/users/_make.py::People`): настоящие
`access`, `identity`, `users`, `devices`, `blocks` (строки счётчиков ссылаются на устройства, квота и
сроки — на профили, причины по трафику и срокам видны чтением `blocks`), над ними — модули верха до
`upto`. Всё состояние заводится операциями договоров; счётчики ядра — ответами подставного `peers.show`.

Что взято из договора: `traffic/api.py` — порт `Links` (состав учёта через шлюзы), исполнения портов нижних `devices.Lifecycle` и
`users.Dependents` — `traffic/serves.py`; нужды от нижних: `users`, `devices`,
`peers.ifaces`, `peers.iface_names`, `peers.show`, `health.boot`, `blocks.device_put`, `blocks.profile_put`, `identity.admin`;
сторона хоста — `fw.acct_get`, `fw.acct_put`; такты `traffic.poll`, `traffic.month`,
`traffic.month_catchup`.

Сборка — по докстроке `traffic/build.py`: `build(base, *, host, users, devices, peers, health, blocks,
links)`; `links` — `Bind`; сторона хоста — `traffic/_host/core.py::Core` над подставной службой хоста.
Исполнения портов нижних — `traffic/serves.py`: `Lifecycle(traffic_api)`, `Dependents(traffic_api)`.

Свойства стенда:
- счётчики пира ядра ложатся в поля `Flow` прямо: `Live.rx` (принято сервером) — `Flow.rx` («от
  устройства»), `Live.tx` — `Flow.tx`; расход для предела — их сумма;
- календарный сдвиг периода — правило `subscription`: день, неделя (7 суток), месяц и год —
  календарно в поясе показа (`Conf.tz()`); на стенде пояс показа — `ZONE` (UTC+5), не пояс хранения;
- «перезагрузка хоста» — `health.boot()` отвечает новым номером загрузки; ядро после неё отдаёт
  счётчики пиров с нуля (тест задаёт их сам);
- такты на старте (`at_start`) стенд сам не зовёт: отметку месяца сброса кладёт
  `w.tick("traffic.month_catchup")` или `w.new_month()`; `w.poll()` и `w.use()` исполняют такт опроса целиком
  (опрос, затем пределы), `w.new_month()` — такт месячного сброса.

Сборки модулей выше — в `tests5/people/subscription/_make.py` и `tests5/people/people/_make.py`.
"""
from __future__ import annotations

import contextlib
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator, Sequence
from zoneinfo import ZoneInfo

from dateutil.relativedelta import relativedelta

from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import Iface, Live
from awgbot.agent.traffic import needs as traffic_needs
from awgbot.core.fw.model import AcctImage
from awgbot.proto.errors import HostRefusal
from awgbot.proto.types import Bytes, IfName, Moment, Net4, WgKey
from tests5.kit import DictConf, EventLog, FakeClock, FakeHost, ManualSched, fake, kernel_db, module_def
from tests5.kit.clock import T0

from ..blocks._make import Drops, Health
from ..devices._make import MAIN, NEXT, Window, Wires, lifecycle_journal
from ..users._make import STACK, People, dependents_journal

GB = 1024 ** 3
AREA = STACK + ("traffic", "subscription", "people")
ZONE = "Asia/Yekaterinburg"                               # пояс показа стенда: UTC+5, пояс хранения — UTC+3
FORMER = "awg7"                                     # прежний основной после финала переезда
SUBNET = {MAIN: Net4("192.0.2.0/24"), NEXT: Net4("198.51.100.0/24"), FORMER: Net4("203.0.113.0/24")}


def calendar(tz: str) -> Any:
    """Календарный сдвиг периода, которым тесты сверяют сроки подписки: месяц и год — в поясе показа."""
    step = {"day": relativedelta(days=1), "week": relativedelta(days=7), "month": relativedelta(months=1),
            "year": relativedelta(years=1)}

    def add(at: datetime, kind: str, extra_seconds: int = 0) -> datetime:
        local = at.astimezone(ZoneInfo(tz))
        return (local + step[kind]).astimezone(at.tzinfo) + timedelta(seconds=extra_seconds)
    return add


def moment(at: datetime) -> Moment:
    return Moment(at.isoformat(timespec="seconds"))


# ── ядро AWG за `peers.show` ─────────────────────────────────────────────────

class Wg:
    """Пиры интерфейсов со слов ядра: `iface → {ключ: Live}`. `use(...)` — показания счётчиков пира."""

    def __init__(self) -> None:
        self.peers: dict[str, dict[str, Live]] = {MAIN: {}, NEXT: {}, FORMER: {}}
        self.moving = False
        self.former = False                             # строка прежнего основного стоит (роль `old`)
        self.api = fake(peers_api.Api, "peers.Api")
        self.api.answer_with("ifaces", self._ifaces)
        self.api.answer_with("former", self._former)
        self.api.answer_with("iface_names", lambda: [i.name for i in self._ifaces()])
        self.api.answer_with("show", self._show)

    def _ifaces(self) -> list[Iface]:
        out = [Iface(name=MAIN, role="main", subnet=SUBNET[MAIN], port=None, declared=None)]
        if self.moving:
            out.append(Iface(name=NEXT, role="moving", subnet=SUBNET[NEXT], port=None, declared=None))
        return out

    def _former(self) -> list[Iface]:
        if not self.former:
            return []
        return [Iface(name=IfName(FORMER), role="old", subnet=SUBNET[FORMER], port=None, declared=None)]

    def _show(self, iface: str) -> list[Live]:
        return list(self.peers[iface].values())

    def put(self, pub: str, rx: int, tx: int = 0, hs: Moment | None = None, iface: str = MAIN) -> None:
        self.peers[iface][pub] = Live(pub=WgKey(pub), endpoint=None, allowed=(), handshake=hs, rx=Bytes(rx),
                                      tx=Bytes(tx))

    def gone(self, pub: str, iface: str = MAIN) -> None:
        self.peers[iface].pop(pub, None)

    def refuse(self, bad: str = MAIN) -> None:
        """Интерфейс `bad` не прочитался: отказ службы хоста за `peers.show` (не «пиров нет»)."""
        err = HostRefused(HostRefusal(op="iface.show", code="failed", why="exit", detail="DUMMY"))
        self.api.reset("show").answer_with("show", lambda iface: self._refused(iface, bad, err))

    def _refused(self, asked: str, bad: str, err: HostRefused) -> list[Live]:
        if asked == bad:
            raise err
        return self._show(asked)

    def heal(self) -> None:
        self.api.reset("show").answer_with("show", self._show)


class Links:
    """Порт `traffic.Links`: учёта через шлюзы нет, пока тест не назовёт линк."""

    def __init__(self) -> None:
        self.links: list[str] = []
        self.port = fake(traffic_needs.Links, "traffic.Links")
        self.port.answer_with("rf_links", lambda: [IfName(x) for x in self.links])
        self.port.answer_with("rf_on", lambda: bool(self.links))
        self.port.answer_with("subnets", lambda: [SUBNET[MAIN]])


def acct_host() -> FakeHost:
    """Служба хоста за учётом через шлюзы: таблицы нет, писать нечего."""
    host = FakeHost()
    host.answer("fw.acct_get", None)
    host.answer("fw.acct_put", False)
    return host


# ── стенд области ────────────────────────────────────────────────────────────

class Area(People):
    """Стек области до `upto` (`traffic`, `subscription` или `people`) над одной базой и одними часами.

    `w.wg` — ядро за `peers.show`; `w.health.reboot()` — новая загрузка хоста; `w.links` — состав учёта
    через шлюзы; `w.acct` — служба хоста модуля traffic; `w.wires`, `w.window`,
    `w.drops` — пиры, окно переезда, список блокировок ядра (стенд нижних); `w.leaving`, `w.life` — журналы
    подставных исполнений портов модулей выше области (`routing`, `slots`)."""

    def __init__(self, tmp_path: str | Path, *, upto: str = "traffic", settings: dict[str, object] | None = None,
                 tz: str = ZONE, start: datetime = T0, **ports: Any) -> None:
        self.names = AREA[:AREA.index(upto) + 1]
        self.role = "server"
        self.tz = tz
        self.clock = FakeClock(start)
        self.kernel = kernel_db(Path(tmp_path) / "agent.db", tuple(module_def(m) for m in self.names))
        self._actor: list[str | None] = [None]
        self.layers = {}
        self._settings = dict(settings or {})
        self.binds = {}
        self.wires, self.window = Wires(), Window()
        self.drops, self.health = Drops(), Health()
        self.wg, self.links, self.acct = Wg(), Links(), acct_host()
        self.ports = {"wires": self.wires, "window": self.window, "drops": self.drops, "health": self.health,
                      **ports}
        self.leaving, deps = dependents_journal(("routing",))
        self.life, life = lifecycle_journal(("slots", "routing"))
        self.extra_dependents = tuple(deps)
        self.extra_lifecycle = tuple(life)
        self._build()

    def base(self, name: str) -> Any:
        """`Base` модуля стека — как у стенда области, но с поясом показа `tz` у `Conf.tz()`."""
        from awgbot.agent.kernel.wiring import Base
        from awgbot.agent.roles import ORDER

        from ..users._make import Layer
        declared = tuple(getattr(module_def(name).model, "SETTINGS", ()))
        keys = {d.key for d in declared}
        conf = DictConf(declared, {k: v for k, v in self._settings.items() if k in keys}, tz=self.tz)
        events = EventLog(name, kernel=self.kernel, strict=True)
        sched = ManualSched(name, role=self.role, order=tuple(ORDER["server"]))
        conf.on_change = sched.setting_changed
        self.layers[name] = Layer(built=None, events=events, sched=sched, conf=conf)   # type: ignore[arg-type]
        return Base(role=self.role, kernel=self.kernel, clock=self.clock.clock, events=events, conf=conf,  # type: ignore[arg-type]
                    timer=sched.timer(), actor=lambda: self._actor[0], strict=True)

    def conf(self, name: str) -> DictConf:
        return self.layers[name].conf

    def _seal(self) -> None:
        from awgbot.agent.identity import serves as identity_serves

        from ..blocks import _make as blocks_make
        from ..devices import _make as devices_make
        from ..users._make import InvitesStandIn
        if "traffic" in self.names:
            self._put("traffic", _own(build_traffic(self)))
        if "subscription" in self.names:
            from ..subscription import _make as sub_make
            self._put("subscription", _own(sub_make.build_subscription(self)))
        if "people" in self.names:
            from ..people import _make as people_make
            self._put("people", _own(people_make.build_people(self)))
        b = self.binds
        b["access.actors"].put(identity_serves.Actors(self.identity))
        if "people" in self.names:
            from ..people import _make as people_make
            b["identity.completes.profile"].put(people_make.invites(self.people))
        else:
            b["identity.completes.profile"].put(InvitesStandIn(self.users))
        from awgbot.agent.users import serves as users_serves
        b["identity.admin_profile"].put(users_serves.AdminProfile(self.users))
        dependents: list[Any] = []
        devices_make.seal_devices(self, dependents)
        blocks_make.seal_blocks(self, dependents)
        blocks_make.seal_pauses(self)                    # подписки в стеке — их исполнение, иначе подставной
        lifecycle: list[Any] = [blocks_make.blocks_lifecycle(self)]
        if "traffic" in self.names:
            dependents.append(traffic_dependents(self.traffic))
            lifecycle.append(traffic_lifecycle(self.traffic))
            b["traffic.links"].put(self.links.port)
        if "subscription" in self.names:
            from ..subscription import _make as sub_make
            dependents.append(sub_make.subscription_dependents(self.subscription))
        b["users.dependents"].put(tuple(dependents) + self.extra_dependents)
        b["devices.lifecycle"].put(tuple(lifecycle) + self.extra_lifecycle)

    # ── модули верха ─────────────────────────────────────────────────────────
    @property
    def traffic(self) -> Any:
        return self.api("traffic")

    @property
    def subscription(self) -> Any:
        return self.api("subscription")

    @property
    def people(self) -> Any:
        return self.api("people")

    def tick(self, job: str) -> Any:
        module = job.split(".", 1)[0]
        return self.sched(module).tick(job)

    def job(self, name: str) -> Any:
        return self.sched(name.split(".", 1)[0]).jobs[name]

    # ── люди и устройства операциями договоров ──────────────────────────────
    def tg_of(self, profile: Any) -> int | None:
        part = self.users.get(profile).participant
        if part is None:
            return None
        chat = self.identity.get(part).chat
        return int(chat.subject) if chat is not None else None

    def dev(self, profile: Any, name: str = "Phone", *, as_: Any = None) -> Any:
        """Устройство, заведённое владельцем (или `as_`) из чата."""
        with self.as_(as_ if as_ is not None else self.tg_of(profile)):
            return self.devices.add(profile, name).id

    def hand(self, device: Any, owner_tg: int, to_tg: int) -> Any:
        """Передать устройство кодом; ответ — профиль-держатель."""
        with self.as_(owner_tg):
            code = self.devices.handover(device).code
        with self.as_(to_tg):
            self.identity.claim(code, "", "")
        return self.devices.get(device).holder

    def reasons(self, device: Any) -> list[str]:
        return list(self.blocks.device(device).reasons)

    def profile_reasons(self, profile: Any) -> list[str]:
        return list(self.blocks.profile(profile).reasons)

    def pub(self, device: Any) -> str:
        """Нынешний открытый ключ пира записи (чтение договора `devices.wire`)."""
        return next(str(w.public_key) for w in self.devices.wire() if w.device == device)

    # ── счётчики ядра ────────────────────────────────────────────────────────
    def counters(self, device: Any, rx: int, tx: int = 0, hs: Moment | None = None) -> None:
        """Показания счётчиков пира записи в ядре (как их отдаст `peers.show`)."""
        self.wg.put(self.pub(device), rx, tx, hs)

    def poll(self) -> Any:
        """Такт опроса целиком — как в продукте: опрос, затем пределы."""
        return self.tick("traffic.poll")

    def new_month(self) -> None:
        """Месяц сменился тактом сброса: первый запуск такта фиксирует нынешний месяц (если отметки ещё нет),
        затем часы — на 1-е число следующего месяца, 01:00 пояса показа, и такт сбрасывает месяц."""
        self.tick("traffic.month")
        now = self.clock.now().astimezone(ZoneInfo(self.tz))
        self.clock.set(datetime(now.year, now.month, 1, 1, 0, tzinfo=ZoneInfo(self.tz)) + relativedelta(months=1))
        self.tick("traffic.month")

    def use(self, device: Any, total: int) -> None:
        """Расход месяца записи: счётчик её пира в ядре растёт на `total` байт между двумя опросами (пир,
        которого опрос ещё не видел, сначала показывается с нуля)."""
        pub = self.pub(device)
        cur = self.wg.peers[MAIN].get(pub)
        if cur is None:
            self.wg.put(pub, 0, 0)
            self.poll()
            rx, tx = 0, 0
        else:
            rx, tx = int(cur.rx), int(cur.tx)
        self.wg.put(pub, rx + total, tx, cur.handshake if cur is not None else None)
        self.poll()

    def month(self, device: Any) -> tuple[int, int]:
        u = self.traffic.of_device(device).month
        return int(u.rx), int(u.tx)

    @contextlib.contextmanager
    def admin_acts(self, tg: int = 1) -> Iterator[None]:
        with self.as_(tg):
            yield


def _own(made: Any) -> Any:
    return made[0] if isinstance(made, tuple) else made


def build_traffic(stack: Area) -> Any:
    """Сборка `traffic` по докстроке `traffic/build.py`."""
    from awgbot.agent.traffic import build as traffic_build
    from awgbot.agent.traffic._host import core as traffic_host
    return traffic_build.build(stack.base("traffic"), host=traffic_host.Core(stack.acct), users=stack.users,
                               devices=stack.devices, peers=stack.wg.api, health=stack.health.api,
                               blocks=stack.blocks, links=stack.bind("traffic.links"))


def traffic_lifecycle(api: Any) -> Any:
    """Догадка: исполнение `devices.Lifecycle` — `traffic/serves.py::Lifecycle(traffic_api)`."""
    from awgbot.agent.traffic import serves as traffic_serves
    return traffic_serves.Lifecycle(api)


def traffic_dependents(api: Any) -> Any:
    """Догадка: исполнение `users.Dependents` — `traffic/serves.py::Dependents(traffic_api)`."""
    from awgbot.agent.traffic import serves as traffic_serves
    return traffic_serves.Dependents(api)


_ = (AcctImage, Sequence)

__all__ = ["AREA", "Area", "FORMER", "GB", "Links", "SUBNET", "Wg", "ZONE", "acct_host", "build_traffic", "calendar", "moment",
           "traffic_dependents", "traffic_lifecycle"]
