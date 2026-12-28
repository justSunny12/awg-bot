"""Как тесты поднимают модуль `gw.host`: сборка над подставным шлюзом (`_scene.Scene`), значения такта, второй вызов
посреди первого.

Что взято из договора (`gw/host/api.py`, `gw/host/model.py`, порты стороны хоста `gw/host/_host/__init__.py`) и из
докстроки `gw/host/build.py`: 24 операции `Api` и исполнение `peers.api.Service` (`alive`,
`alive_refresh`, `restart`); сборка отдаёт кортеж собранных — `gw.host` и `peers`; такт `gw.host.follow` (раз в
минуту, сдвиг 24 с, ходит в DNS, первый — через период со сдвигом); событий и шагов старта нет; ключ состояния
`st_gw_host`; юнит обвязки — `awg-link-gw.service`.

Сборка — по докстроке `build.py`:
- `build(base, *, host, net, monotonic, sleep) -> (Built[Api], Built[peers.Service])`; `host` — сторона
  хоста `gw.host._host.core.Core(клиент службы хоста, monotonic=…)` (монотонные часы `Core` — срок ожидания задания
  полной обвязки);
- `net` — сеть имён по протоколу `follow.Names` (в роли — `common.dnsauth.Names()`): `resolve4(host, timeout) -> str`
  (первый IPv4 системным резолвером, пусто — не разрешилось) и `authoritative(name) -> (адреса, ttl) | None`;
  своего сокета у резолва нет; стенд — `FakeDns` с кэшем резолвера и записями у авторитетного сервера;
- `monotonic` — монотонные часы (отметка перевыставления, сроки проб) — `FakeClock.monotonic`; `sleep(seconds)` —
  пауза между опросами: подставная двигает подставные часы, настоящего ожидания нет.

Догадки стенда о стороне хоста (правятся здесь и в `_scene.py`): рукопожатия модуль читает `iface.show` или
`iface.handshake` — подставной хост отвечает обоим из одного состояния; подсети интерфейса маршрута по умолчанию — `route.link_routes` и `route.link_routes6`, штамп
договора линка — шапка конфига `link.gw_link_get("link")` (оба — в `Plumbing` обхода); таблица «всё стоит» несёт
диапазоны Telegram и GitHub из скрипта обвязки; «перезапуск агента» — новая сборка над той же базой, часами и
подставным хостом (`restart`); прерывание посреди транзакции — исключение `Killed` (не `Exception`) из ответа
службы хоста.
"""
from __future__ import annotations

import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from awgbot.agent.gw.host.model import Link, Plumbing, Probe, Stale, Uplink
from awgbot.agent.kernel.host import HostRefused
from tests5.kit import FakeClock, Stand, stand

from ._scene import (ADMIN, CHANNEL_PORT, CLIENT, ENV, FakeDns, GH_NETS, GW_PUB, JOB, Killed, LAN, LAN6, LAN_ADDR,
                     LAN_IF, LINK_ADDR, LINK_IF, LINK_KA, LINK_MOVED, LINK_NET, LINK_PRIV, LINK_PSK,
                     LINK_TEXT, MOVED_IP, NAME, NEW_PUB, PEER_LAN, ROUTER, SECRETS, SRV_IP, SRV_PUB, Scene,
                     TG_NETS, UNIT, UPLINK_IF, UPLINK_NEW, UPLINK_NEW_PRIV, UPLINK_PREV, UPLINK_PRIV,
                     UPLINK_PUB, UPLINK_SRV, UPLINK_TEXT, env_put, key, link_conf, ran, refusal,
                     uplink_conf, uplink_text)


