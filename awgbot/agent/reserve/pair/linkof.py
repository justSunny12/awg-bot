"""linkof.py — описание линка пары (интерфейс, подсеть, свой порт, номер приглашения) по строке пары и по приглашению,
адрес второй стороны из записи ядра «хост:порт». Чистые функции: ими пользуются и переходы автомата (описание линка
едет в самом действии снятия и в данных строки — снимать линк приходится, когда ни строки пары, ни приглашения уже
нет, в том числе после перезапуска), и исполнение шагов над живым линком."""
from __future__ import annotations

import ipaddress
from typing import Final

from awgbot.agent.reserve.pair.store.model import Invitation, Peer
from awgbot.agent.wire.pair import invite as awgp
from awgbot.agent.wire.pair.words import pair_hosts
from awgbot.core.link.model import PairLink
from awgbot.proto.types import Addr4, IfName, Net4, Port

LINK_IF: Final = IfName("awgpair")       # интерфейс линка пары (и приглашения)


def net30(addr: str) -> Net4:
    """/30 линка по адресу принявшего в нём (приглашение несёт только его)."""
    return Net4(str(ipaddress.ip_network(f"{addr}/30", strict=False)))


def invite_net(token: str) -> tuple[Net4, Addr4, Port]:
    """Из строки приглашения пригласившего: подсеть линка, его адрес в ней, порт его линка."""
    tok = awgp.decode(token)
    cidr = net30(tok.peer_addr)
    return cidr, Addr4(pair_hosts(cidr)[1]), Port(int(tok.pair_port))


def peer_link(peer: Peer) -> PairLink:
    """Линк пары по строке пары."""
    return PairLink(iface=peer.link, net=peer.cidr, port=peer.pair_port)


def invite_link(inv: Invitation, port: Port) -> PairLink | None:
    """Линк приглашения у пригласившего (номер приглашения — в штамп конфига): подсеть — из его строки приглашения.
    У принявшего запись приглашения подсети не хранит — описание линка несёт тело подключения (`Joined.link`). Не
    вывести — `None`: чужую подсеть вместо своей не называем."""
    if inv.role != "inviter":
        return None
    try:
        net = invite_net(inv.token)[0]
    except (awgp.InviteError, ValueError):
        return None
    return PairLink(iface=LINK_IF, net=net, port=port, pair_id=inv.id)


def endpoint_host(endpoint: str) -> str:
    """Адрес из записи ядра «хост:порт» — без порта (у IPv6 — без скобок); не по форме — пусто."""
    host, sep, _port = str(endpoint).rpartition(":")
    return host.strip("[]") if sep else ""


__all__ = ["LINK_IF", "endpoint_host", "invite_link", "invite_net", "net30", "peer_link"]
