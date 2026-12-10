"""Сборщик корпуса хранимых образов (tests5/fixtures/stored/v<тег>/).

Запуск руками из корня репозитория — перед тегом выпуска, корпус коммитится вместе с выпуском:

    .venv/bin/python -m tests5.fixtures.stored.build --tag vX.Y.Z

Корпус — то, что код тега оставляет на диске и что код следующих выпусков (и откат между 5.x) обязан прочитать:
образ каждого ресурса службы хоста в форме файла каталога принятых образов (`Desired.put` — `{"gen", "body"}`),
модель интерфейса сервера — файл `<state>/iface/<имя>.json` (`iface.store.Store.save`), запись приёма модели из
файла — `<state>/iface-prev/<имя>.json` (`iface.prev.Prev.keep`), факты такта шлюза и живость
его линка — значения ключей `seen` и `alive` таблицы `st_gw_host` (`Store.seen_put`, `Store.alive_put`). Тела собирают настоящие сборщики кода (`image_of`, `body_of`,
`Image.body()`, `canonical`, `codec.encode`, `store._encode`) из образцовых входов ниже: снимок руками
разошёлся бы с тем, что пишет код. Входы заполняют и необязательные поля — тогда корпус ловит и смену их формы.

Входы постоянные, поэтому сборка воспроизводима: тот же код — те же байты. Каталог тега, который уже есть, сборщик
не переписывает: образы выпущенного тега — факт, а не производное нынешнего кода.
"""
from __future__ import annotations

import argparse
import base64
import json
import re
import sys
from pathlib import Path
from typing import Any, Callable, Final, Sequence

from awgbot.agent.gw.host.model import Link, Plumbing, Uplink
from awgbot.agent.gw.host.store import Alive, Seen
from awgbot.core.desired import Desired
from awgbot.core.dns import records
from awgbot.core.dns.model import SmbService
from awgbot.core.fw import drop
from awgbot.core.fw.host import guard
from awgbot.core.fw.model import HostNote, HostSpec, Quarantine
from awgbot.core.iface import prev, store
from awgbot.core.route import hostenv, lanmap, lists, ops, policy, rules, table
from awgbot.core.route.model import DomainList, HostParams, LanEntry
from awgbot.proto import codec
from awgbot.proto.types import Addr4, Bytes, IfAddr4, IfName, Moment, Net4, Port

HERE: Final = Path(__file__).resolve().parent
SEEN_FILE: Final = "gw_host_seen.json"
ALIVE_FILE: Final = "gw_host_alive.json"
MODEL_FILE: Final = "iface_model.json"                   # модель интерфейса сервера, как её пишет `Store.save`
LEFT_FILE: Final = "iface_left.json"                     # запись приёма модели из файла, как её пишет `Prev.keep`
# хранимый тип кодека → файл корпуса, который его несёт (тест читает файл и ждёт разбора именно этого типа)
STORED: Final[dict[type, str]] = {HostSpec: f"{guard.RESOURCE}.json", Seen: SEEN_FILE, Alive: ALIVE_FILE}
GEN: Final = 1
_TAG: Final = re.compile(r"v[0-9]+(\.[0-9]+){2,3}")


def _host_spec() -> HostSpec:
    return HostSpec(
        ssh_port=Port(2222), ssh_allow4=("198.51.100.0/24",), ssh_open=False,
        ssh_notes=(HostNote(name="office.example.org", nets=("198.51.100.0/24",)),),
        tunnel_nets4=("192.0.2.0/25",), tunnel_admin4=(Addr4("192.0.2.10"),), tunnel_ssh4=("192.0.2.11/32",),
        tunnel_ssh_ports=(Port(2222), Port(22)), tunnel_ifs=(IfName("awg0"),), udp_ports=(Port(51820),),
        open_tcp=(Port(443),), open_udp=(Port(53),), own_forward=True, nat=True, nat_exclude_ifs=(IfName("awglink2"),),
        filter=True, peer_link_ifs=(IfName("awglink1"), IfName("awglink2")), peer_link_block=(),
        link_peers4=(Addr4("203.0.113.2"),), link_ifs=(IfName("awglink1"),), link_channel_port=7443,
        link_channel_extra=(Port(7444),), admin_dns4=Addr4("192.0.2.53"), lan_space4="198.51.100.0/24",
        wan_ifs=(IfName("eth0"),), quarantine_ifs=(IfName("awgq1"),),
        quarantine_pairs=(Quarantine(link=IfName("awgq1"), vps=Addr4("203.0.113.5"), gw=Addr4("203.0.113.6")),))


def _fw_host() -> Any:
    return guard.image_of(_host_spec())[1]


def _fw_drop() -> Any:
    return drop.canonical(["192.0.2.21", "192.0.2.20"])


def _route_policy() -> Any:
    return rules.Image(table=100, mark=0x2, active="awglink1",
                       slots=((1, "awglink1", "203.0.113.2"), (2, "awglink2", None))).body()


def _route_table() -> Any:
    image = (table.Image().with_dst("vpn_u2").with_src("rt_src_u2", ["192.0.2.30", "192.0.2.31"])
             .with_rules([("rt_src_u2", "vpn_u2")], 1).with_hooks(["192.0.2.0/25"]).with_clamp("awglink1"))
    return image.body()


def _route_lanmap() -> Any:
    image = lanmap.Image(entries=(LanEntry(1, IfName("awglink1"), Net4("192.0.2.0/26"), Net4("198.51.100.0/26")),),
                         space="198.51.100.0/24", prefixes=((1, "198.51.100.0/26"),))
    lanmap.problem(image.entries, image.space, image.prefixes)
    return image.body()


def _route_domains() -> Any:
    return lists.body_of((DomainList(name="vpn_u2", domains=("example.org", "example.net")),
                          DomainList(name="vpn_all", domains=("example.com",))))


