"""Случаи install/routing-link-setup.sh: линк слота шлюза на стороне сервера AWG."""
from __future__ import annotations

from tests5.kit.shcases._common import APP_YAML, OBF, key
from tests5.kit.shkit import Case, rule

S = "routing-link-setup.sh"
CONF = "/etc/amnezia/amneziawg/awglink.conf"
GW = "/root/gw-awglink.conf"
TPL = "/etc/systemd/system/awg-link@.service"
LEGACY = "/etc/systemd/system/awg-link.service"
APP = "/etc/awg-bot/conf/app.yaml"
ENV = {"ENDPOINT_HOST": "203.0.113.10", "LINK_PORT": "443"}


def vps_conf(tag: str = "old", port: int = 443) -> str:
    return (f"# link, seed\n[Interface]\nAddress = 10.99.99.1/30\nListenPort = {port}\n"
            f"PrivateKey = {key('vps' + tag)}\nTable = off\n{OBF}\n[Peer]\nPublicKey = {key('gwpub' + tag)}\n"
            f"PresharedKey = {key('psk' + tag)}\nAllowedIPs = 0.0.0.0/0\nPersistentKeepalive = 25-35\n")


def gw_conf(tag: str = "old") -> str:
    return (f"[Interface]\nAddress = 10.99.99.2/30\nPrivateKey = {key('gw' + tag)}\n{OBF}\n[Peer]\n"
            f"PublicKey = {key('vpspub' + tag)}\nPresharedKey = {key('psk' + tag)}\n"
            f"Endpoint = 198.51.100.7:443\nAllowedIPs = 10.8.1.0/24, 10.99.99.0/30\nPersistentKeepalive = 25-35\n")


TPL_NEW = "[Service]\nExecStart=/usr/local/sbin/routing-link-setup.sh --reassert\nExecStop=/usr/local/sbin/routing-link-setup.sh --down\n"
TPL_OLD = "[Service]\nExecStart=/usr/local/sbin/routing-link-setup.sh --reassert\nExecStop=/usr/bin/awg-quick down %i\n"
LIVE = {CONF: (vps_conf(), 0o600), GW: (gw_conf(), 0o600), TPL: TPL_NEW}
STAGED = {**LIVE, f"{CONF}.next": (vps_conf("new"), 0o600), f"{GW}.next": (gw_conf("new"), 0o600)}
EXEMPT = rule("nft list table inet awg_bot_guard",
              out='table inet awg_bot_guard {\n  chain postrouting {\n    oifname != { "awg0", "awglink" } masquerade\n  }\n}\n')

