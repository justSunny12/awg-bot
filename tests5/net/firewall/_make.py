"""Как тесты поднимают модуль `firewall` — все догадки о том, чего договор не называет, в одном месте.

Что взято из договора: `firewall/api.py` — протоколы `Inbound` и `Table` (`Api` сервера — оба), порты у себя
`Sections` (резерв; ролям без пары — `firewall/serves.py::NoSections`) и `Sshd` (`sshaccess`); нужды —
`devices.admin_addresses()`, `peers.ifaces()`, `peers.heads()`, `resolver.admin()`, `slots.fw_links()`,
`channel_ports()`, `lan_space()`, `channel_touch()`, `smb_sync()`; сторона хоста — `fw.host_put`, `host_try`,
`host_try_end`, `host_state`, `host_set`, `host_accepted`, `host_render`, `host_relay`, `route.default_devs`,
`host.fw_rivals`; такты `firewall.sync` (период `monitor`) и `firewall.trial` (по сроку пробы); исполнения
портов нижних `routing.Nat`, `slots.Filter`; имена списка входа разрешаются из процесса агента (≤ 3 с на имя,
память ответа 15 мин, DNS молчит — прежний ответ).

Догадки (на стыке правится только этот файл):
- `firewall/build.py::build(base, *, host, devices, peers, resolver, slots, sections, sshd, names)`; места
  портов `sections`, `sshd` — `Bind`;
- сторона хоста — `firewall._host.core.Core(host_client)`;
- разрешение имён — порт сети модуля (аргумент сборки `names`) с одним методом `resolve(name) -> list[str]`:
  адреса IPv4 и IPv6 записью без длины; имени нет — пусто; DNS молчит — `OSError`. Срок и память ответа —
  внутри модуля (по часам `Base.clock`);
- `firewall/serves.py`: `Nat(firewall_api)` — исполнение `routing.Nat`, `Filter(firewall_api)` — исполнение
  `slots.Filter`; конструкторы берут исполнителя `Api` модуля;
- канал действия — по актору вызова: `cli:<пользователь>` — терминал, `telegram:<номер>` — чат (`firewall.model.By`).

`Scene` — служба хоста таблицы глазами модуля: принятая спецификация, пробная в ядре и её срок по часам стенда,
«срок вышел, а принятая не вернулась» (`stuck`), перезапуск службы хоста, оборвавший пробу (`cut_by_restart`).
"""
from __future__ import annotations

import ipaddress
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable

from awgbot.agent.devices import api as devices_api
from awgbot.agent.firewall import api as firewall_api
from awgbot.agent.firewall.model import Extra
from awgbot.agent.kernel.host import HostRefusal, HostRefused
from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import Head, Iface
from awgbot.agent.resolver import api as resolver_api
from awgbot.agent.resolver.model import Admin
from awgbot.agent.slots import api as slots_api
from awgbot.agent.slots.model import ChannelPorts, LinkFact
from awgbot.core.fw.model import HostPut, HostSpec, HostState, Relay, SetLive
from awgbot.core.host.model import Rivals
from tests5.kit import FakeClock, FakeHost, Stand, bound, fake, stand

MAIN, MOVING = "awg0", "awg1"
SUBNET, MOVING_SUBNET = "10.8.1.0/24", "10.8.2.0/24"
ADMIN = "10.8.1.2"                      # устройство администратора в туннеле
CHAT, TERMINAL = "telegram:100200300", "cli:root"


def nets(items: Iterable[str]) -> set[Any]:
    """Записи набора как сети (адрес — /32): форма записи (`10.8.1.5` или `10.8.1.5/32`) — дело службы хоста."""
    return {ipaddress.ip_network(x, strict=False) for x in items}


def ports_of(spec: HostSpec) -> set[int]:
    """Порты постоянного правила входа из туннеля: пустой перечень — порт таблицы (договор `HostSpec`)."""
    return set(spec.tunnel_ssh_ports) or {spec.ssh_port}