def _route_host() -> Any:
    return hostenv.body_of(HostParams(subnet=Net4("192.0.2.0/25"), dns1="192.0.2.1", dns2="198.51.100.53",
                                      admin_dns=Addr4("192.0.2.53"), iface=IfName("awg0")))


def _dns_records() -> Any:
    service = SmbService(name="NAS", host="nas", addr=Addr4("192.0.2.40"), port=Port(445))
    return records.body_of((service,), (Net4("192.0.2.0/24"),), "0123abcd")


# ресурс службы хоста → тело его образа; тест сверяет ключи с `RESOURCE` модулей `awgbot/core`
IMAGES: Final[dict[str, Callable[[], Any]]] = {
    guard.RESOURCE: _fw_host,
    drop.RESOURCE: _fw_drop,
    policy.RESOURCE: _route_policy,
    ops.RESOURCE: _route_table,
    lanmap.RESOURCE: _route_lanmap,
    lists.RESOURCE: _route_domains,
    hostenv.RESOURCE: _route_host,
    records.RESOURCE: _dns_records,
}


def _key(fill: int) -> str:
    return base64.b64encode(bytes([fill]) * 32).decode("ascii")


def iface_model() -> store.Model:
    return store.Model(
        priv=_key(0xAB), addrs=("192.0.2.1/24", "198.51.100.1/24"), port=40000, mtu=1420,
        opts=(store.Opt("Jc", "4"), store.Opt("H1", "1234567"), store.Opt("I1", "<b 0x0102>", commented=True)),
        peers=(store.ModelPeer(_key(0x11), _key(0x22), "192.0.2.2"), store.ModelPeer(_key(0x12), None, "192.0.2.3")))


def model_text() -> str:
    """Файл модели интерфейса так, как его пишет `Store.save`."""
    return json.dumps(store._encode(iface_model()), separators=(",", ":"))


def left_text() -> str:
    """Запись приёма модели интерфейса из файла так, как её пишет `Prev.keep`."""
    lost = prev.Lost(keys=("PostUp", "Table", "DNS"), comments=2, peer_keys=("Endpoint",), peers=1)
    return json.dumps(prev._encode("0123456789abcdef", lost), separators=(",", ":"))


def seen() -> Seen:
    at = Moment("2026-11-05T14:05:00+03:00")
    return Seen(
        link=Link(up=True, alive=True, handshake="fresh", rx=Bytes(1000), tx=Bytes(2000),
                  addr=IfAddr4("203.0.113.9/30"), peer=Addr4("203.0.113.10"), month="2026-11",
                  month_rx=Bytes(10), month_tx=Bytes(20), at=at, handshake_at=Moment("2026-11-05T14:04:30+03:00")),
        uplink=Uplink(iface=IfName("awgup"), handshake="fresh", endpoint="vpn.example.org",
                      endpoint_is_ip=False, device="ab12cd34", rule=True, route=True),
        plumbing=Plumbing(unit="active", enabled=True, mark="confirmed", lan_addr=Addr4("192.0.2.2"),
                          router=Addr4("192.0.2.1"), installed=True, lan_if=IfName("end0"), lan_fail="",
                          lan_nets=(Net4("192.0.2.0/24"),), lan_nets6=("2001:db8:50::/64",), contract="1",
                          link_print="0123456789abcdef", link_host="vpn.example.org"))


def seen_text() -> str:
    """Значение ключа `seen` так, как его пишет `Store.seen_put`."""
    return json.dumps(codec.encode(Seen, seen()), ensure_ascii=False, sort_keys=True)


def alive() -> Alive:
    # линк лежит: так заполнены все поля записи, и корпус ловит смену формы каждого
    return Alive(ok=False, at=Moment("2026-11-05T14:05:00+03:00"), down_since=Moment("2026-11-05T13:50:00+03:00"))


def alive_text() -> str:
    """Значение ключа `alive` так, как его пишет `Store.alive_put`."""
    return json.dumps(codec.encode(Alive, alive()), ensure_ascii=False, sort_keys=True)


def names() -> tuple[str, ...]:
    """Файлы корпуса одного тега."""
    return tuple(sorted([*(f"{r}.json" for r in IMAGES), SEEN_FILE, ALIVE_FILE, MODEL_FILE, LEFT_FILE]))


def write(dest: Path) -> tuple[Path, ...]:
    """Снять корпус нынешнего кода в `dest` (каталога ещё нет или он пуст)."""
    desired = Desired(dest)
    desired.open()
    for resource, body_of in IMAGES.items():
        desired.put(resource, body_of(), GEN, lambda _held: None)
    (dest / SEEN_FILE).write_text(seen_text(), encoding="utf-8")
    (dest / ALIVE_FILE).write_text(alive_text(), encoding="utf-8")
    (dest / MODEL_FILE).write_text(model_text(), encoding="utf-8")
    (dest / LEFT_FILE).write_text(left_text(), encoding="utf-8")
    return tuple(dest / name for name in names())


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="корпус хранимых образов тега")
    parser.add_argument("--tag", required=True, help="тег выпуска, vX.Y.Z или vX.Y.Z.P")
    args = parser.parse_args(argv)
    if _TAG.fullmatch(args.tag) is None:
        print(f"тег {args.tag!r} не по форме vX.Y.Z", file=sys.stderr)
        return 2
    dest = HERE / args.tag
    if dest.exists() and any(dest.iterdir()):
        print(f"корпус {args.tag} уже снят: {dest} — образы выпущенного тега не переписываются", file=sys.stderr)
        return 1
    for path in write(dest):
        print(path.relative_to(HERE))
    return 0


if __name__ == "__main__":
    sys.exit(main())