CASES = [
    Case(S, "apply.fresh", ("--apply",), env={**ENV, "PEER_LAN_NETS": "192.168.50.0/24 bad 10.20.0.0/16"},
         seed={APP: APP_YAML}),
    # внешний адрес не задан — первый глобальный IPv4 хоста
    Case(S, "apply.endpoint-detected", ("--apply",), env={"LINK_IF": "awglink2", "LINK_CIDR": "10.99.99.4/30"},
         rules=(rule("ip -4 addr show scope global", out="2: eth0    inet 198.51.100.7/24 brd 198.51.100.255 scope global eth0\n"),)),
    Case(S, "apply.configured-up", ("--apply",), env=ENV, seed=LIVE, links=("awglink",)),
    Case(S, "apply.configured-down", ("--apply",), env=ENV, seed=LIVE),
    Case(S, "apply.port-busy", ("--apply",), env=ENV,
         rules=(rule("ss -lnup", out='UNCONN 0 0 0.0.0.0:443 0.0.0.0:* users:(("other",pid=7,fd=3))\n'),)),
    Case(S, "apply.old-tools", ("--apply",), env=ENV,
         rules=(rule("awg --version", out="amneziawg-tools v1.0.20231215\n"),)),
    Case(S, "apply.no-awg-quick", ("--apply",), env=ENV, absent=("awg-quick",)),
    Case(S, "plan", (), env=ENV),
    # новые ключи при живом линке: прежний конфиг прочь, всё заново
    Case(S, "rekey", ("--rekey",), env=ENV, seed={**LIVE, LEGACY: "[Service]\n"}, links=("awglink",)),
    Case(S, "reassert.same", ("--reassert",), seed=LIVE, links=("awglink",),
         rules=(rule("awg show awglink listen-port", out="443\n"), EXEMPT)),
    # порт сменили в конфиге руками — линк переподнимается; прежнее правило iptables снимается
    Case(S, "reassert.port-drift", ("--reassert",), seed={**LIVE, CONF: (vps_conf(port=8443), 0o600)},
         links=("awglink",),
         rules=(rule("awg show awglink listen-port", out="443\n"),
                rule("iptables -t nat -C POSTROUTING -s 10.8.1.0/24 -o awglink -j ACCEPT", times=2))),
    Case(S, "reassert.down", ("--reassert",), seed=LIVE),
    # прежний юнит awg-link.service и шаблон с ExecStop мимо скрипта — переезд на шаблон
    Case(S, "reassert.legacy-unit", ("--reassert",),
         seed={CONF: (vps_conf(), 0o600), TPL: TPL_OLD, LEGACY: "[Service]\n"}, links=("awglink",)),
    Case(S, "reassert.no-conf", ("--reassert",)),
    Case(S, "adopt", ("--adopt",), seed={CONF: (vps_conf(), 0o600)}),
    Case(S, "adopt.no-conf", ("--adopt",)),
    Case(S, "rekey-stage", ("--rekey-stage",), env={"ENDPOINT_HOST": "vpn.example.org", "LINK_I1": "<b 0xc0ffee>"},
         seed=LIVE, links=("awglink",)),
    Case(S, "rekey-stage.not-configured", ("--rekey-stage",)),
    Case(S, "rekey-commit", ("--rekey-commit",), seed=STAGED, links=("awglink",)),
    # новые ключи не подняли линк — прежние назад, линк на них
    Case(S, "rekey-commit.up-fails", ("--rekey-commit",), seed=STAGED, links=("awglink",),
         rules=(rule("awg-quick up awglink", rc=1, err="Invalid argument\n", times=1),)),
    Case(S, "rekey-commit.nothing-staged", ("--rekey-commit",), seed=LIVE),
    Case(S, "rekey-revert", ("--rekey-revert",),
         seed={**LIVE, f"{CONF}.prev": (vps_conf("prev"), 0o600), f"{GW}.prev": (gw_conf("prev"), 0o600)},
         links=("awglink",)),
    Case(S, "rekey-revert.up-fails", ("--rekey-revert",),
         seed={**LIVE, f"{CONF}.prev": (vps_conf("prev"), 0o600)}, links=("awglink",),
         rules=(rule("awg-quick up awglink", rc=1),)),
    Case(S, "rekey-drop", ("--rekey-drop",), seed={**STAGED, f"{CONF}.prev": (vps_conf("prev"), 0o600)}),
    # замена устройства по токену: прежние ключи — в .join-prev, новые — без PSK, со штампом
    Case(S, "join-stage", ("--join-stage",), env={**ENV, "JOIN_ID": "0123456789abcdef", "JOIN_PREV": "1"},
         seed={**LIVE, CONF: (vps_conf(port=8443), 0o600)}, links=("awglink",)),
    Case(S, "join-stage.no-id", ("--join-stage",), env=ENV),
    Case(S, "join-revert", ("--join-revert",),
         seed={**LIVE, f"{CONF}.join-prev": (vps_conf("prev"), 0o600), f"{GW}.join-prev": (gw_conf("prev"), 0o600)},
         links=("awglink",)),
    Case(S, "join-revert.nothing", ("--join-revert",), seed=LIVE),
    Case(S, "join-drop", ("--join-drop",),
         seed={**LIVE, f"{CONF}.join-prev": (vps_conf("prev"), 0o600), f"{GW}.join-prev": (gw_conf("prev"), 0o600)}),
    Case(S, "down", ("--down",), seed=LIVE, links=("awglink",)),
    Case(S, "down.not-up", ("--down",), seed=LIVE),
    Case(S, "rollback", ("--rollback",),
         seed={**STAGED, LEGACY: "[Service]\n", "/root/awg-gw-bundle.sh": ("#!/bin/sh\n", 0o600)},
         links=("awglink",),
         rules=(rule("iptables -t nat -C POSTROUTING -s 10.8.1.0/24 -o awglink -j ACCEPT", times=1),)),
    # второй линк: шаблон общий и ещё нужен первому — остаётся
    Case(S, "rollback.second-link", ("--rollback",), env={"LINK_IF": "awglink2"},
         seed={"/etc/amnezia/amneziawg/awglink2.conf": (vps_conf(), 0o600), TPL: TPL_NEW,
               "/etc/systemd/system/multi-user.target.wants/awg-link@awglink.service": TPL_NEW}),
    Case(S, "bad-port", ("--apply",), env={"LINK_PORT": "70000"}),
]
