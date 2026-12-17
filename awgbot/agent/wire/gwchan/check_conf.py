"""check_conf.py — проверка формы конфигов в документе: линк, аплинк, смена ключей линка, документ целиком.

Белый список ключей по видам конфига — у службы хоста (`core.link.model.conf_check`), его зовут и здесь, чтобы
отказ был до отправки. Правило «какими должны быть `AllowedIPs`» сторона передаёт аргументом (`AllowedCheck`):
сервер собирает желаемое (`slots/cfg`), шлюз проверяет принятое (`gw/cfg`).
"""
from __future__ import annotations

import dataclasses
import ipaddress
import re

from typing import Callable, Final, Mapping, Sequence, cast

from awgbot.agent.wire.gwchan.check import (HOST_RE, CfgRefused, check_admin, check_bot, check_env, check_mail,
                                            check_server, check_watch, norm, port)
from awgbot.agent.wire.gwchan.doc import Doc, EnvPut, LinkConf, MailNone, UplinkConf
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.gwchan.reasons import CfgWhy
from awgbot.agent.wire.gwchan.wgconf import Parsed, WgConfError, is_pubkey, parse, render, set_value, split_list, to_lines
from awgbot.agent.wire.keys import pubkey_of

from awgbot.core.link.model import ConfKind, conf_check

# правило AllowedIPs стороны: записи [Peer] → код отказа (`link_allowed_ips`) или None
AllowedCheck = Callable[[Sequence[str]], CfgWhy | None]


def check_link(conf: LinkConf, env: EnvPut, *, link_cidr: str, address: str = "",
               fixed: Mapping[str, str] | None = None, allowed: AllowedCheck | None = None) -> Parsed:
    """Конфиг линка: белый список вида `link`, ровно один `[Peer]`, только штамп в комментариях, `Address` —
    тот же адрес в той же /30 (`address` — стоящий; пусто — при сопряжении), ключи, PSK и обфускация — те же,
    что стоят (`fixed`; меняются только сменой ключей), `Endpoint` — допустимый хост, keepalive — число или
    диапазон, `AllowedIPs` — правилом стороны. Коды отказа: адрес не разобрался — `link_address`; не адрес хоста
    в `link_cidr` — `link_not_in_cidr`; не тот, что стоит, — `link_address_changed`; ключи — `link_keys_fixed`."""
    parsed = _conf("link", conf.conf, "link")
    if parsed.comments:
        raise CfgRefused("link", "conf_keys")                # в конфиге линка из канала допустим только штамп
    addr = parsed.get("Interface", "Address")
    try:
        iface = ipaddress.IPv4Interface(addr)
    except ValueError:
        raise CfgRefused("link", "link_address") from None
    want = _net4(link_cidr)
    if want is None or iface.network != want or iface.ip in (want.network_address, want.broadcast_address):
        raise CfgRefused("link", "link_not_in_cidr", {"value": addr[:64], "net": link_cidr[:64]})
    if address and str(iface) != _iface_str(address):
        raise CfgRefused("link", "link_address_changed")
    if fixed is not None:
        for section, key in _FIXED:
            # в обе стороны: ключа, которого нет в стоящем конфиге, документ добавить не вправе
            if norm(parsed.get(section, key)) != norm(fixed.get(key, "")):
                raise CfgRefused("link", "link_keys_fixed", {"key": key})
    endpoint = parsed.get("Peer", "Endpoint")
    host, _, port_text = endpoint.rpartition(":")
    if not endpoint or not host or HOST_RE.fullmatch(host.strip("[]")) is None:
        raise CfgRefused("link", "link_endpoint")
    try:
        port(port_text, "link", "Endpoint")
    except CfgRefused:
        raise CfgRefused("link", "link_endpoint") from None
    ka = norm(parsed.get("Peer", "PersistentKeepalive"))
    if ka and re.fullmatch(r"[0-9]{1,5}(-[0-9]{1,5})?", ka) is None:
        raise CfgRefused("link", "link_keepalive")
    entries = split_list(parsed.get("Peer", "AllowedIPs"))
    if allowed is not None:
        why = allowed(entries)
        if why is not None:
            raise CfgRefused("link", why)
    set_value(parsed, "Peer", "AllowedIPs", ", ".join(entries))   # на диск — в нормализованном виде
    return parsed


def check_uplink(up: UplinkConf) -> Parsed:
    """Конфиг аплинка: белый список вида `uplink`, `Table = off`, ключи признания — base64 от 32 байт, и `pubkey`
    — открытый ключ закрытого ключа этого конфига (обвязка признаёт аплинк по ключу: конфиг другого устройства
    шлюзом не станет)."""
    parsed = _conf("uplink", up.conf, "uplink")
    if norm(parsed.get("Interface", "Table")) != "off":           # ровно как сверяет скрипт обвязки
        raise CfgRefused("uplink", "uplink_conf", {"key": "Table"})
    if not is_pubkey(up.pubkey):
        raise CfgRefused("uplink", "uplink_key", {"key": "pubkey"})
    if _pub(parsed.get("Interface", "PrivateKey")) != up.pubkey:
        # конфиг другого устройства шлюзом не станет: обвязка признаёт аплинк по ключу
        raise CfgRefused("uplink", "uplink_key", {"key": "PrivateKey"})
    if up.prev_pubkey and not is_pubkey(up.prev_pubkey):
        raise CfgRefused("uplink", "uplink_key", {"key": "prev_pubkey"})
    return parsed


