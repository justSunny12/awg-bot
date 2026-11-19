"""conf.py — конфиги сопряжения: линк на ключах токена и окружение полной обвязки из конфига линка.

Линк по токену — шлюзовая сторона на ключах токена: Jc…H4 из токена, без PSK и без I1 (их ставит смена ключей после
кода); `AllowedIPs` — только /30 линка (канал до сервера), Endpoint — сервер.

Окружение полной обвязки после сопряжения: юнита ещё нет, и подсеть пользователей и подсети соседей скрипт взял бы
по умолчанию. Значения — из `AllowedIPs` конфига линка, который поставила смена ключей после кода (его собрал сервер:
подсеть пользователей первой, /30 линка, префиксы соседей); резолвера в `AllowedIPs` нет — его довезёт документ.
"""
from __future__ import annotations

import base64
import ipaddress

from awgbot.agent.wire import token as tw
from awgbot.agent.wire.gwchan.doc import LINK_CONTRACT, EnvKey, EnvPut
from awgbot.agent.wire.gwchan.jointoken import JoinToken, cidr
from awgbot.agent.wire.gwchan.wgconf import Parsed, WgConfError, norm, parse, render, split_list
from awgbot.agent.wire.keys import pubkey_of

KEEPALIVE = "25"
OBF_KEYS = ("Jc", "Jmin", "Jmax", "S1", "S2", "S3", "S4", "H1", "H2", "H3", "H4")


def b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


def token_link(tok: JoinToken) -> str:
    """Текст конфига линка на ключах токена (см. шапку)."""
    obf = tw.obfuscation(tok.obf)
    conf = Parsed(stamp=LINK_CONTRACT)
    conf.sections.append(("Interface", [("Address", f"{tok.gw_addr}/30"), ("PrivateKey", b64(tok.gw_priv)),
                                        *[(k, obf[k]) for k in OBF_KEYS]]))
    conf.sections.append(("Peer", [("PublicKey", b64(tok.vps_pub)), ("Endpoint", f"{tok.host}:{tok.link_port}"),
                                   ("AllowedIPs", cidr(tok)), ("PersistentKeepalive", KEEPALIVE)]))
    return render(conf, "link", stamp=LINK_CONTRACT)


def token_pub(tok: JoinToken) -> str:
    """Открытый ключ шлюзовой стороны токена: линк ушёл с ключей токена, когда открытый ключ живого конфига другой."""
    return pubkey_of(b64(tok.gw_priv))


def live_pub(conf_text: str) -> str:
    """Открытый ключ шлюзовой стороны конфига линка; не разобрать — пусто."""
    try:
        return pubkey_of(parse(conf_text).get("Interface", "PrivateKey"))
    except (WgConfError, ValueError):
        return ""


def install_env(conf_text: str) -> EnvPut:
    """Окружение полной обвязки из конфига линка (см. шапку); не разобрать или в нём только /30 — пусто."""
    try:
        conf = parse(conf_text)
        link = ipaddress.ip_interface(norm(conf.get("Interface", "Address"))).network
    except (WgConfError, ValueError):
        return {}
    others: list[str] = []
    for entry in split_list(conf.get("Peer", "AllowedIPs")):
        try:
            net = ipaddress.ip_network(entry, strict=False)
        except ValueError:
            continue
        if net != link and net.version == 4:
            others.append(str(net))
    if not others:
        return {}
    out: dict[EnvKey, str] = {"CLIENT_SUBNET": others[0]}
    if others[1:]:
        out["PEER_LAN_NETS"] = " ".join(others[1:])
    return out


__all__ = ["install_env", "live_pub", "token_link", "token_pub"]
