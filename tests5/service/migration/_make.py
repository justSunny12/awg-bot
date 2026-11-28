"""Стенд модуля `migration` и догадки о его сборке — в одном месте.

Строки когорты переезда ссылаются на устройства (внешний ключ на `devices`, каскадом), двойники —
сами строки `devices`, коды передачи — у `identity`: поэтому под модулем стоят настоящие `access`, `identity`,
`users`, `devices`, `blocks` (стенд области «люди», `tests5/people/users/_make.py::People`), а соседи, которых
модуль только зовёт, — подставные по своим `Api`: `peers` (интерфейс окна, повышение, снятие), `traffic`
(рукопожатия, слияние счётчиков), `resolver` (резолвер окна), `slots` (устройство слота), `health` (модуль ядра).

Что взято из договора (`migration/api.py`, `migration/model.py`, докстрока `migration/build.py`):
- сборка: `build(base, *, host, peers, devices, users, traffic, resolver, configs, slots, identity,
  health, lock)`; `configs` — `protocol_put` (финал переезда сменой
  ядра); `lock` — манифест поставки (`AWG_GENERATION`, `AWG_PROTOCOL_ID`; стенд кладёт его в каталог теста по
  `supply=`, `None` — манифеста нет); сторона хоста — `migration/_host/core.py::Core` над клиентом службы хоста
  (`host.awg_gen`, `host.awg_gen_put`, `host.awg_prune`, `unit.restart`, `job.running` — идёт ли задание подъёма
  интерфейса, по умолчанию нет; `HostGen` — файл поколения: читается то, что записано);
- `peers` — `ifaces`, `heads` (конфиги каталога AWG: занятые порты и подсети), `params`, `iface_define`,
  `iface_promote`, `iface_retire`; `traffic` — `handshakes`; `resolver` — `moving_start`, `moving_promote`,
  `moving_cancel`, `users`;
- исполнения портов нижних (`migration/serves.py`): `Relocation(migration_api)` — порт `devices.Relocation`,
  `Window(migration_api)` — порт `peers.Window`, `Generation(migration_api)` — порт `configs.Generation`;
- такты `migration.watch` (`Every(WATCH_S)`, сдвиг 30 %, `wake=("traffic",)`, `wake_counters`, `acts="decision"`) и
  `migration.restart` (`OnDemand`, `Timer.after(RESTART_AFTER_S)` из `finish`), `migration.prepare` (`OnStart` через
  `PREPARE_AFTER_S`, `acts="host"`, повтор моментом возврата; будит его и `prepare`, оставивший имя занятым); шаги
  старта `migration.after_restart`, `migration.needed`; отметка «один раз» `migration.ready`.

Догадки (на стыке правится только этот файл):
- порт `devices.Relocation` на стенде исполняет `migration/serves.py::Relocation` (место `devices.relocation`
  стенда области заполняется им после сборки модуля); до сборки окно закрыто;
- интерфейс окна — `awg1` (первое свободное имя после основного `awg0`); подставной `peers` после `iface_define`
  показывает его в `ifaces()` ролью `moving`, а конфиг пиров (`Peering.lanes` стенда `devices`) — второй дорожкой;
  после `iface_promote` роли меняются местами, после `iface_retire` интерфейса окна нет;
- рукопожатие двойника — `traffic.handshakes` с моментом у записи; «счётчики закоммичены» — коммит владельца
  `traffic` вида «счётчики» (`st.counters()`);
- «перезапуск агента» — новая сборка модуля над той же базой, той же службой хоста и теми же соседями;
- в окне `devices.add` отвечает видимой записью пары — двойником (исходная — `twin_of is None` в `devices.pair`);
- состав переезда — живые устройства (рукопожатие старой записи за две недели, правило 4.2.0): `w.dev` по умолчанию
  ставит рукопожатие только что заведённому устройству.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from awgbot.agent.configs import api as configs_api
from awgbot.agent.health import api as health_api
from awgbot.agent.kernel.db import COUNTERS, DATA, Commit
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import Defined, Head, Iface
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.resolver.model import Users
from awgbot.agent.slots import api as slots_api
from awgbot.agent.sshaccess import api as sshaccess_api
from awgbot.agent.traffic import api as traffic_api
from awgbot.agent.traffic.model import Handshake
from awgbot.agent.health.model import AwgModule
from awgbot.core.host.model import AwgGen
from awgbot.core.model import Ran
from awgbot.proto.errors import ApiError
from awgbot.proto.types import Addr4, Moment, Net4
from tests5.kit import FakeClock, FakeHost, T0, fake, kernel_db, module_def
from tests5.people.devices._make import MAIN, NEXT, PREFIX, Wires
from tests5.people.users._make import STACK, People, _own

DNS = Addr4("198.51.100.1")                       # резолвер окна переезда


def moment(at: Any = None) -> Moment:
    return Moment((at or T0).isoformat(timespec="seconds"))


class Relocation:
    """Место порта `devices.Relocation` стенда: до сборки модуля окно закрыто, после — исполнение модуля."""

    def __init__(self) -> None:
        self.impl: Any = None
        self.devices: Any = None                  # ставит стенд области (`seal_devices`)
        self.port = self

    def state(self) -> Any:
        from awgbot.agent.devices.model import Relocating
        if self.impl is None:
            return Relocating(open=False, show_new=False, restart_pending=False)
        return self.impl.state()

    def twin(self, device: Any) -> Any:
        return self.impl.twin(device)


class Peers:
    """Интерфейсы сервера глазами `peers`: основной `awg0` и окно переезда после `iface_define`."""

    def __init__(self, wires: Wires) -> None:
        self.wires = wires
        self.main = MAIN
        self.window: str | None = None
        self.retired: list[str] = []
        self.confs: dict[str, Head] = {}              # конфиги каталога AWG без строки интерфейса (остаются и погашенными)
        self.api = fake(peers_api.Api, "peers.Api")
        self.api.answer_with("ifaces", self._ifaces)
        self.api.answer_with("iface_define", self._define)
        self.api.answer_with("iface_promote", self._promote)
        self.api.answer_with("iface_retire", self._retire)
        self.api.answer_with("heads", self._heads)
        self.api.answer_with("show", lambda iface: [])
        self.api.answer_with("occupied", lambda iface: sorted(self.wires.peers.get(iface, {}).values()))

    def _iface(self, name: str, role: str) -> Iface:
        prefix = PREFIX.get(name, "203.0.113")
        return Iface(name=name, role=role, subnet=Net4(f"{prefix}.0/24"), port=51820 if name == MAIN else 51821,  # type: ignore[arg-type]
                     declared=None)

    def _ifaces(self) -> list[Iface]:
        out = [self._iface(self.main, "main")]
        if self.window is not None:
            out.append(self._iface(self.window, "moving"))
        return out

    def _heads(self) -> list[Head]:
        """Конфиги каталога AWG — интерфейсы сервера (линков слотов и пары на стенде нет)."""
        rows = self._ifaces()
        names = {str(i.name) for i in rows}
        out = [Head(name=i.name, port=i.port, table_off=False, joining=False,  # type: ignore[arg-type]
                    addrs=(f"{PREFIX.get(i.name, '203.0.113')}.1/24",)) for i in rows]
        return out + [h for n, h in self.confs.items() if n not in names]

    def conf(self, name: str, prefix: str = "198.51.100", port: int | None = 51900) -> None:
        """Конфиг в каталоге AWG без строки интерфейса (оборванный подъём, погашенный прежний)."""
        self.confs[name] = Head(name=name, port=port, table_off=False, joining=False,  # type: ignore[arg-type]
                                addrs=(f"{prefix}.1/24",) if prefix else ())  # type: ignore[arg-type]

    def _define(self, iface: str, subnet_prefix: str, port: Any) -> Defined:
        self.window = iface
        self.wires.window()
        made = self._iface(iface, "moving")
        return Defined(iface=made, created=True, port=made.port if port is None else port)

    def _promote(self, iface: str) -> None:
        if iface != self.window:
            raise ApiError("failed", {"why": "no_iface"})
        self.main, self.window = iface, self.main

    def _retire(self, iface: str) -> bool:
        if iface == self.main:
            raise ApiError("failed", {"why": "main"})
        self.retired.append(iface)
        if iface == self.window:
            self.window = None
        return True


class Traffic:
    """Рукопожатия записей (`traffic.handshakes`) и слияния счётчиков (`traffic.merge`)."""

    def __init__(self) -> None:
        self.seen: dict[int, Moment] = {}
        self.api = fake(traffic_api.Api, "traffic.Api")
        self.api.answer_with("handshakes", lambda devices: [Handshake(device=d, at=self.seen.get(int(d)))
                                                            for d in devices])
        self.api.answer("merge", None)

    def online(self, device: Any, at: Any = None) -> None:
        self.seen[int(device)] = moment(at)


def resolver_fake() -> Any:
    r = fake(resolver_api.Api, "resolver.Api")
    r.answer("moving_start", DNS)
    r.answer("moving_cancel", None)
    r.answer("moving_promote", DNS)
    # после повышения DNS пользователей — свой резолвер (адрес двойников): его называет «интерфейс стал основным»
    r.answer("users", Users(dns1=DNS, dns2=None, own=DNS, mode="private", decision="none", installed=True,
                            listen=[DNS], active=True))
    return r


def slots_fake() -> Any:
    s = fake(slots_api.Api, "slots.Api")
    s.answer("by_device", None)
    s.answer("device_put", None)
    s.answer("keep_device_moved", None)
    s.answer("old_uplink", [])
    return s


class HostGen(FakeHost):
    """Служба хоста с файлом поколения AmneziaWG: `host.awg_gen` читает то, что записал `host.awg_gen_put`
    (`gen` — поколение основного интерфейса и цель переезда)."""

    def __init__(self, applied: int, target: int | None) -> None:
        super().__init__()
        self.gen: dict[str, int | None] = {"applied": applied, "target": target}
        self.answer_with("host.awg_gen", lambda: AwgGen(applied=self.gen["applied"], target=self.gen["target"],  # type: ignore[arg-type]
                                                        module_built=""))
        self.answer_with("host.awg_gen_put", self._put)

    def _put(self, applied: int, target: int | None) -> bool:
        same = (self.gen["applied"], self.gen["target"]) == (applied, target)
        self.gen.update(applied=applied, target=target)
        return not same


def host_fake(applied: int = 1, target: int | None = None) -> HostGen:
    host = HostGen(applied, target)
    host.answer("host.awg_prune", Ran(end="ok", how="nothing"))
    host.answer("unit.restart", None)
    host.answer("job.running", ())
    return host


class Mig(People):
    """Стек области «люди» и модуль переезда над одной базой и одними часами.

    `w.migration` — исполнитель модуля; `w.peers`, `w.traffic`, `w.resolver`, `w.slots`, `w.health`, `w.host` —
    соседи и служба хоста; `w.wires` — пиры конфигов (порт `Peering` у `devices`)."""

    def __init__(self, tmp_path: str | Path, *, host: FakeHost | None = None,
                 settings: dict[str, object] | None = None, supply: tuple[int, str] | None = None) -> None:
        # манифест поставки (`build.py`, аргумент `lock`): поколение AmneziaWG и идентификатор протокола; `None` —
        # манифеста у сборки нет (поколением поставка не управляет)
        self.lock: Path | None = None
        if supply is not None:
            self.lock = Path(tmp_path) / "awg.lock"
            self.lock.write_text(f"AWG_GENERATION={supply[0]}\nAWG_PROTOCOL_ID={supply[1]}\n")
        self.reloc = Relocation()
        self.wires = Wires()
        self.peers = Peers(self.wires)
        self.traffic = Traffic()
        self.resolver = resolver_fake()
        self.slots = slots_fake()
        self.configs = fake(configs_api.Api, "configs.Api")
        self.configs.answer("protocol_put", True)
        self.health = fake(health_api.Api, "health.Api")
        self.listeners = fake(sshaccess_api.Api, "sshaccess.Api")   # кто слушает порт на хосте: по умолчанию никто
        self.listeners.answer("port_busy", None)
        self.health.answer("awg_module", AwgModule(version="1.0.0", srcversion="DUMMY"))
        self.host = host or host_fake()
        # как стенд области (`People.__init__`), но схема базы — и модуля переезда
        self.names = STACK + ("migration",)
        self.role = "server"
        self.clock = FakeClock()
        self.kernel = kernel_db(Path(tmp_path) / "agent.db", tuple(module_def(m) for m in self.names))
        self._actor = [None]
        self.layers = {}
        self._settings = dict(settings or {})
        self.extra_dependents = ()
        self.extra_lifecycle = ()
        self.ports = {"wires": self.wires, "window": self.reloc}
        self.binds = {}
        self._build()

    def _seal(self) -> None:
        super()._seal()
        self._put("migration", _own(build_migration(self)))
        self.reloc.impl = migration_serves("Relocation", self.migration)

    def rebuild(self) -> Any:
        """Перезапуск агента глазами модуля: новая сборка над той же базой и теми же соседями; шаги старта."""
        self.layers["migration"].sched.jobs.clear()
        self._put("migration", _own(build_migration(self)))
        self.reloc.impl = migration_serves("Relocation", self.migration)
        self.events("migration").clear()
        return self.layers["migration"].built

    @property
    def migration(self) -> Any:
        return self.api("migration")

    @property
    def mig_events(self) -> Any:
        return self.events("migration")

    def tick(self, job: str) -> Any:
        return self.sched("migration").tick(job)

    def counters(self) -> None:
        """Слово теста: `traffic` закоммитил счётчики (опрос записал рукопожатия)."""
        self.sched("migration").committed(Commit(COUNTERS, frozenset({"traffic"})))

    def data_commit(self, owner: str) -> None:
        self.sched("migration").committed(Commit(DATA, frozenset({owner})))

    def admin_as(self) -> Any:
        return self.as_(1)

    # ── люди и устройства операциями договоров ──────────────────────────────
    def tg_of(self, profile: Any) -> int | None:
        part = self.users.get(profile).participant
        chat = self.identity.get(part).chat if part is not None else None
        return int(chat.subject) if chat is not None else None

    def dev(self, profile: Any, name: str = "Phone", *, live: bool = True) -> Any:
        """Устройство, заведённое владельцем профиля из чата. `live` — оно выходило на связь только что
        (рукопожатие старой записи): состав переезда — живые устройства, выходившие на связь за две недели
        (правило 4.2.0), молчащие двойника получают, но в готовность не входят."""
        with self.as_(self.tg_of(profile)):
            got = self.devices.add(profile, name).id
        if live:
            self.traffic.online(got)
        return got

    def twin(self, device: Any) -> Any:
        """Двойник записи (`None` — пары нет): вторая запись пары, помеченная двойником."""
        found = [d.id for d in self.devices.pair(device) if d.twin_of == device]
        return found[0] if found else None

    def prepared(self) -> Any:
        """Второй интерфейс поднят (`prepare` администратором из чата)."""
        with self.admin_as():
            return self.migration.prepare(None, "")

    def started(self) -> Any:
        self.prepared()
        with self.admin_as():
            return self.migration.start()


def build_migration(w: Mig) -> Any:
    """Сборка `migration` по подписи `migration/build.py`."""
    from awgbot.agent.migration import build as migration_build
    from awgbot.agent.migration._host import core as migration_host
    return migration_build.build(w.base("migration"), host=migration_host.Core(w.host),
                                 peers=w.peers.api, devices=w.devices, users=w.users, traffic=w.traffic.api,
                                 resolver=w.resolver, configs=w.configs, slots=w.slots, health=w.health,
                                 identity=w.identity, lock=w.lock, sshaccess=w.listeners)


def migration_serves(name: str, api: Any) -> Any:
    """Догадка: исполнения портов нижних — классы `migration/serves.py`, конструктор берёт исполнителя `Api`."""
    from awgbot.agent.migration import serves as serves_mod
    return getattr(serves_mod, name)(api)


class TwinsSeen:
    """`devices` глазами модуля с записями, которых настоящая схема не допускает (два двойника одной записи — след
    гонки включения прежних выпусков): `all()` — заданные записи, `twin_drop` — записывает и отвечает «снят»; прочее
    — настоящему `devices` стенда."""

    def __init__(self, real: Any, records: list[Any]) -> None:
        self._real = real
        self.records = records
        self.dropped: list[int] = []

    def all(self) -> list[Any]:
        return list(self.records)

    def twin_drop(self, device: Any) -> bool:
        self.dropped.append(int(device))
        return True

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)


def over_devices(w: Mig, devices: Any) -> Any:
    """Модуль заново собран над подменённым `devices` (та же база, те же прочие соседи) — исполнитель."""
    from awgbot.agent.migration import build as migration_build
    from awgbot.agent.migration._host import core as migration_host
    w.layers["migration"].sched.jobs.clear()
    made = migration_build.build(w.base("migration"), host=migration_host.Core(w.host),
                                 peers=w.peers.api, devices=devices,
                                 users=w.users, traffic=w.traffic.api, resolver=w.resolver, configs=w.configs,
                                 slots=w.slots, health=w.health, identity=w.identity, lock=w.lock,
                                 sshaccess=w.listeners)
    w._put("migration", _own(made))
    return w.migration


_ = (NEXT,)

__all__ = ["DNS", "MAIN", "Mig", "NEXT", "Peers", "Relocation", "Traffic", "build_migration", "host_fake",
           "migration_serves", "moment", "over_devices", "resolver_fake", "slots_fake", "TwinsSeen"]
