"""Как тесты поднимают модуль `resolver` — все догадки о том, чего договор не называет, в одном месте.

Что взято из договора: `resolver/build.py::build(base, …) -> Built[Api]`; нужда — `peers.Api` (`ifaces`: подсети
пользователей); служба хоста — операции `dns.*` и `job.wait`; такт `resolver.watch`, шаг старта
`resolver.offer`; проба — запрос `UDP :53` из процесса агента (`PROBE_S` × `PROBE_TRIES`), не служба хоста.

Догадки (на стыке правится только этот файл):
- `resolver.build.build(base, *, host, peers, net)`; сторона хоста — `resolver._host.core.Core(host_client)`;
- привязка экземпляра — `dns.resolver_bind`; стенд, которому тест её не задал, отвечает «свой держит свой адрес»
  (`bind_of()`): такт и замечания без беды привязки, как до неё;
- проба наружу — порт сети модуля `resolver._net.Net` (аргумент сборки `net`):
  `answers(addr, *, refusal_is_answer=False) -> bool` — ответил ли резолвер на `addr:53`; отказ (SERVFAIL, REFUSED)
  — ответ, только когда вызывающий так попросил; срок и попытки (`PROBE_S` × `PROBE_TRIES`) — внутри исполнения
  порта (`_net.Udp53`); у подставной сети отказывающие адреса — отдельный список `refusing`.
"""
from __future__ import annotations

from pathlib import Path

from awgbot.agent.peers import api as peers_api
from awgbot.agent.peers.model import Iface
from awgbot.agent.resolver import model as resolver_model
from awgbot.core.dns.model import AdminDns, DnsBind, PortHolder, UsersDns
from awgbot.core.job.model import Job, Started
from awgbot.core.model import Ran
from awgbot.proto.types import IfName, Net4, Port
from tests5.kit import FakeClock, FakeHost, Stand, fake, stand

MAIN, MOVING = "awg0", "awg1"
OWN = "10.8.1.1"                                    # свой резолвер пользователей — первый адрес подсети основного
TWIN = "10.8.2.1"                                   # адрес подсети интерфейса окна переезда
JOB = "fedcba9876543210"


class FakeDns:
    """Сеть пробы по протоколу `resolver._net.Net`: `up` — адреса, которые отвечают; `refusing` — отвечают отказом
    (ответ — только тому, кто считает отказ ответом); `asked` — вопросы по порядку."""

    def __init__(self, *up: str, refusing: tuple[str, ...] = ()) -> None:
        self.up = set(up)
        self.refusing = set(refusing)
        self.asked: list[str] = []

    def answers(self, addr: str, *, refusal_is_answer: bool = False) -> bool:
        self.asked.append(addr)
        return addr in self.up or (refusal_is_answer and addr in self.refusing)

    def addrs(self) -> list[str]:
        return list(self.asked)


def ifaces(*, moving: bool = False) -> list[Iface]:
    out = [Iface(name=IfName(MAIN), role="main", subnet=Net4("10.8.1.0/24"), port=Port(51820), declared=None)]
    if moving:
        out.append(Iface(name=IfName(MOVING), role="moving", subnet=Net4("10.8.2.0/24"), port=Port(51821), declared=None))
    return out


def users_dns(*, installed: bool = True, listen: tuple[str, ...] = (OWN,), active: bool | None = True) -> UsersDns:
    return UsersDns(installed=installed, listen=listen, active=active)                  # type: ignore[arg-type]


def admin_dns(*, installed: bool = True, upstream: str | None = OWN, active: bool | None = True) -> AdminDns:
    return AdminDns(installed=installed, upstream=upstream, active=active)              # type: ignore[arg-type]


def bind_of(*, active: bool | None = True, users: tuple[str, ...] = (OWN,), intercept: tuple[str, ...] = (),
            own: tuple[str, ...] | None = None, holders: tuple[tuple[str, str | None, str | None], ...] = (),
            host_dns: bool = False, up_s: int | None = None, starting: bool = False) -> DnsBind:
    """Привязка экземпляра; `own` по умолчанию — все его адреса при запущенном юните; `holders` — (адрес, имя,
    группа процессов); `up_s` — сколько секунд юнит запущен (не узнать — `None`); `starting` — юнит поднимается."""
    if own is None:
        own = (*users, *intercept) if active else ()
    return DnsBind(active=active, users=users, intercept=intercept, own=own, host_dns=host_dns, up_s=up_s,  # type: ignore[arg-type]
                   starting=starting,
                   holders=tuple(PortHolder(addr=a, proc=p, group=g) for a, p, g in holders))  # type: ignore[arg-type]


def job_done(host: FakeHost, how: str = "added", *, end: str = "ok", why: str | None = None,
             warns: tuple[str, ...] = ()) -> None:
    """Задание `usersdns` закончилось исходом `end` (удача — с предупреждениями `warns`)."""
    ran = Ran(end=end, how=how if end == "ok" else None, why=why, warns=warns)          # type: ignore[arg-type]
    host.answer("job.wait", Job(id=JOB, kind="usersdns", ran=ran))                     # type: ignore[arg-type]


def started(host: FakeHost, *ops: str) -> None:
    for op in ops:
        host.answer(op, Started(job=JOB))


def resolver_stand(tmp_path: str | Path, *, host: FakeHost | None = None, net: FakeDns | None = None,
                   moving: bool = False, settings: dict[str, object] | None = None, role: str = "server",
                   clock: FakeClock | None = None) -> Stand:
    """Модуль resolver своей сборкой; `st.fakehost`, `st.net`, `st.peers` — подставные. Без `host` — служба хоста,
    которая отвечает только на чтения: резолвер пользователей стоит на своём адресе, администратора — нет."""
    from awgbot.agent.resolver import build as resolver_build
    from awgbot.agent.resolver._host import core as resolver_host
    if host is None:                                         # чтения по умолчанию: резолвер пользователей стоит
        host = FakeHost()
        host.answer("dns.users_state", users_dns())
        host.answer("dns.admin_state", admin_dns(installed=False, upstream=None, active=None))
    if not host.programmed("dns.resolver_bind"):
        host.answer("dns.resolver_bind", bind_of())
    net = net or FakeDns()
    Path(tmp_path).mkdir(parents=True, exist_ok=True)          # стенды одного теста — в своих подкаталогах
    peers = fake(peers_api.Api)
    peers.answer("ifaces", ifaces(moving=moving))
    peers.answer("former", [])
    st = stand(resolver_build.build, "resolver", tmp_path, role=role, settings=settings,   # type: ignore[arg-type]
               clock=clock, host=resolver_host.Core(host), peers=peers, net=net)   # type: ignore[arg-type]
    st.fakehost = host                                       # type: ignore[attr-defined]
    st.net = net                                             # type: ignore[attr-defined]
    st.peers = peers                                         # type: ignore[attr-defined]
    return st


PRIVATE = {"app.client_config.dns1": OWN, "app.client_config.dns2": OWN}


def private(**more: object) -> dict[str, object]:
    """Настройки: оба выдаваемых адреса — свой резолвер."""
    return {**PRIVATE, **more}


__all__ = ["resolver_model", "FakeDns", "JOB", "MAIN", "MOVING", "OWN", "PRIVATE", "TWIN", "admin_dns", "bind_of", "ifaces", "job_done",
           "private", "resolver_stand", "started", "users_dns"]