class Scene:
    """Служба хоста таблицы `inet awg_bot_guard`: отвечает из своего состояния, пишет журнал вызовов."""

    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.host = FakeHost()
        self.accepted: HostSpec | None = None
        self.trial: HostSpec | None = None
        self.until: datetime | None = None
        self.stuck = False                       # срок пробы вышел, а принятая в ядро не вернулась
        self.rivals = Rivals(ufw=False, firewalld=False)
        self.fail: dict[str, HostRefusal] = {}
        self.journal: list[tuple[str, dict[str, Any]]] = []
        h = self.host
        for op, fn in {
            "fw.host_put": self._put,
            "fw.host_try": self._try,
            "fw.host_try_end": self._try_end,
            "fw.host_state": self._state,
            "fw.host_set": self._set,
            "fw.host_accepted": lambda: self.accepted,
            "fw.host_render": lambda spec: "table inet awg_bot_guard { DUMMY }",
            "fw.host_relay": lambda: Relay(present=False, packets=0),
            "route.default_devs": lambda: ("eth0",),
            "host.fw_rivals": lambda: self.rivals,
        }.items():
            h.answer_with(op, self._logged(op, fn))

    # ── обстановка ───────────────────────────────────────────────────────────
    def _logged(self, op: str, fn: Callable[..., Any]) -> Callable[..., Any]:
        def run(**args: Any) -> Any:
            self.journal.append((op, dict(args)))
            refusal = self.fail.get(op)
            if refusal is not None:
                raise HostRefused(refusal)
            return fn(**args)
        return run

    def refuse(self, op: str, code: str = "failed", why: str = "exit") -> None:
        self.fail[op] = HostRefusal(op=op, code=code, why=why, detail="DUMMY")          # type: ignore[arg-type]

    def allow(self, op: str) -> None:
        self.fail.pop(op, None)

    def _left(self) -> int:
        if self.trial is None or self.until is None:
            return 0
        return max(0, int((self.until - self.clock.now()).total_seconds()))

    def _settle(self) -> None:
        """Срок пробы вышел — служба хоста сама возвращает принятую (если не `stuck`)."""
        if self.trial is not None and self._left() == 0 and not self.stuck:
            self.trial, self.until = None, None

    def cut_by_restart(self) -> None:
        """Служба хоста перезапустилась посреди пробы: в ядре — принятая, пробы нет."""
        self.trial, self.until = None, None

    # ── операции ─────────────────────────────────────────────────────────────
    def _put(self, spec: HostSpec) -> HostPut:
        self._settle()
        if self.trial is not None and self._left() == 0:        # срок вышел, принятая не вернулась
            self.trial, self.until, self.stuck = None, None, False
            changed = spec != self.accepted
            self.accepted = spec
            return HostPut(changed=changed, try_ended=True)
        if spec == self.accepted:
            return HostPut(changed=False, try_ended=False)       # в окне пробы хост не трогается
        ended = self.trial is not None
        self.trial, self.until = None, None
        self.accepted = spec
        return HostPut(changed=True, try_ended=ended)

    def _try(self, spec: HostSpec, seconds: int) -> None:
        self._settle()
        if self.accepted is None:
            raise HostRefused(HostRefusal(op="fw.host_try", code="invalid", why="unknown", detail=""))
        if self.trial is None:
            self.until = self.clock.now() + timedelta(seconds=seconds)
        self.trial = spec

    def _try_end(self) -> bool:
        self._settle()
        had = self.trial is not None
        self.trial, self.until, self.stuck = None, None, False
        return had

    def _state(self) -> HostState:
        self._settle()
        over = self.trial is not None and self._left() == 0
        live = self.trial or self.accepted
        return HostState(table=live is not None, accepted=self.accepted is not None, in_file=self.accepted is not None,
                         nat=bool(live is not None and live.nat), try_left=0 if over else self._left(), try_over=over)

    def _set(self, name: str) -> SetLive:
        live = self.trial or self.accepted
        if live is None:
            return SetLive(present=False)
        field = {"admin4": "tunnel_admin4", "ssh_allow4": "ssh_allow4", "ssh_allow6": "ssh_allow6",
                 "tunnel_nets4": "tunnel_nets4"}.get(name)
        return SetLive(present=True, elems=tuple(getattr(live, field)) if field else ())

    # ── журнал ───────────────────────────────────────────────────────────────
    def ops(self, prefix: str = "") -> list[str]:
        return [op for op, _ in self.journal if op.startswith(prefix)]

    def puts(self) -> list[HostSpec]:
        """Спецификации, которые модуль просил принять, по порядку."""
        return [a["spec"] for op, a in self.journal if op == "fw.host_put"]

    def tries(self) -> list[tuple[HostSpec, int]]:
        return [(a["spec"], a["seconds"]) for op, a in self.journal if op == "fw.host_try"]

    def accept(self, **fields: Any) -> HostSpec:
        """Принятая таблица прежнего процесса (как её отдаёт `host_accepted`)."""
        self.accepted = HostSpec(ssh_port=22, **fields)
        return self.accepted


class Names:
    """Порт разрешения имён: `table` — имя → адреса; имени нет в `table` — пусто; в `silent` — DNS молчит."""

    def __init__(self, table: dict[str, list[str]] | None = None) -> None:
        self.table = dict(table or {})
        self.silent: set[str] = set()
        self.asked: list[str] = []

    def resolve(self, name: str) -> list[str]:
        self.asked.append(name)
        if name in self.silent:
            raise OSError("DUMMY: DNS не ответил")
        return list(self.table.get(name, []))


