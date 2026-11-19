"""Образцы стенда `gw.cfg`: заглушки ключей (сборкой в коде), адреса из документационных диапазонов, разделы и
документ сервера, факты обвязки последнего такта. Стенд и тесты берут их через `_make`."""
from __future__ import annotations

import base64
from dataclasses import replace
from typing import Any, Mapping

from awgbot.agent.gw.host.model import Env, Link, Uplink
from awgbot.agent.kernel.host import HostRefusal, HostRefused
from awgbot.agent.notify.mail.model import Draft
from awgbot.agent.wire.gwchan import doc, kinds, prints
from awgbot.agent.wire.gwchan.check_conf import check_doc
from awgbot.agent.wire.keys import pubkey_of
from tests5.kit import FakeClock
from tests5.wire.gwchan._make import PROBE_CONF, RSV_CONF


# ── заглушки ключей (сборкой в коде) и адреса из документационных диапазонов ───
def _key(byte: int) -> str:
    return base64.b64encode(bytes([byte]) * 32).decode()


LINK_PRIV, SRV_PUB, LINK_PSK = _key(0x11), _key(0x12), _key(0x13)
DEV_PRIV = _key(0x21)
DEV_PUB = pubkey_of(DEV_PRIV)
TWIN_PRIV = _key(0x22)
TWIN_PUB = pubkey_of(TWIN_PRIV)
OTHER_PUB = pubkey_of(_key(0x23))
UP_SRV_PUB, UP_PSK = _key(0x24), _key(0x25)
LINK_ADDR = "10.99.0.2/30"
MAIL_PASSWORD = "DUMMY-mail-secret-77"
OLD_BOT, NEW_BOT, THIRD_BOT = 111111, 222222, 333333
# номер бота — первая часть токена: проба (getMe) называет тот же номер, иначе токен не принят
TOKEN = f"{NEW_BOT}:DUMMYdummyDUMMYdummyDUMMYdummyDUMM"
TOKEN2 = f"{THIRD_BOT}:DUMMYotherDUMMYotherDUMMYotherDUMMY"

ENV: dict[str, str] = {"CLIENT_SUBNET": "10.8.0.0/24", "ADMIN_IPS": "10.8.0.2", "LAN_MODE": "1",
                       "LAN_SUBNETS": "192.168.50.0/24", "RESOLVER": "10.8.0.1", "PEER_LAN_NETS": "",
                       "LINK_CHANNEL_PORT": "8787"}
ADMIN = ({"p": "telegram", "s": "100000001", "h": "admin_one"},)
ADMIN2 = ({"p": "telegram", "s": "100000002", "h": "admin_two"},)


def link_conf(endpoint: str = "vpn.example.org:51821", keepalive: str = "25") -> str:
    """Конфиг шлюзовой стороны линка: ключи и обфускация стоящего (документ их не меняет)."""
    return ("[Interface]\n"
            f"Address = {LINK_ADDR}\n"
            f"PrivateKey = {LINK_PRIV}\n"
            "Jc = 4\nJmin = 40\nJmax = 70\nS1 = 10\nS2 = 20\nH1 = 1\nH2 = 2\nH3 = 3\nH4 = 4\n\n"
            "[Peer]\n"
            f"PublicKey = {SRV_PUB}\n"
            f"PresharedKey = {LINK_PSK}\n"
            f"Endpoint = {endpoint}\n"
            "AllowedIPs = 10.8.0.0/24, 10.99.0.0/30\n"
            f"PersistentKeepalive = {keepalive}\n")


def uplink_conf(priv: str = DEV_PRIV, endpoint: str = "wg.example.org:51820") -> str:
    return ("[Interface]\n"
            f"PrivateKey = {priv}\n"
            "Address = 10.66.0.5/32\n"
            "Table = off\n\n"
            "[Peer]\n"
            f"PublicKey = {UP_SRV_PUB}\n"
            f"PresharedKey = {UP_PSK}\n"
            f"Endpoint = {endpoint}\n"
            "AllowedIPs = 0.0.0.0/0\n"
            "PersistentKeepalive = 25\n")


def uplink(endpoint: str = "wg.example.org:51820", *, prev: str = "", twin: bool = False) -> doc.UplinkConf:
    """Раздел `uplink`: конфиг устройства этого шлюза (или двойника — `twin`), его открытый ключ, прежний ключ."""
    if twin:
        return doc.UplinkConf(conf=uplink_conf(TWIN_PRIV, endpoint), pubkey=TWIN_PUB, prev_pubkey=prev or DEV_PUB)
    return doc.UplinkConf(conf=uplink_conf(DEV_PRIV, endpoint), pubkey=DEV_PUB, prev_pubkey=prev)


STANDING_UPLINK = uplink()
MOVED_UPLINK = uplink("wg2.example.org:43125")


def mail(login: str = "box@example.org", password: str = MAIL_PASSWORD) -> doc.MailSec:
    return doc.MailSec(login=login, password=password, imap_host="imap.example.org", imap_port=993,
                       smtp_host="smtp.example.org", smtp_port=465)


def draft_of(sec: doc.MailSec) -> Draft:
    return Draft(login=sec.login, password=sec.password, imap_host=sec.imap_host, imap_port=sec.imap_port,  # type: ignore[arg-type]
                 smtp_host=sec.smtp_host, smtp_port=sec.smtp_port)                                         # type: ignore[arg-type]


