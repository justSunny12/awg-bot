"""Помощники тестов порции «линк слота» (`agent/slots/link/**`, сторона хоста линка) поверх общего стенда
(`tests5/slots/_make.py`, его не правим).

Что из договора:
- живое линка — со слов `peers` (`slots.md` II.5.1): `peers.show(iface) -> list[Live]` (рукопожатие, адрес
  второй стороны, счётчики; отказ — «не узнать», не «пиров нет»), `peers.heads() -> list[Head]` (порт живого
  конфига; отказ — «не узнать»), `peers.live_addrs(iface)` (адреса интерфейса в ядре; пусто — интерфейса нет);
- шаги линка — `core/link`: `slot_put(link, step)` с `SlotLink{iface, port, net, endpoint_host, keepalive,
  peer_lan_nets}`, `slot_rollback(link)`, `slot_reset(link)`, `slot_ping(iface, count)`;
- `Endpoint` шлюзовой стороны — собственный адрес сервера (`configs.own_host()`), живое значение на момент вызова;
  `PersistentKeepalive` — `configs.keepalive()` (II.5.1, II.11 п. 3).

Сверено со сборкой (было догадками):
- «интерфейс линка не поднят» такт `slots.links` узнаёт по `peers.live_addrs(iface)` — пусто (II.5.1 называет это
  чтение «принятием линков на старте»); `down(w, …)` подменяет его ответ;
- номер слота хвоста выводится из имени конфига линка (`awglink`, `awglinkN`); конфиг без строки `Address` или с
  битой — тот же хвост; конфиг линка обвязки без строки первого слота хвостом не бывает (шапка `slots/api.py`);
- ссылка на слот в полях события — запись `{"id", "name"}` (`proto/events_types.py`, образец `slot`); тест берёт
  только номер.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable

from awgbot.agent.peers.model import Live
from awgbot.proto.types import Bytes, Moment, Net4, WgKey

from .._make import key, link_name, link_of, moment

LINK_STEPS = ("link.slot_put", "link.slot_join", "link.slot_rekey", "link.slot_reset", "link.slot_rollback")


def live(w: Any, n: int, *, handshake: datetime | None = None, endpoint: str | None = "198.51.100.7:51820",
         rx: int = 0, tx: int = 0) -> Live:
    """Пир линка слота `n` со слов ядра (так его отдаёт `peers.show`)."""
    peer = Live(pub=WgKey(key(0x60 + n)), endpoint=endpoint, allowed=(Net4("0.0.0.0/0"),),
                handshake=Moment(moment(handshake)) if handshake is not None else None, rx=Bytes(rx), tx=Bytes(tx))
    w.low.live[link_name(n)] = [peer]
    return peer


def down(w: Any, *links: str) -> None:
    """Интерфейсы `links` в ядре не подняты: `peers.live_addrs` отвечает пусто (конфиги на месте)."""
    gone = set(links)
    w.low.peers.reset("live_addrs").answer_with(
        "live_addrs", lambda iface: [] if iface in gone else
        [a for h in w.low.heads if h.name == iface for a in h.addrs])


def peers_fail(w: Any, op: str) -> None:
    """`peers.<op>` дальше отказывает так, как отказывает чтение при отказе службы хоста («не узнать»)."""
    w.low.peers.reset(op).refuse(op, "unavailable", {"via": "core", "op": f"iface.{op}", "code": "failed",
                                                     "why": "exit", "detail": "DUMMY"})


def peers_heal(w: Any, op: str) -> None:
    """Вернуть `peers.<op>` к ответам стенда."""
    answers = {"heads": lambda: list(w.low.heads),
               "show": lambda iface: list(w.low.live.get(iface, [])),
               "live_addrs": lambda iface: [a for h in w.low.heads if h.name == iface for a in h.addrs]}
    w.low.peers.reset(op).answer_with(op, answers[op])


def hand_port(w: Any, n: int, port: int | None) -> None:
    """Порт живого конфига линка слота `n` сменили руками (так его видит `peers.heads`)."""
    link, _, cidr = link_of(n)
    w.low.head(link, port, cidr)          # type: ignore[arg-type]


def orphan_head(w: Any, n: int) -> None:
    """Конфиг линка номера `n` на хосте без строки слота и без заявки (хвост: копия восстановлена, строка ушла)."""
    link, port, cidr = link_of(n)
    w.low.head(link, port, cidr)


def orphan_head_bare(w: Any, n: int, addrs: tuple[str, ...] = ()) -> None:
    """Конфиг линка номера `n` без строки слота, у которого строки `Address` нет (`addrs=()`) или она не по форме."""
    from awgbot.agent.peers.model import Head
    from awgbot.proto.types import IfAddr4, IfName, Port
    link, port, _ = link_of(n)
    w.low.drop_head(link)
    w.low.heads.append(Head(name=IfName(link), port=Port(port), table_off=True, joining=False,
                            addrs=tuple(IfAddr4(a) for a in addrs)))


def link_steps(w: Any) -> list[tuple[str, str]]:
    """Шаги линка из журнала службы хоста: (операция, имя интерфейса)."""
    return [(n, str(a["link"].iface)) for who, n, a in w.trail.calls if who == "core" and n in LINK_STEPS]


def ref_id(value: Any) -> Any:
    """Номер из ссылки на слот в полях события."""
    if isinstance(value, dict):
        return value.get("id")
    return getattr(value, "id", value)


def port_events(w: Any) -> list[tuple[Any, Any, Any, Any]]:
    """События «порт линка сменён руками»: (слот, порт живого конфига, согласованный, интерфейс)."""
    return [(ref_id(e.fields["slot"]), e.fields["port"], e.fields["agreed"], e.fields["iface"])
            for e in w.events("slots").of("evt_gateway_link_port_changed_outside")]


def ifaces(calls: Iterable[dict[str, Any]]) -> list[str]:
    return [str(a["link"].iface) for a in calls]


__all__ = ["LINK_STEPS", "down", "hand_port", "ifaces", "link_steps", "live", "orphan_head", "orphan_head_bare",
           "peers_fail",
           "peers_heal", "port_events", "ref_id"]
