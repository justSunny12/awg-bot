"""_prints.py — отпечатки того, что стоит на шлюзе: разделы документа для снимка канала."""
from __future__ import annotations

import ipaddress
from typing import TYPE_CHECKING, Any, Final

from awgbot.agent.gw._kit import Rec
from awgbot.common import wgconf
from awgbot.common.gwchan import gwcfg

if TYPE_CHECKING:
    from awgbot.agent.gw.cfg.ops import Cfg

GWCFG_GEN_KEY: Final = "gwcfg_gen"               # поколение последнего применённого документа
GWCFG_HASH_KEY: Final = "gwcfg_hash"             # его отпечаток
GW_SERVER_NAME_KEY: Final = "gw_server_name"     # имя сервера AWG из документа (ключ панели агента)


def link_conf(c: "Cfg") -> Any:
    """Разобранный установленный конфиг линка или None (нет файла, не разбирается)."""
    text = c.p.svc.link_text()
    if not text:
        return None
    try:
        return wgconf.parse(text)
    except wgconf.WgConfError:
        return None


def link_address(c: "Cfg") -> str:
    """Адрес линка шлюзовой стороны из установленного конфига («10.99.99.2/30»)."""
    conf = link_conf(c)
    return conf.get("Interface", "Address") if conf is not None else ""


def link_cidr(c: "Cfg") -> str:
    """/30 линка по установленному конфигу."""
    addr = c.p.svc.link_address()
    try:
        return str(ipaddress.ip_interface(addr).network) if addr else ""
    except ValueError:
        return ""


def link_fixed(c: "Cfg") -> Rec:
    """Ключи, PSK и обфускация стоящего линка — то, что документ менять не
    вправе (смена ключей — только переходом). Набор — из белого списка
    линка (gw-wg-allow.list): всё [Interface], кроме Address, и ключи [Peer]."""
    conf = link_conf(c)
    if conf is None:
        return {}
    keys = wgconf.allow().keys["link"]
    fixed = {("Interface", k) for k in keys["Interface"] if k != "Address"}
    fixed |= {("Peer", k) for k in ("PublicKey", "PresharedKey") if k in keys["Peer"]}
    out = {}
    for section, items in conf.sections:
        for key, val in items:
            if (section, key) in fixed:
                out[key] = val
    return out


def mail_print(c: "Cfg") -> str:
    acc = c.p.svc.email_account()
    if acc is None:
        return ""
    return gwcfg.mail_print({"login": acc.login, "password": acc.password, "imap_host": acc.imap_host,
                             "imap_port": acc.imap_port, "smtp_host": acc.smtp_host, "smtp_port": acc.smtp_port})


def token_print(c: "Cfg") -> str:
    token = c.p.host.bot_token()
    return gwcfg.token_print(token) if token else ""


def fingerprints(c: "Cfg") -> Rec:
    """Поле `cfg` снимка: поколение последнего применённого документа и
    отпечатки разделов по стоящему. Всё из локального — инвариант снимка."""
    s, db = c.p.svc, c.p.db()
    out: Rec = {
        "gen": int(db.get_state(GWCFG_GEN_KEY) or 0),
        "env": gwcfg.env_print(s.env_current()),
        "link": gwcfg.link_print(s.link_text()),
        "uplink": s.uplink_print(cached=True),        # без команд: снимок только из локального
        "mail": mail_print(c),
        "token": token_print(c),                      # отпечаток, не сам токен
        "server": gwcfg.server_print(db.get_state(GW_SERVER_NAME_KEY) or ""),
        "reserve": s.reserve_print(),
        "quorum": s.quorum_print(),
    }
    if c.spoken():
        # новая форма: вместо отпечатка токена — отпечатки раздела бота и описателя
        # администратора (у сборки без идентичности раздела admin нет)
        del out["token"]
        out["bot"] = c.bot_print()
        if c.identity is not None:
            out["admin"] = c.admin_print()
    return out
