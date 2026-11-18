"""check_conf.py — проверка формы конфигов в документе: линк, аплинк, смена ключей линка, разделы резерва,
документ целиком.

Белый список ключей по видам конфига — у службы хоста (`core.link.model.conf_check`), его зовут и здесь, чтобы
отказ был до отправки. Правило «какими должны быть `AllowedIPs`» сторона передаёт аргументом (`AllowedCheck`):
сервер собирает желаемое (`slots/cfg`), шлюз проверяет принятое (`gw/cfg`).
"""
from __future__ import annotations

import dataclasses
import ipaddress
import re
from dataclasses import fields
from typing import Callable, Final, Literal, Mapping, Sequence, cast

from awgbot.agent.wire.gwchan.check import (HOST_RE, CfgRefused, check_admin, check_bot, check_env, check_mail,
                                            check_server, norm, port)
from awgbot.agent.wire.gwchan.doc import (QUORUM_MEMBERS_MAX, Doc, EnvPut, LinkConf, QuorumPoint, QuorumSection,
                                          ReserveSection, UplinkConf, section_form)
from awgbot.agent.wire.gwchan.doc import parse as parse_doc
from awgbot.agent.wire.gwchan.kinds import Json
from awgbot.agent.wire.gwchan.reasons import CfgWhy
from awgbot.agent.wire.gwchan.wgconf import Parsed, WgConfError, is_pubkey, parse, render, set_value, split_list, to_lines
from awgbot.agent.wire.keys import pubkey_of
from awgbot.agent.wire.quorum.addrs import is_probe
from awgbot.agent.wire.quorum.timing import TimingDigits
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


def check_reserve(raw: object) -> ReserveSection:
    """Раздел `reserve`: конфиг линка к резерву (белый список `rsvlink`, `Table = off`), поля по форме."""
    sec = raw if isinstance(raw, ReserveSection) else _reserve_of(raw)
    parsed = _conf("reserve", sec.link.conf, "rsvlink")
    if norm(parsed.get("Interface", "Table")) != "off":
        raise CfgRefused("reserve", "conf_keys", {"key": "Table"})
    if not norm(parsed.get("Peer", "Endpoint")):
        raise CfgRefused("reserve", "section_form", {"key": "Endpoint"})
    if not _pub(parsed.get("Interface", "PrivateKey")) or not is_pubkey(parsed.get("Peer", "PublicKey")):
        raise CfgRefused("reserve", "section_form", {"key": "keys"})
    state = norm(sec.state) or "idle"
    if state not in ("idle", "away"):
        raise CfgRefused("reserve", "section_form", {"key": "state"})
    host = norm(sec.self)
    if host and HOST_RE.fullmatch(host) is None:
        raise CfgRefused("reserve", "section_form", {"key": "self"})
    return ReserveSection(self=host, state=state, move=int(sec.move), name=sec.name[:64], slot=int(sec.slot),
                          record=norm(sec.record)[:253], peer_host=norm(sec.peer_host)[:253],
                          chan=sec.chan if 0 <= sec.chan <= 65535 else 0, tg=bool(sec.tg),
                          peer_name=sec.peer_name[:64], link=LinkConf(conf=render(parsed, "rsvlink")))


