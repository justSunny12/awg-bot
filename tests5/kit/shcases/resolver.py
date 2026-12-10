"""Случаи install/awg-resolver-setup.sh: резолвер пользователей (свой экземпляр dnsmasq на <подсеть>.1)."""
from __future__ import annotations

from tests5.kit.shkit import Case, rule

S = "awg-resolver-setup.sh"
DIR = "/etc/awgbot-dns"
MAIN = DIR + "/dnsmasq.conf"
CONF = DIR + "/conf.d/awgbot-resolver.conf"
UNIT = "/etc/systemd/system/awgbot-dns.service"
DIG = rule("dig +time=3 +tries=1 +short @* example.com", out="198.51.100.34\n")
# чужие файлы системного dnsmasq: экземпляр их не читает, скрипт не трогает
FOREIGN = {"/etc/dnsmasq.d/ubuntu-fan": "bind-interfaces\n", "/etc/dnsmasq.conf": "cache-size=150\n"}
OWN_PID = 4242
MAINPID = rule("systemctl show -p MainPID --value awgbot-dns", out=f"{OWN_PID}\n")
# системная служба dnsmasq: группа её процессов и DNS хоста через заглушку systemd-resolved
SYS_CGROUP = "0::/system.slice/dnsmasq.service\n"
STUB_RESOLV = "nameserver 127.0.0.53\noptions edns0 trust-ad\n"


def conf(*addrs: str) -> str:
    return "# seed\n" + "".join(f"listen-address={a}\n" for a in addrs) + "no-resolv\n"


def line(addr: str, *procs: tuple[str, int]) -> str:
    """Строка `ss -Hlnup` слушателя :53 на `addr` с процессами (имя, pid)."""
    users = ",".join(f'("{n}",pid={p},fd=5)' for n, p in procs)
    return f"UNCONN 0 0 {addr}:53 0.0.0.0:* users:({users})\n"


def taken(addr: str, name: str = "named", pid: int = 77) -> dict[str, object]:
    """Слушатель :53 на `addr` — по форме `ss -Hlnup`."""
    return rule("ss -Hlnup *", out=line(addr, (name, pid)))


def bound(*addrs: str) -> dict[str, object]:
    """Свой экземпляр (главный процесс своего юнита) слушает `addrs`."""
    return rule("ss -Hlnup *", out="".join(line(a, ("dnsmasq", OWN_PID)) for a in addrs))


# удачный подъём: свой экземпляр занял адреса случаев, адрес отвечает
UP = (MAINPID, bound("10.8.1.1", "10.9.1.1"), DIG)


def system_dnsmasq(addr: str = "0.0.0.0", *pids: int, after: str = "") -> tuple[dict[str, object], ...]:
    """Порт держит системная служба dnsmasq процессами `pids` (по умолчанию двумя): ss видит её в обоих вопросах
    до выключения (держатель и его адреса), после — `after` либо свой экземпляр."""
    pids = pids or (812, 813)
    held = rule("ss -Hlnup *", out=line(addr, *(("dnsmasq", p) for p in pids)), times=2)
    return (MAINPID, held, *((rule("ss -Hlnup *", out=after),) if after else ()), bound("10.8.1.1", "10.9.1.1"), DIG)


def sys_seed(*pids: int, resolv: str | None = STUB_RESOLV) -> dict[str, str]:
    seed = {f"/proc/{p}/cgroup": SYS_CGROUP for p in (pids or (812, 813))}
    if resolv is not None:
        seed["/etc/resolv.conf"] = resolv
    return seed


CASES = [
    # первая установка рядом с чужими файлами системного dnsmasq: свои файлы и юнит, чужое не тронуто
    Case(S, "install.fresh", ("install", "10.8.1.1"), seed=dict(FOREIGN), rules=UP),
    Case(S, "install.again", ("install", "10.8.1.1"), pre=(("install", "10.8.1.1"),), rules=UP),
    # программы нет — пакет только с программой
    Case(S, "install.no-program", ("install", "10.8.1.1"), absent=("dnsmasq",), rules=UP),
    # dnsmasq --test отверг конфиг — прежний назад, отказ
    Case(S, "install.test-fails", ("install", "10.8.1.1"), seed={CONF: conf("10.9.1.1")},
         rules=(rule("dnsmasq --test *", rc=1, err="dnsmasq: bad option at line 3\n"),)),
    # порт 53 на нашем адресе держит чужой процесс — отказ с именем, свой прежний конфиг цел
    Case(S, "install.port-taken", ("install", "10.8.1.1"), seed={CONF: conf("10.9.1.1")},
         rules=(taken("10.8.1.1"),)),
    Case(S, "install.port-taken-first", ("install", "10.8.1.1"), rules=(taken("0.0.0.0", "dnsmasq"),)),
    # порт держит системная служба dnsmasq: выключена, строка ВНИМАНИЕ, свой экземпляр поднят
    Case(S, "install.system-dnsmasq", ("install", "10.8.1.1"), seed=sys_seed(), rules=system_dnsmasq()),
    # системная служба dnsmasq — DNS самого хоста: отказ, служба не тронута
    Case(S, "install.system-dnsmasq-host-dns", ("install", "10.8.1.1"),
         seed=sys_seed(resolv="nameserver 127.0.0.1\n"), rules=system_dnsmasq()),
    # рестарт не прошёл — откат конфига
    Case(S, "install.restart-fails", ("install", "10.8.1.1"), seed={CONF: conf("10.9.1.1")},
         rules=(rule("systemctl restart awgbot-dns", rc=1, times=1),)),
    Case(S, "install.not-active", ("install", "10.8.1.1"),
         rules=(rule("systemctl is-active --quiet awgbot-dns", rc=3),)),
    # юнит активен, а адрес свой экземпляр так и не занял — откат, как при упавшем рестарте
    Case(S, "install.not-bound", ("install", "10.8.1.1"), seed={CONF: conf("10.9.1.1")}, rules=(MAINPID,)),
    Case(S, "plan", ("plan", "10.8.1.1"), seed=dict(FOREIGN)),
    Case(S, "plan.system-dnsmasq", ("plan", "10.8.1.1"), seed=sys_seed(), rules=system_dnsmasq()),
    Case(S, "add", ("add", "10.9.1.1"), seed={CONF: conf("10.8.1.1")}, rules=UP),
    Case(S, "add.known", ("add", "10.8.1.1"), seed={CONF: conf("10.8.1.1")}),
    # конфига нет — add становится install (exec себя)
    Case(S, "add.no-conf", ("add", "10.9.1.1"), rules=UP),
    Case(S, "remove", ("remove", "10.8.1.1"), seed={CONF: conf("10.8.1.1", "10.9.1.1")}, rules=UP),
    Case(S, "remove.last", ("remove", "10.8.1.1"), seed={CONF: conf("10.8.1.1")}),
    Case(S, "remove.unknown", ("remove", "10.7.7.7"), seed={CONF: conf("10.8.1.1")}),
    Case(S, "status", ("status",), seed={CONF: conf("10.8.1.1", "10.9.1.1")}),
    Case(S, "status.inactive", ("status",), seed={CONF: conf("10.8.1.1")},
         rules=(rule("systemctl is-active --quiet awgbot-dns", rc=3),)),
    Case(S, "bad-addr", ("install", "10.8.1"),),
    Case(S, "usage", ()),
    Case(S, "usage.unknown", ("bogus",)),
    Case(S, "help", ("--help",)),
]
