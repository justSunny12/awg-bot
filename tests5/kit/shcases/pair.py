"""Случаи install/reserve-pair-setup.sh: линк пары серверов AWG (резерв)."""
from __future__ import annotations

from tests5.kit.shcases._common import APP_YAML, OBF, OBF_ENV, key
from tests5.kit.shkit import Case, rule

S = "reserve-pair-setup.sh"
CONF = "/etc/amnezia/amneziawg/awgpair.conf"
UNIT = "/etc/systemd/system/awg-pair.service"
APP = "/etc/awg-bot/conf/app.yaml"


def pair_conf(tag: str = "old", psk: bool = False, endpoint: bool = True, stamp: str = "") -> str:
    head = "# pair, seed\n"
    if stamp:
        head += f"# awg-bot: пара {stamp}\n"
    return (head + f"[Interface]\nAddress = 10.99.98.2/30\nListenPort = 47101\nPrivateKey = {key('pp' + tag)}\n{OBF}\n"
            f"[Peer]\nPublicKey = {key('ppub' + tag)}\n" + (f"PresharedKey = {key('ppsk' + tag)}\n" if psk else "")
            + "AllowedIPs = 10.99.98.1/32\n" + ("Endpoint = 198.51.100.20:47101\n" if endpoint else "")
            + "PersistentKeepalive = 25-35\n")


PEER = {"PAIR_PRIV": key("joinpriv"), "PAIR_PEER_PUB": key("joinpeer"), "PAIR_ENDPOINT": "198.51.100.20:47101"}
LIVE = {CONF: (pair_conf(stamp="inv01"), 0o600), UNIT: "[Service]\nExecStart=/usr/local/sbin/reserve-pair-setup.sh --reassert\n"}

CASES = [
    # пригласивший: ключи обеих сторон, конфиг со штампом, подъём, юнит, ключи — в stdout
    Case(S, "stage", ("--stage",), env={"PAIR_ID": "inv01"}, seed={APP: APP_YAML}),
    Case(S, "stage.no-id", ("--stage",)),
    Case(S, "stage.up-fails", ("--stage",), env={"PAIR_ID": "inv01"}, rules=(rule("awg-quick up awgpair", rc=1),)),
    # принявший: ключи и обфускация из приглашения, первый адрес, Endpoint
    Case(S, "join", ("--join",), env={"PAIR_ID": "inv01", **PEER, **OBF_ENV}),
    Case(S, "join.no-obf", ("--join",), env={"PAIR_ID": "inv01", **PEER}),
    Case(S, "join.bad-key", ("--join",), env={"PAIR_ID": "inv01", **PEER, **OBF_ENV, "PAIR_PEER_PUB": "DUMMY;id"}),
    Case(S, "rekey-stage", ("--rekey-stage",), seed=LIVE, links=("awgpair",)),
    Case(S, "rekey-stage.no-conf", ("--rekey-stage",)),
    Case(S, "rekey-commit", ("--rekey-commit",),
         seed={**LIVE, f"{CONF}.next": (pair_conf("new", psk=True), 0o600)}, links=("awgpair",)),
    # новые ключи не подняли линк — прежний конфиг назад и подъём на нём
    Case(S, "rekey-commit.up-fails", ("--rekey-commit",),
         seed={**LIVE, f"{CONF}.next": (pair_conf("new", psk=True), 0o600)}, links=("awgpair",),
         rules=(rule("awg-quick up awgpair", rc=1, times=1),)),
    Case(S, "rekey-revert", ("--rekey-revert",),
         seed={**LIVE, f"{CONF}.prev": (pair_conf("prev"), 0o600), f"{CONF}.next": (pair_conf("new"), 0o600)},
         links=("awgpair",)),
    Case(S, "rekey-drop", ("--rekey-drop",),
         seed={**LIVE, f"{CONF}.prev": (pair_conf("prev"), 0o600), f"{CONF}.next": (pair_conf("new"), 0o600)}),
    # ключи второй стороны каналом: прежний — .prev, новый поднялся — .prev прочь
    Case(S, "set-peer", ("--set-peer",),
         env={"PAIR_PRIV": key("setpriv"), "PAIR_PEER_PUB": key("setpeer"), "PAIR_PSK": key("setpsk"), **OBF_ENV},
         seed=LIVE, links=("awgpair",)),
    Case(S, "set-peer.up-fails", ("--set-peer",),
         env={"PAIR_PRIV": key("setpriv"), "PAIR_PEER_PUB": key("setpeer"), **OBF_ENV},
         seed=LIVE, links=("awgpair",), rules=(rule("awg-quick up awgpair", rc=1, times=1),)),
    Case(S, "set-peer.bad-obf", ("--set-peer",),
         env={"PAIR_PRIV": key("setpriv"), "PAIR_PEER_PUB": key("setpeer"), **OBF_ENV, "H1": "1-2;x"},
         seed=LIVE),
    # новый адрес второй стороны: всё прочее и штамп — из живого конфига, линк не трогается
    Case(S, "set-endpoint", ("--set-endpoint",), env={"PAIR_ENDPOINT": "203.0.113.7:47101"},
         seed=LIVE, links=("awgpair",)),
    Case(S, "set-endpoint.rekey", ("--set-endpoint",), env={"PAIR_ENDPOINT": "203.0.113.7:47101"},
         seed={**LIVE, f"{CONF}.next": (pair_conf("new", psk=True), 0o600)}, links=("awgpair",)),
    Case(S, "set-endpoint.bad", ("--set-endpoint",), env={"PAIR_ENDPOINT": "203.0.113.7:47101\nPostUp = id"},
         seed=LIVE, links=("awgpair",)),
    Case(S, "rollback", ("--rollback",),
         seed={**LIVE, f"{CONF}.prev": (pair_conf("prev"), 0o600)}, links=("awgpair",)),
    # восстановление: конфиг есть, юнита и копии скрипта нет
    Case(S, "adopt", ("--adopt",), seed={CONF: (pair_conf(), 0o600)}),
    Case(S, "adopt.no-conf", ("--adopt",)),
    Case(S, "reassert.down", ("--reassert",), seed=LIVE),
    Case(S, "reassert.up", ("--reassert",), seed=LIVE, links=("awgpair",)),
    Case(S, "reassert.no-conf", ("--reassert",)),
    Case(S, "down", ("--down",), seed=LIVE, links=("awgpair",)),
    Case(S, "status", ("--status",), seed=LIVE, links=("awgpair",)),
    Case(S, "status.absent", ("--status",)),
    Case(S, "usage", ("--bogus",)),
]
