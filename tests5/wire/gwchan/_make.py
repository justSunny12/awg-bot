"""Образцы значений форм канала шлюза (формы — по докстроке `forms.FORM_NAMES`: `upd_id` — 8 hex, `rekey_id` —
12 hex, `run` — строка до 32 знаков), форма полей-перечней своих списков, способ собрать строки `Conf`.

Составные значения собираются функциями договора (`doc.build`, `snapshot.pack`, `keep.block`,
`services.pack`, `relay.split`, `reasons.pack_reason`, слова кворума `encode`), а не литералами: на стыке
правится одно это место.
"""
from __future__ import annotations

import base64
import json
import zlib
from typing import Any, Callable

from awgbot.agent.wire import envelope, sas
from awgbot.agent.wire.gwchan import doc, keep, reasons, relay, services, sign, snapshot
from awgbot.agent.wire.quorum import words as qw
from tests5.wire import _vectors as V

MOMENT = "2026-11-19T12:00:00+03:00"
HEX16 = "0123456789abcdef"
HEX64 = "ab" * 32
B64KEY = envelope.b64u(b"\x01" * 32)
WG_PUB = base64.b64encode(b"\x02" * 32).decode()
CONF = "[Interface]\nAddress = 10.99.0.2/30\n\n[Peer]\nPublicKey = " + WG_PUB + "\n"
# конфиг зонда кворума: адрес и единственный /32 `AllowedIPs` — из блока зондов (линия «a»: ответчик .1, зонд слота 3 —
# .4 + 3), `Endpoint` есть, `Table` нет
PROBE_CONF = ("[Interface]\nPrivateKey = " + WG_PUB + "\nAddress = 169.254.88.7/32\n\n[Peer]\nPublicKey = " + WG_PUB
              + "\nAllowedIPs = 169.254.88.1/32\nEndpoint = 203.0.113.9:51820\n")
RSV_CONF = ("[Interface]\nPrivateKey = " + WG_PUB + "\nAddress = 10.99.2.2/30\nTable = off\n\n[Peer]\nPublicKey = "
            + WG_PUB + "\nAllowedIPs = 10.99.2.1/32\nEndpoint = 203.0.113.9:51820\n")
# формы идентификаторов — по `forms.FORM_NAMES`: набор обновлений — 8 hex, смена ключей — 12 hex, запуск шлюза —
# печатная строка до 32 знаков
UPD_ID = "00112233"
REKEY_ID = "8899aabbccdd"
RUN = "fedcba987654"

ENV = {"CLIENT_SUBNET": "10.8.0.0/24", "ADMIN_IPS": "10.8.0.2", "LAN_MODE": "1", "LAN_SUBNETS": "192.168.50.0/24",
       "RESOLVER": "10.8.0.1", "PEER_LAN_NETS": "192.168.60.0/24", "LINK_CHANNEL_PORT": "8787"}
ADMIN = ({"p": "telegram", "s": "100000001", "h": "admin_one"},)
ADAPTERS = [{"p": "telegram", "handle": "gw_one_bot", "name": "Gw one"}]


def zblob(domains: str = "a.example.org\n", nets: str = "198.51.100.0/24\n") -> str:
    return base64.b64encode(zlib.compress(json.dumps({"domains": domains, "nets": nets}).encode())).decode()


def full_doc() -> doc.Doc:
    return doc.Doc(
        gen=5, hash=HEX16, server=doc.ServerSec(name="srv-one"), env=ENV, link=doc.LinkConf(conf=CONF),
        mail=doc.MailSec(login="box@example.org", password="DUMMY-mail-password", imap_host="imap.example.org",
                         imap_port=993, smtp_host="smtp.example.org", smtp_port=465),
        admin=ADMIN, bot=doc.BotSec(p="telegram", token="12345:DUMMYdummyDUMMYdummyDUMMYdummyDUMM"),
        uplink=doc.UplinkConf(conf=CONF, pubkey=WG_PUB, prev_pubkey=""),
        reserve=doc.ReserveSection(self="vpn.example.org", state="idle", move=0, name="Beta", slot=3,
                                   record="vpn.example.org", peer_host="203.0.113.9", chan=8788, tg=True,
                                   peer_name="Alpha", link=doc.LinkConf(conf=RSV_CONF)),
        quorum=doc.QuorumSection(l="a", g=2, members=("a", "b", "a3"), t=2, port=8789, e=4,
                                 probes={"h": PROBE_CONF, "r": PROBE_CONF},
                                 point=doc.QuorumPoint(x=3, y=HEX64[:32], q_gen=1, qf=HEX16),
                                 timing={"probe_seconds": 15}))


