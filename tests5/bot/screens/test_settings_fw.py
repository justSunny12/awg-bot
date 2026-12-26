"""«🛡 SSH-доступ» администратора — эталоны на стенде над собранной ролью сервера: порт входа, кому открыт вход из туннеля
и снаружи, список адресов страницами, тумблер фильтра, ввод адресов и порта слоем, отказы агента словами. Список и фильтр
мира пишет сам администратор операциями, как из чата; sshd, владельца его конфига и вторых владельцев правил задаёт модель
хоста.

Цена ошибки: администратор видит фильтр включённым, когда вход открыт всем, или «изменить» у порта, который ведёт другая
программа; новый порт ушёл в таблицу, а экран показывает прежний без «меняю».
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import cast

import pytest

from awgbot.agent.firewall import api as firewall_api
from awgbot.agent.kernel.host import HostRefused
from awgbot.agent.settings import api as settings_api
from awgbot.bot.keyboards.common import entry_tag
from awgbot.core.fw.model import HostPut, HostSpec
from awgbot.core.host.model import PortHolder, Rivals, SshdKind, SshdOwner, Started
from awgbot.core.job.model import JobId
from awgbot.proto.errors import HostRefusal
from awgbot.proto.types import Port
from tests5.bot.screens.kit import catalog
from tests5.bot.screens.kit import world as W
from tests5.bot.screens.kit import world_admin as A
from tests5.bot.screens.kit.shots import Shot, WorldFn, press, start, stand, take, text
from tests5.bot.screens.kit.world import ADMIN, World
from tests5.bot.screens.test_admin_main import named_host  # noqa: F401 — фикстура

IP1, IP2 = "203.0.113.5", "198.51.100.0/24"
OPEN, ALLOW, PORT = "set:fw:open::", "set:fw:edit:app.firewall.ssh_allow:", "set:fw:edit:app.network.ssh_port:"
ON = "set:fw:toggle:app.firewall.enabled:on"
Host = Callable[[World], None]


def _answer(w: World, op: str, fn: Callable[..., object]) -> None:
    w.agent.host.reset(op).answer_with(op, fn)


def listening(*ports: int) -> Host:
    """sshd слушает `ports` (пусто — не запущен), и те же порты применил бы по конфигу."""
    def put(w: World) -> None:
        for op in ("host.sshd_listening", "host.sshd_effective"):
            _answer(w, op, lambda: tuple(Port(p) for p in ports))
    return put


def owned(kind: str, files: Sequence[str] = (), detail: str = "") -> Host:
    def put(w: World) -> None:
        _answer(w, "host.sshd_owner", lambda: SshdOwner(kind=cast(SshdKind, kind), port=Port(22), detail=detail,
                                                         files=tuple(files)))
    return put


def rivals(*, ufw: bool = False, firewalld: bool = False) -> Host:
    def put(w: World) -> None:
        _answer(w, "host.fw_rivals", lambda: Rivals(ufw=ufw, firewalld=firewalld))
    return put


def busy(taken: int, proc: str | None) -> Host:
    """Порт `taken` занят процессом `proc` (`None` — имени не видно); прочие свободны, кроме своего порта sshd."""
    def put(w: World) -> None:
        _answer(w, "host.port_busy", lambda port: PortHolder(proc=proc) if port == taken else
                PortHolder(proc="sshd") if port == 22 else None)
    return put


def moving(w: World) -> None:
    """Смена порта sshd принимается заданием; такт, который доводит его исход, у стенда сам не идёт."""
    busy(0, None)(w)

    def start_(port: int) -> Started:
        job = JobId(f"{len(w.agent.model.jobs) + 1:016x}")
        w.agent.model.jobs[job] = "sshdport"
        return Started(job=job)
    _answer(w, "host.sshd_port_put", start_)


def unfiltered(w: World) -> None:
    """Таблица с фильтром не ставится: служба хоста отказывает, а без фильтра — ставит, как прежде."""
    links = w.agent.model.links

    def put(spec: HostSpec) -> HostPut:
        if spec.filter:
            raise HostRefused(HostRefusal(op="fw.host_put", code="failed", why="exit", detail="nft: Operation not permitted",
                                          path="", kind=""))
        return links.host_put(spec)
    _answer(w, "fw.host_put", put)


def silent(w: World) -> None:
    """Служба хоста не отвечает о таблице, sshd и его конфиге."""
    for op in ("fw.host_state", "host.sshd_listening", "host.sshd_owner", "host.fw_rivals"):
        w.agent.host.reset(op).refuse(op, "unavailable", why="", detail="")


def held(entries: Sequence[str] = (), *hosts: Host, on: bool = False, conf: dict[str, str] | None = None) -> WorldFn:
    """Установка с людьми; список адресов `entries` и фильтр `on` — операциями администратора; `hosts` — что модель хоста
    говорит о sshd и правилах после того, как мир собран."""
    async def build(w: World) -> None:
        await A.people(w)
        if entries:
            await w.wire(w.admin, firewall_api.Api, "firewall", "allow_add", list(entries))
        if on:
            await w.wire(w.admin, firewall_api.Api, "firewall", "enable")
        for key, value in (conf or {}).items():
            await w.wire(w.admin, settings_api.Api, "settings", "set", key, value)
        await A.finish(w)
        for one in hosts:
            one(w)
        await W.seen(w, w.admin, "Admin")
    return build


def opened() -> tuple:
    return start(""), press("set:root:open::"), press(OPEN)


def _shot(sid: str, steps: tuple, world: WorldFn | None = None, *, ready: tuple = (start(""),), title: str = "") -> Shot:
    return Shot(sid, "admin", steps, world or held(), title or catalog.load("admin")[sid][0], me=ADMIN, ready=ready)


def _del(n: int, entry: str) -> str:
    return f"set:fw:do:del:{n}.{entry_tag(entry)}"


MANY = tuple(f"203.0.113.{n}" for n in range(1, 8))
FIFTEEN = " ".join(f"198.51.100.{n}" for n in range(1, 16))
# раздел, когда служба хоста молчит, у 4.2.0 в наборе не было
ADDED = {"adm.set.fw.silent"}
REMOVED = {
    # кнопки таймера отката терминала и финишеры смены порта: срока отката в 5.0.0 нет, отказ ввода оставляет ввод живым
    "adm.set.fw.confirm", "adm.set.fw.rollback", "adm.set.fw.port.retry", "adm.set.fw.port.back",
    # отказ sshd приходит событием исхода смены (`evt_firewall_ssh_port_change`), а не строкой раздела после ввода
    "adm.set.fw.port.refused",
    # имена, которые не резолвятся, — знаком в своей строке таблицы: «весь список» и снимки добавленного не нужны; сеть
    # стенда закрыта, и имя в списке стенд разрешал бы ею — «не резолвится» проверяют tests5/bot/settings/test_fw.py
    "adm.set.fw.unresolved", "adm.list.fwunres.screen", "adm.list.fwunres", "adm.list.fwunres.empty",
    "adm.snap.fw.open", "adm.snap.fw.back", "adm.snap.trace.fw",
}
SHOTS = (
    _shot("adm.set.fw", (press(OPEN),)),
    _shot("adm.set.fw.allow", (press(OPEN),), held((IP1, IP2))),
    _shot("adm.set.fw.on", (press(OPEN),), held((IP1, IP2), on=True)),
    _shot("adm.set.fw.on.empty", (press(OPEN),), held(conf={"app.firewall.enabled": "true"})),
    _shot("adm.set.fw.on.do", (press(ON),), held((IP1, IP2)), ready=opened()),
    _shot("adm.set.fw.on.fail", (press(ON),), held((IP1, IP2), unfiltered), ready=opened(),
          title="включить фильтр: служба хоста таблицу не поставила — раздел прежний"),
    _shot("adm.set.fw.add", (press(ALLOW),), ready=opened()),
    _shot("adm.set.fw.add.many", (press(ALLOW),), held(MANY), ready=opened(), title="адрес: приглашение над семью адресами"),
    _shot("adm.set.fw.add.done", (text(IP1),), ready=(*opened(), press(ALLOW))),
    _shot("adm.set.fw.add.bad", (text("мусор"),), ready=(*opened(), press(ALLOW))),
    _shot("adm.snap.fw.add", (text(FIFTEEN),), ready=(*opened(), press(ALLOW)),
          title="15 адресов добавлены — первая страница списка, добавленные подсвечены"),
    _shot("adm.set.fw.del", (press(_del(0, IP1)),), held((IP1, IP2)), ready=opened()),
    _shot("adm.set.fw.del.stale", (press("set:fw:do:del:5"),), held((IP1, IP2)), ready=opened()),
    _shot("adm.set.fw.unknown", (press("set:fw:do:чего-то-нет:"),), ready=opened()),
    _shot("adm.set.fw.port", (press(PORT),), ready=opened()),
    _shot("adm.set.fw.port.range", (text("70000"),), ready=(*opened(), press(PORT))),
    _shot("adm.set.fw.port.same", (text("22"),), held((), busy(0, None)), ready=(*opened(), press(PORT))),
    _shot("adm.set.fw.port.busy", (text("8080"),), held((), busy(8080, "nginx")), ready=(*opened(), press(PORT))),
    _shot("adm.set.fw.port.busy.unknown", (text("8443"),), held((), busy(8443, None)), ready=(*opened(), press(PORT))),
    _shot("adm.set.fw.port.done", (text("2222"),), held((), moving), ready=(*opened(), press(PORT)),
          title="порт SSH: смена принята — в строке порта «меняю»"),
    _shot("adm.set.fw.port.owner", (press(OPEN),), held((), owned("omv")),
          title="SSH-доступ: sshd_config ведёт OMV — порт меняют там"),
    _shot("adm.set.fw.owner", (press(OPEN),), held((), owned("generator", ("/etc/ssh/sshd_config",), "managed by ansible"))),
    _shot("adm.set.fw.drift", (press(OPEN),), held((IP1, IP2), listening(2222), on=True)),
    _shot("adm.set.fw.drift.off", (press(OPEN),), held((), listening(2222))),
    _shot("adm.set.fw.firewalld", (press(OPEN),), held((), rivals(firewalld=True))),
    _shot("adm.set.fw.silent", (press(OPEN),), held((IP1,), silent),
          title="SSH-доступ: служба хоста молчит — порт и список есть, чего не узнать, сказано"),
)


@pytest.mark.parametrize("shot", SHOTS, ids=[s.id for s in SHOTS])
async def test_ssh_access_is_what_the_admin_sees(shot, named_host, tmp_path, monkeypatch, sockdir):  # noqa: F811
    async with stand(tmp_path, monkeypatch, sockdir, zone=shot.zone) as s:
        block = await take(shot, s)
    catalog.check(shot.role, {shot.id: block})