# ── значения для операций такта ──────────────────────────────────────────────
def make_link(clock: FakeClock, *, up: bool = True, alive: bool = True, rx: int = 0, tx: int = 0) -> Link:
    return Link(up=up, alive=alive, handshake="fresh" if alive else "stale",  # type: ignore[arg-type]
                rx=rx, tx=tx, addr=LINK_ADDR, peer=SRV_IP if alive else None, month=clock.now().strftime("%Y-%m"),  # type: ignore[arg-type]
                month_rx=0, month_tx=0, at=clock.moment(), handshake_at=clock.moment() if up else None)  # type: ignore[arg-type]


def make_probe(clock: FakeClock, *, up: bool = True, alive: bool = True, rx: int = 0, tx: int = 0,
               rule: bool | None = True, route: bool | None = True, unit: str = "active",
               stale: Stale | None = None) -> Probe:
    """Обход такта, собранный тестом (для `observed` и чтений последнего такта)."""
    return Probe(
        link=make_link(clock, up=up, alive=alive, rx=rx, tx=tx),
        uplink=Uplink(iface=UPLINK_IF, handshake="fresh", endpoint=NAME, endpoint_is_ip=False,  # type: ignore[arg-type]
                      device="ab12cd34", rule=rule, route=route),
        table=None,
        plumbing=Plumbing(unit=unit, enabled=True, mark="confirmed", lan_addr=LAN_ADDR, router=ROUTER,  # type: ignore[arg-type]
                          installed=True, lan_if=LAN_IF, lan_fail="", lan_nets=(LAN,),  # type: ignore[arg-type]
                          lan_nets6=(LAN6,), contract="1"),
        checks=(), stale=stale or Stale(), env=None, peer=None)


def moment_epoch(moment: str) -> int:
    return int(datetime.fromisoformat(moment).timestamp())


def during(scene: Scene, op: str, fn: Callable[[], Any]) -> dict[str, Any]:
    """Пока модуль внутри вызова службы хоста `op`, позвать `fn` из другого потока (второй вызов агента) и дождаться
    его конца. В ответе: `out` — значение, `error` — отказ так, как его получит клиент; `done` — второй вызов кончился,
    не дожидаясь первого (срок `join` — только предел провала, а не ожидание успеха)."""
    from awgbot.agent.kernel.host import api_error
    from awgbot.proto.errors import ApiError
    box: dict[str, Any] = {}

    def second() -> None:
        try:
            box["out"] = fn()
        except ApiError as e:
            box["error"] = e
        except HostRefused as e:
            box["error"] = api_error(e.refusal)

    def hook(**_: Any) -> None:
        t = threading.Thread(target=second)
        t.start()
        t.join(10)
        box["done"] = not t.is_alive()

    scene.on(op, hook)
    return box


def behind(scene: Scene, op: str, fn: Callable[[], Any]) -> dict[str, Any]:
    """Пока модуль внутри вызова службы хоста `op`, начать `fn` в другом потоке и НЕ ждать его: второй вызов обязан
    встать за первым. В ответе: `thread` — его поток (дождаться после первого вызова), `early` — вызовы службы хоста,
    которые второй успел сделать за фору (должно быть пусто), `out` / `error` — исход. Фора считается с момента,
    когда второй поток уже вошёл в вызов модуля (событие), а не с запуска потока; сверх форы — `overtaken(box)`:
    вызовы второго потока раньше последнего вызова первого (должно быть пусто, сколько бы второй ни запаздывал)."""
    from awgbot.agent.kernel.host import api_error
    from awgbot.proto.errors import ApiError
    box: dict[str, Any] = {"scene": scene}
    go = threading.Event()

    def second() -> None:
        go.set()
        try:
            box["out"] = fn()
        except ApiError as e:
            box["error"] = e
        except HostRefused as e:
            box["error"] = api_error(e.refusal)

    def hook(**_: Any) -> None:
        before = len(scene.ops())
        box["first"] = threading.get_ident()
        box["mark"] = len(scene.trail)
        box["thread"] = threading.Thread(target=second)
        box["thread"].start()
        assert go.wait(10), "второй поток не начался"         # предел провала, а не ожидание успеха
        box["thread"].join(0.2)                          # фора: вставший за замком поток за это время не кончит
        box["alive"] = box["thread"].is_alive()
        box["early"] = scene.ops()[before:]

    scene.on(op, hook)
    return box