def full_ack() -> doc.Ack:
    return doc.Ack(gen=5, hash=HEX16, applied=("server", "env"), wait={"uplink": HEX16}, declined={"mail": HEX16},
                   failed={"bot": reasons.Reason("bot_refused"), "*": reasons.Reason("busy", n=5)}, retry=True)


def snap_body() -> dict[str, Any]:
    return snapshot.pack({"agent_version": "5.0.0", "awg_generation": 2, "egress_ok": True, "rev": 1,
                          "boot_id": "b0", "lan_addr": "192.168.50.2", "adapters": ADAPTERS})


def keep_items() -> keep.Items:
    return keep.Items(conf={"notify.quiet": True, "monitor.cpu_limit": 90}, fw={"SSH_FILTER": "1"}, mail=None)


def svc_items() -> list[Any]:
    t = sorted(services.SERVICE_TYPES)[0]
    return services.pack([services.Service(t=t, n="NAS", h="nas", p=445, a="192.168.50.10")])


def rst_part() -> dict[str, Any]:
    return relay.split(b"\x5a" * (relay.MIN_BYTES + 10), "backup.tar.gz")[0]


def gw1() -> str:
    return sign.sign(V.LINK_PRIV, WG_PUB, "gw-host", now=V.NOW)


def sealed() -> str:
    return sas.seal(bytes.fromhex(V.KP_JOIN), {"conf": CONF})


