"""Случаи install/reserve-gw-setup.sh: постоянный линк шлюза к резервному серверу."""
from __future__ import annotations

from tests5.kit.shcases._common import OBF, key
from tests5.kit.shkit import Case, rule

S = "reserve-gw-setup.sh"
CONF = "/etc/awg-gw/awgrsv.conf"
STATE = "/var/lib/awg-gw/rsv.status"
GWST = "/etc/awg-gw/gateway.status"
CG = "/sys/fs/cgroup/system.slice/awg-bot.service/cgroup.procs"
IN = "<T>/in/awgrsv.conf"


def rsv_conf(tag: str = "a", extra: str = "", allowed: str = "10.99.97.1/32, 10.8.2.0/24") -> str:
    return (f"[Interface]\nAddress = 10.99.97.2/30\nPrivateKey = {key('rsv' + tag)}\nTable = off\n{OBF}{extra}\n"
            f"[Peer]\nPublicKey = {key('rsvpub' + tag)}\nPresharedKey = {key('rsvpsk' + tag)}\n"
            f"Endpoint = 198.51.100.30:47200\nAllowedIPs = {allowed}\nPersistentKeepalive = 25\n")


DROP = rule("iptables -w -S FORWARD", out="-P FORWARD DROP\n-A FORWARD -i awgrsv -j ACCEPT\n")
OLD_ACCEPT = rule("iptables -w -C FORWARD -i awgrsv -j ACCEPT", times=1)
RULES_BOTH = "0:\tfrom all lookup local\n32764:\tfrom all fwmark 0x53 lookup 152\n32765:\tfrom all fwmark 0x52 lookup 152\n"
RULES_52 = "0:\tfrom all lookup local\n32765:\tfrom all fwmark 0x52 lookup 152\n"
LIVE = {CONF: (rsv_conf(), 0o600), STATE: "open=1\nsrc=10.8.2.0/24\nadmins=10.8.1.2\ntg=0\n",
        GWST: "GW_STATUS=confirmed\nSSH_PORT=2222\n"}
TG_LIVE = {**LIVE, STATE: "open=0\nsrc=\nadmins=10.8.1.2,10.8.1.3\ntg=1\n", CG: ""}

CASES = [
    # новый линк: копия конфига, проверка, состояние с адресами админов, подъём, таблица,
    # правило метки, ACCEPT в чужой FORWARD с политикой DROP, юнит
    Case(S, "up.new", ("--up", IN), env={"ADMIN_IPS": "10.8.1.2,10.8.1.3;x"},
         seed={IN: rsv_conf(), GWST: "GW_STATUS=confirmed\nSSH_PORT=2222\n"}, rules=(DROP, OLD_ACCEPT)),
    Case(S, "up.same", ("--up", IN), seed={IN: rsv_conf(), **LIVE}, links=("awgrsv",),
         rules=(rule("ip rule list", out=RULES_52),)),
    # линк стоит, конфиг другой — syncconf без пересоздания
    Case(S, "up.syncconf", ("--up", IN), seed={IN: rsv_conf("b"), **LIVE}, links=("awgrsv",)),
    Case(S, "up.syncconf-fails", ("--up", IN), seed={IN: rsv_conf("b"), **LIVE}, links=("awgrsv",),
         rules=(rule("awg syncconf *", rc=1),)),
    Case(S, "up.refused-hook", ("--up", IN), seed={IN: rsv_conf(extra="postup = id\n")}),
    Case(S, "up.refused-table", ("--up", IN), seed={IN: rsv_conf().replace("Table = off\n", "Table = 52\n")}),
    Case(S, "up.link-fails", ("--up", IN), seed={IN: rsv_conf()}, rules=(rule("awg-quick up *", rc=1),)),
    # блок tg (cgroup агента есть) не принят — таблица без него, tg=0 в состоянии
    Case(S, "up.tg-block-refused", ("--up", IN), seed={IN: rsv_conf(), **TG_LIVE},
         rules=(rule("nft -f -", rc=1, err="Error: cgroupv2 path fails\n", times=1),)),
    Case(S, "up.nft-refuses", ("--up", IN), seed={IN: rsv_conf()}, rules=(rule("nft -f -", rc=1),)),
    Case(S, "reassert", ("--reassert",), seed=TG_LIVE, rules=(DROP,)),
    Case(S, "reassert.no-conf", ("--reassert",)),
    Case(S, "open", ("--open", "10.8.2.0/24 10.8.3.0/24,;rm"), seed=LIVE),
    # набора нет в ядре — таблица заново из состояния
    Case(S, "open.no-set", ("--open", "10.8.2.0/24"), seed=LIVE,
         rules=(rule("nft flush set inet awg_rsv_guard rsv_open4", rc=1),)),
    Case(S, "open.garbage", ("--open", ";,,"), seed=LIVE),
    Case(S, "close", ("--close",), seed=LIVE),
    Case(S, "down", ("--down",), seed=TG_LIVE, links=("awgrsv",),
         rules=(rule("ip rule list", out=RULES_BOTH, times=1), rule("ip rule list", out=RULES_52, times=2),
                rule("iptables -w -C FORWARD -o awgrsv -m comment --comment awg-bot -j ACCEPT", times=1))),
    Case(S, "remove", ("--remove",), seed={**LIVE, "/etc/systemd/system/awg-rsv-gw.service": "[Service]\n"},
         links=("awgrsv",)),
    Case(S, "tg.on", ("--tg", "on"), seed={**LIVE, CG: ""}, links=("awgrsv",)),
    Case(S, "tg.on-link-down", ("--tg", "on"), seed={**LIVE, CG: ""}),
    Case(S, "tg.on-no-cgroup", ("--tg", "on"), seed=LIVE, links=("awgrsv",)),
    Case(S, "tg.off", ("--tg", "off"), seed=TG_LIVE, links=("awgrsv",),
         rules=(rule("ip rule list", out=RULES_BOTH, times=1),)),
    Case(S, "tg.bad", ("--tg", "maybe"), seed=LIVE),
    Case(S, "status", ("--status",), seed=TG_LIVE, links=("awgrsv",),
         rules=(rule("awg show awgrsv transfer", out=f"{key('rsvpuba')}\t1200\t3400\n"),)),
    Case(S, "status.absent", ("--status",)),
    Case(S, "usage", ()),
]