def reserve_sec(**over: Any) -> doc.ReserveSection:
    base = doc.ReserveSection(self="203.0.113.10", state="idle", move=0, name="Alpha", slot=3,
                              record="vpn.example.org", peer_host="203.0.113.9", chan=8788, tg=True,
                              peer_name="Beta", link=doc.LinkConf(conf=RSV_CONF))
    return replace(base, **over)


def quorum_sec() -> doc.QuorumSection:
    return doc.QuorumSection(l="a", g=2, members=("a", "b", "a3"), t=2, port=8789, e=4, probes={"h": PROBE_CONF},
                             point=doc.QuorumPoint(x=3, y="ab" * 16, q_gen=1, qf="0123456789abcdef"), timing={})


def section_prints(d: doc.Doc) -> dict[str, str]:
    """Отпечатки разделов документа функциями провода (как их считает сервер)."""
    out: dict[str, str] = {}
    if d.server is not None:
        out["server"] = prints.server_print(d.server.name)
    if d.env is not None:
        out["env"] = prints.env_print(d.env)
    if d.link is not None:
        out["link"] = prints.link_print(d.link.conf)
    if d.mail is not None:
        out["mail"] = prints.mail_print(d.mail)
    if d.admin is not None:
        out["admin"] = prints.admin_print(d.admin)
    if d.bot is not None:
        out["bot"] = prints.bot_print(d.bot)
    if d.uplink is not None:
        out["uplink"] = prints.uplink_print(d.uplink)
    if d.reserve is not None:
        out["reserve"] = prints.reserve_print(d.reserve)
    if d.quorum is not None:
        out["quorum"] = prints.quorum_print(d.quorum)
    return out


def document(gen: int = 7, *, env: Mapping[str, str] | None = None, **sections: Any) -> doc.Doc:
    """Документ сервера: env обязателен (по умолчанию — тот, что стоит), прочие разделы — какие названы; `hash` —
    `prints.doc_print` отпечатков разделов."""
    d = doc.Doc(gen=gen, hash="", env=dict(env if env is not None else ENV), **sections)   # type: ignore[arg-type]
    return replace(d, hash=prints.doc_print(section_prints(d)))                            # type: ignore[arg-type]


def checked(d: doc.Doc) -> doc.Doc:
    """Документ, как его пропускает проверка шлюза (самопроверка образцов)."""
    fixed = {"PrivateKey": LINK_PRIV, "PublicKey": SRV_PUB, "PresharedKey": LINK_PSK, "Jc": "4", "Jmin": "40",
             "Jmax": "70", "S1": "10", "S2": "20", "H1": "1", "H2": "2", "H3": "3", "H4": "4"}
    return check_doc(d, link_cidr="10.99.0.0/30", address=LINK_ADDR, fixed=fixed)


def body_of(d: doc.Doc) -> Mapping[str, Any]:
    """Тело слова `cfg`, как его разобрал словарь стороны шлюза."""
    return kinds.parse("server", {"t": "cfg", **doc.build(d)}).body


def refusal(op: str, code: str = "unavailable", why: str = "down") -> HostRefused:
    return HostRefused(HostRefusal(op=op, code=code, why=why, detail="DUMMY"))   # type: ignore[arg-type]


def note_codes(fields: Mapping[str, object]) -> list[str]:
    """Коды пояснений `evt_gateway_cfg_applied.notes` (составной вид `gw_doc_note{code, os}`)."""
    out: list[str] = []
    for n in fields.get("notes") or ():                                            # type: ignore[union-attr]
        out.append(str(n["code"] if isinstance(n, Mapping) else getattr(n, "code")))
    return out


def link_fact(clock: FakeClock) -> Link:
    return Link(up=True, alive=True, handshake="fresh", age=20, rx=10_000, tx=5_000, addr=LINK_ADDR,   # type: ignore[arg-type]
                peer="203.0.113.10", month="2026-01", month_rx=10_000, month_tx=5_000, at=clock.moment())  # type: ignore[arg-type]


def uplink_fact(handshake: str = "fresh", age: int | None = 20) -> Uplink:
    return Uplink(iface="awg0", handshake=handshake, age=age, endpoint="wg.example.org",   # type: ignore[arg-type]
                  endpoint_is_ip=False, device=DEV_PUB[:8], rule=True, route=True)      # type: ignore[arg-type]


DEAD = uplink_fact("stale", 900)
UNKNOWN = uplink_fact("unknown", None)


def env_fact(env: Mapping[str, str]) -> Env:
    def toks(k: str) -> tuple[Any, ...]:
        return tuple(env.get(k, "").split())
    return Env(client_subnet=env.get("CLIENT_SUBNET") or None, link_if="awglink",            # type: ignore[arg-type]
               admin_ips=toks("ADMIN_IPS"), lan_mode=env.get("LAN_MODE") == "1",
               lan_subnets=toks("LAN_SUBNETS"), peer_lan_nets=toks("PEER_LAN_NETS"),
               resolver=env.get("RESOLVER") or None,
               channel_port=int(env["LINK_CHANNEL_PORT"]) if env.get("LINK_CHANNEL_PORT") else None)  # type: ignore[arg-type]