def check_quorum(raw: object) -> QuorumSection:
    """Раздел `quorum`: линия a|b, поколение и порог, состав узлами (не пуст, не больше `QUORUM_MEMBERS_MAX` —
    больше отвергается, а не обрезается), порт ответчика, конфиги зондов (`h` —
    обязателен, `r` — по желанию: белый список `rsvlink` без `Table`, `Endpoint` есть, адрес и единственный /32
    `AllowedIPs` — из блока зондов `wire/quorum/addrs`), точка ключа кворума (x 2…254, y — 16 байт hex, поколение
    > 0, отпечаток многочлена — 16 hex; без `y` — точки нет: нули)."""
    sec = raw if isinstance(raw, QuorumSection) else _quorum_of(raw)
    l = norm(sec.l)
    if l not in ("a", "b"):
        raise CfgRefused("quorum", "section_form", {"key": "l"})
    members = tuple(str(m) for m in sec.members)
    if not members or len(members) > QUORUM_MEMBERS_MAX or any(_MEMBER.fullmatch(m) is None for m in members):
        raise CfgRefused("quorum", "section_form", {"key": "members"})
    probes: dict[Literal["h", "r"], str] = {}
    for key, text in sec.probes.items():
        parsed = _conf("quorum", text, "rsvlink")
        allowed_ip = norm(parsed.get("Peer", "AllowedIPs"))
        addr = norm(parsed.get("Interface", "Address"))
        if "," in allowed_ip or not allowed_ip.endswith("/32") or not is_probe(allowed_ip) or not is_probe(addr):
            raise CfgRefused("quorum", "section_form", {"key": f"probes.{key}"})
        if not norm(parsed.get("Peer", "Endpoint")) or norm(parsed.get("Interface", "Table")):
            raise CfgRefused("quorum", "section_form", {"key": f"probes.{key}"})
        probes[key] = render(parsed, "rsvlink")
    if "h" not in probes:
        raise CfgRefused("quorum", "section_form", {"key": "probes.h"})
    p = sec.point
    if p.y and (not 2 <= p.x <= 254 or _HEX32.fullmatch(p.y) is None or p.q_gen <= 0
                or _HEX16.fullmatch(p.qf) is None):
        raise CfgRefused("quorum", "section_form", {"key": "point"})
    point = QuorumPoint(x=p.x, y=p.y, q_gen=p.q_gen, qf=p.qf) if p.y else QuorumPoint(x=0, y="", q_gen=0, qf="")
    if sec.port and not 1 <= sec.port <= 65535:
        raise CfgRefused("quorum", "port", {"key": "port"})
    timing: dict[str, int] = {}
    for tk, val in sec.timing.items():
        if tk in _TIMING_KEYS:
            if isinstance(val, bool) or not isinstance(val, int) or val < 0:
                raise CfgRefused("quorum", "section_form", {"key": f"timing.{tk}"})
            timing[tk] = val
    return QuorumSection(l=l, g=int(sec.g), members=members, t=int(sec.t), port=int(sec.port), e=int(sec.e),
                         probes=probes, point=point, timing=timing)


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
        mail=None if doc.mail is None else check_mail(dataclasses.asdict(doc.mail)),
        admin=None if doc.admin is None else check_admin(cast(Json, list(doc.admin))),
        bot=None if doc.bot is None else check_bot({"p": doc.bot.p} if not doc.bot.p
                                                    else {"p": doc.bot.p, "token": doc.bot.token}),
        uplink=None if doc.uplink is None else _uplink_checked(doc.uplink),
        reserve=None if doc.reserve is None else check_reserve(doc.reserve),
        quorum=None if doc.quorum is None else check_quorum(doc.quorum))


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


def _reserve_of(raw: object) -> ReserveSection:
    form = section_form("reserve", raw if isinstance(raw, dict) else None)
    if not isinstance(form, dict):
        raise CfgRefused("reserve", "not_dict")
    sec = parse_doc({"reserve": form}).reserve
    assert sec is not None
    return sec


def _quorum_of(raw: object) -> QuorumSection:
    form = section_form("quorum", raw if isinstance(raw, dict) else None)
    if not isinstance(form, dict):
        raise CfgRefused("quorum", "not_dict")
    sec = parse_doc({"quorum": form}).quorum
    assert sec is not None
    return sec


_FIXED: Final = (("Interface", "PrivateKey"), ("Peer", "PublicKey"), ("Peer", "PresharedKey"),
                 *(("Interface", k) for k in ("Jc", "Jmin", "Jmax", "S1", "S2", "S3", "S4", "H1", "H2", "H3", "H4",
                                              "I1", "I2", "I3", "I4", "I5")))
_MEMBER: Final = re.compile(r"[ab]([1-9][0-9]?)?")
_HEX32: Final = re.compile(r"[0-9a-f]{32}")
_HEX16: Final = re.compile(r"[0-9a-f]{16}")
_TIMING_KEYS: Final = tuple(f.name for f in fields(TimingDigits))   # цифры кворума лидера — голосующим