def check_link_rekey(conf_text: str, standing_text: str) -> Parsed:
    """Конфиг линка при смене ключей: белый список, только штамп, `Address` тот же, что стоит; свой закрытый ключ
    разбирается (открытый выводится из него — `wire.keys.pubkey_of`), ключ сервера — base64 от 32 байт; оба —
    другие, чем в стоящем (тот же ключ — менять нечего). Новый открытый ключ сервера сверить не с чем: его
    подтверждает только поднявшийся на новых ключах линк."""
    parsed = _conf("link", conf_text, "link", code="rekey_conf")
    if parsed.comments:
        raise CfgRefused("link", "rekey_conf", {"key": "comment"})
    try:
        standing = parse(standing_text)
    except WgConfError:
        raise CfgRefused("link", "rekey_conf", {"key": "standing"}) from None
    if norm(parsed.get("Interface", "Address")) != norm(standing.get("Interface", "Address")):
        raise CfgRefused("link", "rekey_conf", {"key": "Address"})
    if not _pub(parsed.get("Interface", "PrivateKey")) or not is_pubkey(parsed.get("Peer", "PublicKey")):
        raise CfgRefused("link", "rekey_conf", {"key": "keys"})
    # Endpoint, AllowedIPs и keepalive не сверяются: при переключении шлюз берёт их из стоящего конфига — документ
    # мог сменить их, пока шлюз был не на связи, и это не повод отказывать в ключах
    for section, key in (("Interface", "PrivateKey"), ("Peer", "PublicKey")):
        if norm(parsed.get(section, key)) == norm(standing.get(section, key)):
            raise CfgRefused("link", "rekey_conf", {"key": key})
    return parsed


def check_doc(doc: Doc, *, link_cidr: str, address: str = "", fixed: Mapping[str, str] | None = None,
              allowed: AllowedCheck | None = None) -> Doc:
    """Документ целиком до первого действия: раздел `env` обязателен, прочие — какие приехали; не прошёл один —
    `check.CfgRefused` (на шлюзе ничего не тронуто). Ответ — документ с проверенными значениями."""
    if doc.env is None:
        raise CfgRefused("env", "missing_key", {"key": "env"})
    env = check_env({str(k): v for k, v in doc.env.items()})
    return Doc(
        gen=doc.gen, hash=doc.hash, env=env,
        link=None if doc.link is None else _link_checked(check_link(doc.link, env, link_cidr=link_cidr,
                                                                    address=address, fixed=fixed, allowed=allowed)),
        server=None if doc.server is None else check_server({"name": doc.server.name}),
        mail=None if doc.mail is None else check_mail({"none": True} if isinstance(doc.mail, MailNone)
                                                      else dataclasses.asdict(doc.mail)),
        watch=None if doc.watch is None else check_watch(dict(doc.watch)),
        admin=None if doc.admin is None else check_admin(cast(Json, list(doc.admin))),
        bot=None if doc.bot is None else check_bot({"p": doc.bot.p, "token": doc.bot.token}),
        uplink=None if doc.uplink is None else _uplink_checked(doc.uplink))


def _link_checked(parsed: Parsed) -> LinkConf:
    return LinkConf(conf=render(parsed, "link", parsed.stamp))


def _uplink_checked(up: UplinkConf) -> UplinkConf:
    check_uplink(up)
    return up


def _conf(section: str, text: str, kind: ConfKind, code: CfgWhy = "conf_parse") -> Parsed:
    """Текст конфига — разобранный; белый список вида — договором службы хоста (`conf_check`): отказ до отправки."""
    try:
        parsed = parse(text)
        lines = to_lines(text, kind)
    except WgConfError as e:
        raise CfgRefused(section, code, {"why": e.why}) from None
    try:
        conf_check(lines)
    except ValueError:
        raise CfgRefused(section, "conf_keys" if code == "conf_parse" else code, {"kind": kind}) from None
    return parsed


def _pub(priv: str) -> str:
    try:
        return pubkey_of(priv)
    except ValueError:
        return ""


def _iface_str(address: str) -> str:
    try:
        return str(ipaddress.IPv4Interface(address))
    except ValueError:
        return address


def _net4(text: str) -> ipaddress.IPv4Network | None:
    try:
        return ipaddress.IPv4Network(text, strict=True)
    except ValueError:
        return None


_FIXED: Final = (("Interface", "PrivateKey"), ("Peer", "PublicKey"), ("Peer", "PresharedKey"),
                 *(("Interface", k) for k in ("Jc", "Jmin", "Jmax", "S1", "S2", "S3", "S4", "H1", "H2", "H3", "H4",
                                              "I1", "I2", "I3", "I4", "I5")))