class World:
    """Соседи модуля firewall одного стенда: их ответы задаются полями, вызовы — в журналах подставных."""

    def __init__(self, clock: FakeClock, *, admins: Iterable[str] = (ADMIN,), moving: bool = False,
                 sshd: Iterable[int] | None = (22,), names: Names | None = None) -> None:
        self.scene = Scene(clock)
        self.admins = list(admins)
        self.moving = moving
        self.sshd_ports = None if sshd is None else list(sshd)
        self.links: list[LinkFact] = []
        self.extra = Extra()
        self.names = names or Names()
        self.devices = fake(devices_api.Api)
        self.devices.answer_with("admin_addresses", lambda: list(self.admins))
        self.peers = fake(peers_api.Api)
        self.peers.answer_with("ifaces", self._ifaces)
        self.peers.answer_with("heads", self._heads)
        self.resolver = fake(resolver_api.Api)
        self.resolver.answer("admin", Admin(addr="10.8.0.53", installed=False, serving=None))
        self.slots = fake(slots_api.Api)
        self.slots.answer_with("fw_links", lambda: list(self.links))
        self.slots.answer("channel_ports", ChannelPorts(port=None, extra=[]))
        self.slots.answer("lan_space", None)
        self.slots.answer("channel_touch", None)
        self.slots.answer("smb_sync", False)
        self.sections = fake(firewall_api.Sections)
        self.sections.answer_with("extra", lambda: self.extra)
        self.sshd = fake(firewall_api.Sshd)
        self.sshd.answer_with("listening", lambda: None if self.sshd_ports is None else list(self.sshd_ports))

    def _ifaces(self) -> list[Iface]:
        out = [Iface(name=MAIN, role="main", subnet=SUBNET, port=51820, declared=None)]
        if self.moving:
            out.append(Iface(name=MOVING, role="moving", subnet=MOVING_SUBNET, port=51821, declared=None))
        return out

    def _heads(self) -> list[Head]:
        out = [Head(name=MAIN, port=51820, table_off=False, joining=False, addrs=("10.8.1.1/24",))]
        if self.moving:
            out.append(Head(name=MOVING, port=51821, table_off=False, joining=False, addrs=("10.8.2.1/24",)))
        return out

    def link(self, name: str, *, port: int = 51900, gw4: str = "10.9.0.2", vps4: str = "10.9.0.1",
             quarantined: bool = False, transit: bool = True) -> LinkFact:
        fact = LinkFact(link=name, port=port, gw4=gw4, vps4=vps4, quarantined=quarantined, transit=transit)
        self.links.append(fact)
        return fact


def fw_stand(tmp_path: str | Path, *, settings: dict[str, object] | None = None, admins: Iterable[str] = (ADMIN,),
             moving: bool = False, sshd: Iterable[int] | None = (22,), names: Names | None = None,
             role: str = "server", clock: FakeClock | None = None,
             prepare: Callable[[World], None] | None = None) -> tuple[Stand, World]:
    """Модуль firewall своей сборкой; `prepare` — правка обстановки до сборки (принятая таблица прежнего процесса)."""
    from awgbot.agent.firewall import build as firewall_build
    from awgbot.agent.firewall._host import core as firewall_host
    clock = clock or FakeClock()
    w = World(clock, admins=admins, moving=moving, sshd=sshd, names=names)
    if prepare is not None:
        prepare(w)
    Path(tmp_path).mkdir(parents=True, exist_ok=True)
    st = stand(firewall_build.build, "firewall", tmp_path, role=role, settings=settings, clock=clock,  # type: ignore[arg-type]
               host=firewall_host.Core(w.scene.host), devices=w.devices, peers=w.peers, resolver=w.resolver,
               slots=w.slots, sections=bound(w.sections, "firewall.sections"), sshd=bound(w.sshd, "firewall.sshd"),
               names=w.names)
    return st, w


def rebuild(st: Stand, w: World) -> Any:
    """Перезапуск процесса глазами модуля: новая сборка над той же базой, теми же соседями и службой хоста."""
    from awgbot.agent.firewall import build as firewall_build
    from awgbot.agent.firewall._host import core as firewall_host
    made = firewall_build.build(st.base, host=firewall_host.Core(w.scene.host), devices=w.devices, peers=w.peers,
                                resolver=w.resolver, slots=w.slots, sections=bound(w.sections, "firewall.sections"),
                                sshd=bound(w.sshd, "firewall.sshd"), names=w.names)
    return (made[0] if isinstance(made, tuple) else made).api


def on(*allow: str, **more: object) -> dict[str, object]:
    """Настройки: фильтр включён, список входа `allow`."""
    return {"app.firewall.enabled": True, "app.firewall.ssh_allow": list(allow), **more}


def off(*allow: str, **more: object) -> dict[str, object]:
    """Настройки: фильтр выключен, список входа `allow`."""
    return {"app.firewall.enabled": False, "app.firewall.ssh_allow": list(allow), **more}


def last_put(w: World) -> HostSpec:
    puts = w.scene.puts()
    assert puts, "таблица ни разу не ставилась"
    return puts[-1]


def nat_port(st: Stand) -> Any:
    from awgbot.agent.firewall import serves as firewall_serves
    return firewall_serves.Nat(st.api)


def filter_port(st: Stand) -> Any:
    from awgbot.agent.firewall import serves as firewall_serves
    return firewall_serves.Filter(st.api)


def tick(st: Stand, name: str = "firewall.sync") -> Any:
    st.act_as(None)
    return st.tick(name)



__all__ = ["ADMIN", "CHAT", "MAIN", "MOVING", "MOVING_SUBNET", "Names", "SUBNET", "Scene", "TERMINAL", "World",
           "filter_port", "fw_stand", "last_put", "nat_port", "nets", "off", "on", "ports_of", "rebuild", "tick"]