def overtaken(box: dict[str, Any]) -> list[str]:
    """Вызовы службы хоста второго потока `behind`, сделанные раньше последнего вызова первого (после крючка): поток,
    вставший за замком, входит в службу хоста только после всех вызовов первого — даже если опоздал к форе."""
    scene: Scene = box["scene"]
    second = box["thread"].ident
    trail = scene.trail[box["mark"]:]
    firsts = [i for i, (who, _) in enumerate(trail) if who == box["first"]]
    if not firsts:
        return []
    return [op for who, op in trail[:firsts[-1]] if who == second]


# ── стенд ────────────────────────────────────────────────────────────────────
def _deps(scene: Scene) -> dict[str, Any]:
    from awgbot.agent.gw.host._host import core as host_core
    from awgbot.agent.identity import api as identity_api
    from tests5.kit import fake
    identity = fake(identity_api.Api).answer_with("admin", lambda: object() if scene.connected else None)
    return {"host": host_core.Core(scene.host, monotonic=scene.clock.monotonic), "net": scene.dns, "identity": identity,
            "monotonic": scene.clock.monotonic, "sleep": scene.sleep}


def host_stand(tmp_path: str | Path, scene: Scene | None = None, *,
               settings: dict[str, object] | None = None) -> tuple[Stand, Scene]:
    """Модуль `gw.host` своей сборкой над `Scene` (по умолчанию: всё стоит и живо)."""
    from awgbot.agent.gw.host import build as host_build
    scene = scene or Scene()
    Path(tmp_path).mkdir(parents=True, exist_ok=True)
    st = stand(host_build.build, "gw.host", tmp_path, role="gateway", clock=scene.clock, settings=settings,
               **_deps(scene))
    return st, scene


def restart(st: Stand, scene: Scene) -> Stand:
    """Перезапуск агента: новая сборка над той же базой, часами и хостом; такты — заново."""
    from awgbot.agent.gw.host import build as host_build
    made = host_build.build(st.base, **_deps(scene))
    own, extra = (made[0], tuple(made[1:])) if isinstance(made, tuple) else (made, ())
    st.sched.jobs.clear()
    st.sched.add_all(own.jobs)
    return Stand(own, extra, st.base, st.kernel, st.clock, st.events, st.conf, st.sched, st.definition, st._actor)


def peers_of(st: Stand) -> Any:
    """Исполнитель `peers.api.Service` из той же сборки."""
    found = [b for b in st.extra if b.name == "peers"]
    assert len(found) == 1, f"сборка gw.host отдала {[b.name for b in st.extra]}, а не одно «peers»"
    return found[0].api


__all__ = ["ADMIN", "CHANNEL_PORT", "CLIENT", "ENV", "FakeDns", "GH_NETS", "GW_PUB", "JOB", "Killed", "LAN", "LAN6",
           "LAN_ADDR", "LAN_IF", "LINK_ADDR", "LINK_IF", "LINK_KA", "LINK_MOVED", "LINK_NET", "LINK_PRIV",
           "LINK_PSK", "LINK_TEXT", "MOVED_IP", "NAME", "NEW_PUB", "PEER_LAN", "ROUTER", "SECRETS", "SRV_IP",
           "SRV_PUB", "Scene", "TG_NETS", "UNIT", "UPLINK_IF", "UPLINK_NEW", "UPLINK_NEW_PRIV",
           "UPLINK_PREV", "UPLINK_PRIV", "UPLINK_PUB", "UPLINK_SRV", "UPLINK_TEXT", "behind", "during",
           "env_put", "host_stand", "key", "link_conf", "make_link", "make_probe", "moment_epoch", "overtaken",
           "peers_of", "ran", "refusal", "restart", "uplink_conf", "uplink_text"]
