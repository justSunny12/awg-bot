"""Зонды кворума службы хоста — те же вызовы программ и те же файлы, что у прежнего
скрипта зондов (`quorum-probe-setup.sh`), по каждому его случаю.

Оракул — эталоны прогонов того скрипта целиком под подставными программами
(`tests/fixtures/quoprobe/<режим>.<случай>.json`: журнал вызовов, дерево файлов под
корнем хоста, код, вывод и ошибки); сняты с настоящего скрипта до переноса и с ним
сверены, пока он был в поставке. Здесь та же операция службы хоста над подставным
хостом (`FakeHost`) с теми же программами (`tests/quokit.py`, поведение —
`tests/shfake.py`) и тем же исходным состоянием случая обязана дать тот же снимок.

Чего в записи службы хоста нет и быть не должно: `id -u` (проверка root — служба
хоста и есть root) и `date +%s` (часы хоста служба хоста читает сама). Базовые утилиты
скрипта (`install`, `cmp`, `rm`, `mkdir`, `chmod`) в эталонах и не писались — их след
в дереве файлов. Эталона «неверный режим» нет: это был разбор аргументов скрипта, у
договора режимов нет. Самопроверка «сокет у хоста» — модуль стенда
(`tests/lab/quoselftest.py`): её запись сверяется с эталоном так же.

Цена ошибки: раскладка файлов или текст таблицы разошлись с прежними — после возврата
на прежнюю версию её скрипт зондов не узнаёт стоящее (порты ответчиков — из `.port`) и
переписывает таблицу не по тем портам; переставленный вызов (адрес до переноса в
пространство, маршрут до подъёма) — зонд не поднимается на живом ядре, а на машине
разработки это видно только здесь.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from awgbot.core.zone.quo.probe import Probes
from tests.corekit import FakeHost
from tests.lab.quoselftest import selftest
from tests.quokit import AWG_BIN, DIR, NSP, TMP, QuoWorld, conf, seeded
from tests.shcases._common import key
from tests.shkit import dumps, rule

pytestmark = pytest.mark.unit

ETALON = Path(__file__).resolve().parents[1] / "fixtures" / "quoprobe"
WALL = 1800000000                                     # часы хоста эталонов
# каталоги, которые обвязка эталонов кладёт под корень хоста до прогона (с каталогами над ними)
HARNESS = ("etc/systemd/system", "etc/dnsmasq.d", "etc/amnezia/amneziawg", "etc/sysctl.d", "run", "var/lib",
           "usr/local/sbin", "root", "opt/awg-bot/install", "proc/sys/net/ipv4", "sys/fs/cgroup", "tmp")
NOT_OURS = ("id -u", "date +%s")
IN = "<T>/in/probe.conf"

# случаи — те же, что у эталонов: операция, окружение вызова, исходные файлы, интерфейсы, правила программ
CASES = {
    "up.new": dict(op="up", env={"QUO_IF": "awgqah"}, seed={IN: conf(extra="MTU = 1380\n")}),
    "up.same": dict(op="up", env={"QUO_IF": "awgqah", "QUO_PORT": "8790"},
                    seed={IN: conf(), f"{DIR}/awgqah.conf": (conf(), 0o600), f"{DIR}/awgqah.port": "8789\n", NSP: ""},
                    links=("awgqah",)),
    "up.syncconf": dict(op="up", env={"QUO_IF": "awgqah"},
                        seed={IN: conf(addr="169.254.88.6/32", tag="b"), f"{DIR}/awgqah.conf": (conf(), 0o600), NSP: ""},
                        links=("awgqah",)),
    "up.syncconf-fails": dict(op="up", env={"QUO_IF": "awgqah"},
                              seed={IN: conf(tag="b"), f"{DIR}/awgqah.conf": (conf(), 0o600), NSP: ""},
                              links=("awgqah",), rules=(rule("awg syncconf *", rc=1),)),
    "up.link-add-fails": dict(op="up", env={"QUO_IF": "awgqah"}, seed={IN: conf()},
                              rules=(rule("ip link add *", rc=2, err="RTNETLINK answers: Operation not supported\n"),)),
    "up.setconf-fails": dict(op="up", env={"QUO_IF": "awgqar"}, seed={IN: conf()},
                             rules=(rule("awg setconf *", rc=1, err="Invalid argument\n"),)),
    "up.refused-hook": dict(op="up", env={"QUO_IF": "awgqah"}, seed={IN: conf(extra="PostUp = id\n")}),
    "up.bad-name": dict(op="up", env={"QUO_IF": "wg0"}, seed={IN: conf()}),
    "down.one-of-two": dict(op="down", arg="awgqah",
                            seed={f"{DIR}/awgqah.conf": (conf(), 0o600), f"{DIR}/awgqah.port": "8789\n",
                                  f"{DIR}/awgqbh.conf": (conf(addr="169.254.89.5/32", resp="169.254.89.1/32", tag="b"),
                                                         0o600),
                                  f"{DIR}/awgqbh.port": "8790\n", NSP: ""},
                            links=("awgqah", "awgqbh")),
    "down.no-ns": dict(op="down", arg="awgqah", seed={f"{DIR}/awgqah.conf": (conf(), 0o600)}),
    "wipe": dict(op="wipe", seed={f"{DIR}/awgqah.conf": (conf(), 0o600), f"{DIR}/awgqah.port": "8789\n",
                                  f"{DIR}/.awgqar.setconf": (conf(), 0o600), NSP: ""},
                 links=("awgqah", "awgqar", "eth0")),
    "status": dict(op="status", seed={f"{DIR}/awgqah.conf": (conf(), 0o600), NSP: ""},
                   links=("awgqah", "awgqar", "eth0"),
                   rules=(rule("awg show awgqah latest-handshakes", out=f"{key('qpuba')}\t1799999880\n"),
                          rule("awg show awgqar latest-handshakes", out=f"{key('qpubr')}\t0\n"))),
    "status.no-ns": dict(op="status"),
    # «сокет у хоста» на модуле ядра: ответчик у хоста, зонд перенесён в пространство
    "selftest": dict(op="selftest", rules=(rule("ping -c1 -W3 10.255.88.1"),
                                           rule("awg show awgquotst latest-handshakes",
                                                out=f"{key('stpub')}\t1799999990\n"))),
}


def _harness() -> dict[str, int]:
    dirs: dict[str, int] = {}
    for d in HARNESS:
        parts = d.split("/")
        for i in range(1, len(parts) + 1):
            dirs["/" + "/".join(parts[:i])] = 0o755
    return dirs


def _run(spec: dict) -> dict:
    """Операция службы хоста над подставным хостом случая — снимок в форме эталона."""
    host = FakeHost()
    for d, m in _harness().items():
        host.dirs.add(d)
        host.dir_modes[d] = m
    on_host = {p: v for p, v in spec.get("seed", {}).items() if not p.startswith("<T>")}
    seeded(host, on_host)
    pre = dict(host.dir_modes)
    seeds = {p: (v if isinstance(v, tuple) else (v, 0o644)) for p, v in on_host.items()}
    world = QuoWorld(host, links=spec.get("links", ()), rules=spec.get("rules", ()))
    env = spec.get("env", {})
    port = int(env.get("QUO_PORT", "8789"))
    probes = Probes(host, "awg-quo", wall=lambda: WALL, fresh=lambda: TMP)
    op = spec["op"]
    if op == "up":
        got = probes.up(DIR, port, env["QUO_IF"], spec["seed"][IN], 60.0)
    elif op == "down":
        got = probes.down(DIR, port, spec["arg"], 60.0)
    elif op == "wipe":
        got = probes.wipe(DIR, 60.0)
    elif op == "status":
        got = probes.status(DIR, 60.0)
    else:
        got = selftest(host)
    tree: dict = {}
    for d in sorted(host.dirs):
        mode = host.dir_modes.get(d, 0o755)
        if pre.get(d) != mode:
            tree[f"<R>{d}/"] = {"mode": f"{mode:04o}"}
    for path in sorted(host.files):
        if path == AWG_BIN:
            continue
        f = host.files[path]
        text = f.data.decode("utf-8")
        if seeds.get(path) == (text, f.mode):
            tree[f"<R>{path}"] = {"mode": f"{f.mode:04o}", "text": "seed"}
        else:
            tree[f"<R>{path}"] = {"mode": f"{f.mode:04o}", "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                                  "text": text.split("\n")}
    snap = {"rc": got.code, "stdout": got.out.split("\n"), "stderr": got.err.split("\n"), "calls": world.calls,
            "tree": tree, "gone": sorted(f"<R>{p}" for p in seeds if p not in host.files)}
    return json.loads(dumps(snap))


def _etalon(name: str) -> dict:
    want = json.loads((ETALON / f"{name}.json").read_text(encoding="utf-8"))
    want["calls"] = [c for c in want["calls"] if c["cmd"] not in NOT_OURS]
    return {k: want[k] for k in ("rc", "stdout", "stderr", "calls", "tree", "gone")}


@pytest.mark.parametrize("name", sorted(CASES))
def test_the_host_service_does_what_the_probe_script_did(name):
    want, got = _etalon(name), _run(CASES[name])
    for part in ("calls", "tree", "gone", "rc", "stdout", "stderr"):
        assert got[part] == want[part], f"{name}: {part} разошлось с эталоном\nэталон: {want[part]}\nслужба хоста: {got[part]}"


def test_every_etalon_has_its_case():
    """Эталон без случая — непроверенный оракул, случай без эталона — сверка ни с чем."""
    have = {p.stem for p in ETALON.glob("*.json")}
    assert have == set(CASES), sorted(have ^ set(CASES))