# образец тела каждого слова: все поля словаря (обязательные и необязательные) по форме
def _bodies() -> dict[str, Callable[[], dict[str, Any]]]:
    return {
        "hello": lambda: {"proto": 2, "agent": "5.0.0", "line": "5.0.0", "nonce": V.NONCE_B64, "lists_hash": HEX64,
                  "svc_hash": "", "own_hash": HEX64, "keep_hash": HEX16, "keep_new": False, "keep_fresh": True,
                  "join": V.JOIN_ID, "eph": B64KEY, "host": "gw-host"},
        "role": lambda: {"nonce": V.NONCE_B64, "active": True, "standby": False, "name": "srv-one",
                 "lan_virtual": ["10.200.3.0/24"], "server": "5.0.0", "line": "5.0.0", "adapters": ADAPTERS},
        "need_release": lambda: {"nonce": V.NONCE_B64, "need": "5.1.0", "line": "5.1.0"},
        "ask": lambda: {"what": "snap"},
        "snap": lambda: snap_body(),
        "delta": lambda: {**snapshot.pack({"egress_ok": False}), "rev": 2},
        "cfg": lambda: doc.build(full_doc()),
        "cfg_ack": lambda: doc.ack_build(full_ack()),
        "lists": lambda: {"hash": HEX64, "z": zblob()},
        "lists_part": lambda: {"hash": HEX64, "i": 0, "n": 2, "z": zblob()},
        "lists_ok": lambda: {"hash": HEX64},
        "lists_ack": lambda: {"hash": HEX64, "ok": False, "why": reasons.pack_reason("lists", reasons.Reason("damaged"))},
        "own_ev": lambda: {"run": RUN, "ev": [[1, "a.example.org", "vpn", True], [2, "b.example.org", "del", False]]},
        "own_set": lambda: {"gen": "gen-1", "ver": 3, "hash": HEX64, "items": [["a.example.org", "vpn"], ["b.example.org", "ru"]],
                    "upto": [RUN, 2], "rej": [["10.0.0.1", "not_domain"]]},
        "own_ack": lambda: {"hash": HEX64, "ok": True, "n": 2, "why": reasons.pack_reason("own", reasons.Reason("write"))},
        "svc": lambda: {"items": svc_items()},
        "peer_svc": lambda: {"hash": HEX64, "items": svc_items()},
        "peer_svc_ack": lambda: {"hash": HEX64, "ok": True, "n": 1, "why": reasons.pack_reason("svc", reasons.Reason("off"))},
        "keep": lambda: keep.block(keep_items(), at=MOMENT, traffic=keep.Traffic(month="2026-11", rx=10, tx=20)),
        "keep_ok": lambda: {"hash": HEX16},
        "keep_none": lambda: {},
        "keep_back": lambda: {"hash": HEX16, "at": MOMENT, "from": MOMENT,
                      "items": keep.block(keep_items(), at=MOMENT)["items"],
                      "traffic": {"month": "2026-11", "rx": 10, "tx": 20}, "why": "device", "other": True},
        "link_next": lambda: {"id": REKEY_ID, "fp": "ab12 cd34", "auto": "i1", "conf": CONF, "box": sealed()},
        "link_go": lambda: {"id": REKEY_ID},
        "link_cancel": lambda: {"id": REKEY_ID},
        "link_ack": lambda: {"id": REKEY_ID, "state": "declined",
                     "why": reasons.pack_reason("rekey", reasons.Reason("declined"))},
        "link_done": lambda: {"id": REKEY_ID, "ok": True, "keys": "new"},
        "join_eph": lambda: {"nonce": V.NONCE_B64, "server": "5.0.0", "line": "5.0.0", "eph": B64KEY, "slot": 3,
                     "slot_name": "gw-one", "until": MOMENT, "accepted": True},
        "join_ok": lambda: {"box": sealed()},
        "join_wrong": lambda: {"left": 2},
        "join_refused": lambda: {"nonce": V.NONCE_B64, "why": "code"},
        "join_done": lambda: {"id": V.JOIN_ID},
        "join_done_ok": lambda: {"id": V.JOIN_ID},
        "installed": lambda: {},
        "claim": lambda: {"token": gw1()},
        "upd": lambda: {"id": UPD_ID, "target": "v5.0.1", "digest": HEX64, "hold": False, "tries": 1, "why": "fleet"},
        "upd_commit": lambda: {"id": UPD_ID},
        "upd_revert": lambda: {"id": UPD_ID, "to": "v5.0.0"},
        "upd_ack": lambda: {"id": UPD_ID, "state": "refused", "step": "v5.0.1", "version": "5.0.0",
                    "why": reasons.pack_reason("upd", reasons.Reason("older", k="5.0.2"))},
        "qask": lambda: qw.encode(qw.QAsk(l="a", g=2, e=4, n=7)),
        "qtake": lambda: qw.encode(qw.QTake(l="a", e=5, n=7, how="vote")),
        "qtake_ok": lambda: qw.encode(qw.QTakeOk(l="a", e=5, n=7)),
        "qtake_no": lambda: qw.encode(qw.QTakeNo(l="a", e=5, n=7, why="lapsed")),
        "qrel": lambda: qw.encode(qw.QRel(l="a", e=5)),
        "qneed": lambda: qw.encode(qw.QNeed(l="a", q_gen=1, since=MOMENT, qf=HEX16)),
        "qpause": lambda: qw.encode(qw.QPause(l="a", until=MOMENT, dur=120)),
        "qstate": lambda: qw.encode(qw.QState(l="a", e=5, holder="self", r="holder")),
        "qview": lambda: qw.encode(qw.QView(l="a", g=2, w="see", since=MOMENT, e=4)),
        "rst_part": lambda: rst_part(),
        "rst_done": lambda: {"id": "abc123", "ok": False, "why": reasons.pack_reason("rst", reasons.Reason("rate", n=60))},
        "u42_state": lambda: {"stage": "ready", "n": 1},
        "u42_wait": lambda: {"until": MOMENT},
        "u42_ok": lambda: {},
        "u42_check": lambda: {"x": [1, 2]},
        "u42_back": lambda: {"why": "operator"},
    }


KINDS_WITH_BODY = tuple(_bodies())


def body(kind: str) -> dict[str, Any]:
    """Образец тела слова `kind` (собирается при вызове: отказ одной функции договора валит только свои тесты)."""
    return dict(_bodies()[kind]())


# заведомо не по форме — значение другого типа (формы приводят, но тип не меняют)
def bad_value(form: str) -> Any:
    if form in ("int", "slot"):
        return "x"
    if form == "bool":
        return "yes"
    if form in ("sections", "nets_space", "adapters", "own_events", "own_items", "own_rejects", "svc_items",
                "own_upto"):
        return "x"
    if form in ("section_prints", "section_reasons", "snapshot", "snapshot_delta", "keep_items", "part", "quorum",
                "u42") or form.startswith("sec_") or form.startswith("reason_") or form == "keep_traffic":
        return "x"
    return 12345


def conf_of(rows: list[tuple[str, int, str, str]], kind: str = "link") -> Any:
    """Строки конфига договора службы хоста `core.link.model.Conf`."""
    from awgbot.core.link.model import Conf, ConfLine
    return Conf(kind=kind, lines=tuple(ConfLine(section=s, index=i, key=k, value=v) for s, i, k, v in rows))  # type: ignore[arg-type]
