"""Подставное ядро AWG тестов модуля `iface`: картина интерфейсов в файле состояния подставной
системы и программы, отвечающие по ней (`awg`, `ip`, `awg-quick`, `systemctl`, скрипт
`awg-server-init.sh`). Формы вызова — догадки (их перечень — шапка `_make.py`); сменится форма
вызова у тела — правится обработчик здесь, а не тесты.

Модуль грузится в процессе подставной программы (`python -I`, путь — корень репозитория):
только стандартная библиотека.
"""
from __future__ import annotations

import base64
import json
import os
from typing import Any, Sequence

WORLD = "awg_world.json"
AWG_DIR = "/etc/amnezia/amneziawg"
CORE_STATE = "/var/lib/awg-core"
SERVER_INIT = "awg-server-init.sh"

# ── ключи: настоящая пара X25519 (открытый выводится из закрытого, как у awg pubkey) ──
_P = 2 ** 255 - 19


def _x25519(k: bytes, u: int) -> bytes:
    kb = bytearray(k)
    kb[0] &= 248
    kb[31] &= 127
    kb[31] |= 64
    n = int.from_bytes(bytes(kb), "little")
    x1, x2, z2, x3, z3, swap = u, 1, 0, u, 1, 0
    for t in reversed(range(255)):
        bit = (n >> t) & 1
        swap ^= bit
        if swap:
            x2, x3, z2, z3 = x3, x2, z3, z2
        swap = bit
        a, b = (x2 + z2) % _P, (x2 - z2) % _P
        aa, bb = a * a % _P, b * b % _P
        e = (aa - bb) % _P
        c, d = (x3 + z3) % _P, (x3 - z3) % _P
        da, cb = d * a % _P, c * b % _P
        x3, z3 = (da + cb) ** 2 % _P, x1 * (da - cb) ** 2 % _P
        x2, z2 = aa * bb % _P, e * (aa + 121665 * e) % _P
    if swap:
        x2, z2 = x3, z3
    return (x2 * pow(z2, _P - 2, _P) % _P).to_bytes(32, "little")


def pub_of(priv: str) -> str:
    return base64.b64encode(_x25519(base64.b64decode(priv), 9)).decode()


def priv(n: int) -> str:
    """Закрытый ключ-заглушка, собранный в коде из байта `n` (не настоящий ключ)."""
    return base64.b64encode(bytes([n]) * 32).decode()


def key(n: int) -> str:
    """Открытый ключ пира-заглушки."""
    return pub_of(priv(n))


SERVER_PRIV = priv(0x11)
PSK = priv(0x22)

# ── подставное ядро: картина в файле состояния подставной системы ─────────────


def _wpath(state: Any) -> str:
    return os.path.join(state["state"], WORLD)


def _load(state: Any) -> dict[str, Any]:
    with open(_wpath(state), encoding="utf-8") as f:
        found: dict[str, Any] = json.load(f)
        return found


def _save(state: Any, world: dict[str, Any]) -> None:
    tmp = _wpath(state) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(world, f)
    os.replace(tmp, _wpath(state))


def _real(state: Any, path: str) -> str:
    if os.path.exists(path):
        return path
    return os.path.join(state["root"], path.lstrip("/"))


def _read_arg(state: Any, path: str, stdin: bytes) -> str:
    if path in ("-", "/dev/stdin") or path.startswith("/dev/fd/") or path.startswith("/proc/self/fd/"):
        return stdin.decode("utf-8", "replace")
    with open(_real(state, path), encoding="utf-8") as f:
        return f.read()


QUICK_KEYS = {"address", "dns", "mtu", "table", "preup", "postup", "predown", "postdown", "saveconfig"}


def parse_conf(text: str) -> tuple[dict[str, str], list[dict[str, str]]]:
    """Конфиг по секциям: `[Interface]` — словарь, `[Peer]` — список словарей (ключи — в нижнем
    регистре, строки `Address`/`AllowedIPs` склеиваются запятой). Комментарии пропускаются."""
    iface: dict[str, str] = {}
    peers: list[dict[str, str]] = []
    cur: dict[str, str] | None = None
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.lower() == "[interface]":
            cur = iface
            continue
        if line.lower() == "[peer]":
            cur = {}
            peers.append(cur)
            continue
        if "=" not in line or cur is None:
            continue
        k, v = (s.strip() for s in line.split("=", 1))
        k = k.lower()
        if k in ("address", "allowedips") and k in cur:
            cur[k] = cur[k] + "," + v
        else:
            cur[k] = v
    return iface, peers


def _peer_of(p: dict[str, str], old: dict[str, Any] | None = None) -> dict[str, Any]:
    old = old or {}
    allowed = [a.strip() for a in p.get("allowedips", "").split(",") if a.strip()]
    return {"allowed": allowed, "psk": p.get("presharedkey"), "endpoint": p.get("endpoint", old.get("endpoint")),
            "hs": old.get("hs", 0), "rx": old.get("rx", 0), "tx": old.get("tx", 0),
            "ka": int(p["persistentkeepalive"]) if p.get("persistentkeepalive", "").isdigit() else old.get("ka")}


def _no_dev(name: str) -> tuple[str, str, int]:
    return "", "Unable to access interface: No such device\n", 1


def _dump_iface(name: str, i: dict[str, Any], prefix: bool) -> list[str]:
    head = f"{name}\t" if prefix else ""
    out = [f"{head}{i.get('priv') or '(none)'}\t{pub_of(i['priv']) if i.get('priv') else '(none)'}\t"
           f"{i.get('port') or 0}\toff"]
    for pub, p in i["peers"].items():
        out.append(f"{head}{pub}\t{p.get('psk') or '(none)'}\t{p.get('endpoint') or '(none)'}\t"
                   f"{','.join(p['allowed']) or '(none)'}\t{p.get('hs', 0)}\t{p.get('rx', 0)}\t{p.get('tx', 0)}\t"
                   f"{p.get('ka') or 'off'}")
    return out


def awg(args: Sequence[str], stdin: bytes, state: Any) -> tuple[str, str, int]:
    w = _load(state)
    verb = args[0] if args else "show"
    for f in w.get("fail", []):
        if f["verb"] == verb and (not f.get("iface") or f["iface"] in args):
            return f.get("out", ""), f.get("err", "awg: refused\n"), int(f.get("code", 1))
    ifs: dict[str, Any] = w["ifaces"]
    if verb == "pubkey":
        return pub_of(stdin.decode().strip()) + "\n", "", 0
    if verb in ("genkey", "genpsk"):
        return base64.b64encode(os.urandom(32)).decode() + "\n", "", 0
    if verb == "show":
        rest = list(args[1:])
        if rest == ["interfaces"]:
            return (" ".join(sorted(ifs)) + "\n") if ifs else "", "", 0
        if not rest or rest[0] == "all":
            what = rest[1] if len(rest) > 1 else "dump"
            if what == "latest-handshakes":
                return "".join(f"{n}\t{pub}\t{p.get('hs', 0)}\n" for n in sorted(ifs)
                               for pub, p in ifs[n]["peers"].items()), "", 0
            if what != "dump":
                return "", "awg: unsupported in test kernel\n", 1
            lines = [ln for n in sorted(ifs) for ln in _dump_iface(n, ifs[n], True)]
            return "".join(ln + "\n" for ln in lines), "", 0
        name, what = rest[0], (rest[1] if len(rest) > 1 else "dump")
        if name not in ifs:
            return _no_dev(name)
        i = ifs[name]
        peers = i["peers"]
        if what == "dump":
            return "".join(ln + "\n" for ln in _dump_iface(name, i, False)), "", 0
        table = {
            "latest-handshakes": lambda p: str(p.get("hs", 0)),
            "transfer": lambda p: f"{p.get('rx', 0)}\t{p.get('tx', 0)}",
            "endpoints": lambda p: p.get("endpoint") or "(none)",
            "allowed-ips": lambda p: " ".join(p["allowed"]) or "(none)",
            "persistent-keepalive": lambda p: str(p.get("ka") or "off"),
            "preshared-keys": lambda p: p.get("psk") or "(none)",
        }
        if what == "peers":
            return "".join(p + "\n" for p in peers), "", 0
        if what == "public-key":
            return pub_of(i["priv"]) + "\n", "", 0
        if what == "listen-port":
            return f"{i.get('port') or 0}\n", "", 0
        if what in table:
            return "".join(f"{pub}\t{table[what](p)}\n" for pub, p in peers.items()), "", 0
        return "", "awg: unsupported in test kernel\n", 1
    if verb == "set":
        name = args[1] if len(args) > 1 else ""
        if name not in ifs:
            return _no_dev(name)
        i = ifs[name]
        toks = list(args[2:])
        cur: str | None = None
        while toks:
            t = toks.pop(0)
            if t == "peer":
                cur = toks.pop(0)
                i["peers"].setdefault(cur, {"allowed": [], "psk": None, "endpoint": None, "hs": 0, "rx": 0,
                                            "tx": 0, "ka": None})
            elif t == "remove" and cur:
                i["peers"].pop(cur, None)
                cur = None
            elif t == "allowed-ips" and cur:
                i["peers"][cur]["allowed"] = [a for a in toks.pop(0).split(",") if a]
            elif t == "endpoint" and cur:
                i["peers"][cur]["endpoint"] = toks.pop(0)
            elif t == "preshared-key" and cur:
                i["peers"][cur]["psk"] = _read_arg(state, toks.pop(0), stdin).strip() or None
            elif t == "persistent-keepalive" and cur:
                v = toks.pop(0)
                i["peers"][cur]["ka"] = int(v) if v.isdigit() else None
            elif t == "listen-port":
                i["port"] = int(toks.pop(0))
            elif t == "private-key":
                i["priv"] = _read_arg(state, toks.pop(0), stdin).strip()
            elif t == "fwmark":
                toks.pop(0)
        _save(state, w)
        return "", "", 0
    if verb in ("syncconf", "setconf", "addconf"):
        if len(args) < 3:
            return "", "Usage: awg syncconf <interface> <configuration filename>\n", 1
        name = args[1]
        if name not in ifs:
            return _no_dev(name)
        text = _read_arg(state, args[2], stdin)
        for raw in text.splitlines():
            line = raw.split("#", 1)[0].strip()
            if "=" in line and line.split("=", 1)[0].strip().lower() in QUICK_KEYS:
                return "", f"Line unrecognized: `{line}'\nConfiguration parsing error\n", 1
        head, peers = parse_conf(text)
        i = ifs[name]
        old = i["peers"]
        new = {p["publickey"]: _peer_of(p, old.get(p["publickey"])) for p in peers if p.get("publickey")}
        i["peers"] = {**old, **new} if verb == "addconf" else new
        if head.get("privatekey"):
            i["priv"] = head["privatekey"]
        if head.get("listenport", "").isdigit():
            i["port"] = int(head["listenport"])
        _save(state, w)
        return "", "", 0
    return "", f"Invalid subcommand: `{verb}'\n", 1


def _quick_target(state: Any, arg: str) -> tuple[str, str]:
    if "/" in arg:
        return os.path.basename(arg).rsplit(".conf", 1)[0], _real(state, arg)
    return arg, os.path.join(state["root"], AWG_DIR.lstrip("/"), arg + ".conf")


def awg_quick(args: Sequence[str], stdin: bytes, state: Any) -> tuple[str, str, int]:
    w = _load(state)
    verb = args[0] if args else ""
    for f in w.get("fail", []):
        if f["verb"] == "quick-" + verb:
            return "", f.get("err", "awg-quick: refused\n"), int(f.get("code", 1))
    if verb == "strip":
        name, path = _quick_target(state, args[1])
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        kept = [ln for ln in text.splitlines()
                if not ("=" in ln and ln.split("#", 1)[0].split("=", 1)[0].strip().lower() in QUICK_KEYS)]
        return "\n".join(kept) + "\n", "", 0
    if verb not in ("up", "down") or len(args) < 2:
        return "", "Usage: awg-quick [ up | down | strip ] [ CONFIG_FILE | INTERFACE ]\n", 1
    name, path = _quick_target(state, args[1])
    w.setdefault("quick", []).append([verb, name])
    if verb == "down":
        if name not in w["ifaces"]:
            _save(state, w)
            return "", f"awg-quick: `{name}' is not a WireGuard interface\n", 1
        del w["ifaces"][name]
        _save(state, w)
        return "", "", 0
    if name in w["ifaces"]:
        _save(state, w)
        return "", f"awg-quick: `{name}' already exists\n", 1
    try:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    except OSError:
        _save(state, w)
        return "", f"awg-quick: `{path}' does not exist\n", 1
    head, peers = parse_conf(text)
    w["ifaces"][name] = {
        "priv": head.get("privatekey"), "port": int(head["listenport"]) if head.get("listenport", "").isdigit()
        else None, "addrs": [a.strip() for a in head.get("address", "").split(",") if a.strip()],
        "peers": {p["publickey"]: _peer_of(p) for p in peers if p.get("publickey")},
        "ups": [ln for ln in text.splitlines() if ln.strip().lower().startswith("postup")]}
    _save(state, w)
    return "", "", 0


def _links(w: dict[str, Any]) -> list[tuple[str, list[str]]]:
    found = [(n, list(v)) for n, v in w.get("links", {}).items()]
    found += [(n, list(i.get("addrs", []))) for n, i in sorted(w["ifaces"].items())]
    return found


def ip(args: Sequence[str], stdin: bytes, state: Any) -> tuple[str, str, int]:
    w = _load(state)
    for f in w.get("fail", []):
        if f["verb"] == "ip":
            return "", f.get("err", "ip: refused\n"), int(f.get("code", 1))
    flags = [a for a in args if a.startswith("-")]
    words = [a for a in args if not a.startswith("-")]
    obj = words[0] if words else ""
    verb = words[1] if len(words) > 1 else "show"
    dev = words[words.index("dev") + 1] if "dev" in words and words.index("dev") + 1 < len(words) else None
    if obj in ("a", "addr", "address") and verb in ("add", "replace", "del", "delete"):
        cidr = words[2]
        if dev not in w["ifaces"] and dev not in w.get("links", {}):
            return "", f'Cannot find device "{dev}"\n', 1
        target = w["ifaces"][dev]["addrs"] if dev in w["ifaces"] else w["links"][dev]
        if verb in ("add", "replace"):
            if cidr in target:
                if verb == "add":
                    return "", "RTNETLINK answers: File exists\n", 2
            else:
                target.append(cidr)
        else:
            if cidr not in target:
                return "", "RTNETLINK answers: Cannot assign requested address\n", 2
            target.remove(cidr)
        _save(state, w)
        return "", "", 0
    links = _links(w)
    if dev is None and verb in ("show", "list", "ls") and len(words) > 2:
        dev = words[2]
    if dev is not None:
        links = [(n, a) for n, a in links if n == dev]
        if not links:
            return "", f'Device "{dev}" does not exist.\n', 1
    if obj in ("l", "link"):
        if "-j" in flags or "-json" in flags:
            return json.dumps([{"ifindex": i + 1, "ifname": n} for i, (n, _a) in enumerate(links)]) + "\n", "", 0
        return "".join(f"{i + 1}: {n}: <POINTOPOINT,NOARP,UP,LOWER_UP> mtu 1420 state UNKNOWN\n"
                       for i, (n, _a) in enumerate(links)), "", 0
    if obj not in ("a", "addr", "address"):
        return "", f'Object "{obj}" is unknown, try "ip help".\n', 1
    if "-j" in flags or "-json" in flags:
        return json.dumps([{"ifindex": i + 1, "ifname": n, "addr_info": [
            {"family": "inet", "local": a.split("/")[0], "prefixlen": int(a.split("/")[1])} for a in addrs]}
            for i, (n, addrs) in enumerate(links)]) + "\n", "", 0
    if "-o" in flags or "-oneline" in flags:
        return "".join(f"{i + 1}: {n}    inet {a} scope global {n}\\       valid_lft forever preferred_lft forever\n"
                       for i, (n, addrs) in enumerate(links) for a in addrs), "", 0
    out = []
    for i, (n, addrs) in enumerate(links):
        out.append(f"{i + 1}: {n}: <POINTOPOINT,NOARP,UP,LOWER_UP> mtu 1420 qdisc noqueue state UNKNOWN\n")
        out += [f"    inet {a} scope global {n}\n       valid_lft forever preferred_lft forever\n" for a in addrs]
    return "".join(out), "", 0


def systemctl(args: Sequence[str], stdin: bytes, state: Any) -> tuple[str, str, int]:
    w = _load(state)
    words = [a for a in args if not a.startswith("-")]
    verb = words[0] if words else ""
    units = [u if u.endswith(".service") else u + ".service" for u in words[1:] if "=" not in u]
    for f in w.get("fail", []):
        if f["verb"] == "systemctl-" + verb:
            return "", f.get("err", "Job failed.\n"), int(f.get("code", 1))
    table = w.setdefault("units", {})
    w.setdefault("systemctl", []).append([verb, *units])
    if verb in ("stop", "disable", "enable", "start"):
        for u in units:
            rec = table.setdefault(u, {"active": False, "enabled": False})
            if verb == "stop":
                rec["active"] = False
                name = u[len("awg-quick@"):-len(".service")] if u.startswith("awg-quick@") else None
                if name and rec.get("holds"):
                    w["ifaces"].pop(name, None)
            elif verb == "disable":
                rec["enabled"] = False
            elif verb == "enable":
                rec["enabled"] = True
            else:
                rec["active"] = True
        _save(state, w)
        return "", "", 0
    if verb in ("is-active", "is-enabled"):
        rec = table.get(units[0], {}) if units else {}
        if verb == "is-active":
            return ("active\n", "", 0) if rec.get("active") else ("inactive\n", "", 3)
        return ("enabled\n", "", 0) if rec.get("enabled") else ("disabled\n", "", 1)
    if verb == "show":
        rec = table.get(units[0], {}) if units else {}
        return (f"ActiveState={'active' if rec.get('active') else 'inactive'}\n"
                f"UnitFileState={'enabled' if rec.get('enabled') else 'disabled'}\nResult=success\n"
                f"LoadState={'loaded' if rec else 'not-found'}\n"), "", 0
    _save(state, w)
    return "", "", 0


def server_init_run(args: Sequence[str], stdin: bytes, state: Any) -> tuple[str, str, int]:
    """Скрипт заведения интерфейса сервера: кладёт конфиг в каталог AWG и печатает топологию."""
    w = _load(state)
    env = os.environ
    name = env.get("AWG_IF", "awg0")
    prefix = env.get("SUBNET_PREFIX", "10.8.1")
    port = env.get("LISTEN_PORT") or "41234"
    f = w.get("init_fail")
    if f:
        return "", f"[awg-server:ОШИБКА[{f}]] слова для человека у терминала\n", 1
    path = os.path.join(state["root"], AWG_DIR.lstrip("/"), name + ".conf")
    created = not os.path.exists(path)
    if created:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(f"[Interface]\nPrivateKey = {priv(0x33)}\nAddress = {prefix}.1/24\nListenPort = {port}\n"
                     "Jc = 4\nJmin = 40\nJmax = 70\nS1 = 0\nS2 = 0\nH1 = 1\nH2 = 2\nH3 = 3\nH4 = 4\n")
        os.chmod(path, 0o600)
    else:
        port = parse_conf(open(path, encoding="utf-8").read())[0].get("listenport", port)
    w["ifaces"].setdefault(name, {"priv": priv(0x33), "port": int(port), "addrs": [f"{prefix}.1/24"], "peers": {}})
    _save(state, w)
    return (f"AWG_IF={name}\nCONF={AWG_DIR}/{name}.conf\nLISTEN_PORT={port}\nSUBNET_PREFIX={prefix}\n"
            f"SUBNET_CIDR={prefix}.0/24\nSERVER_ADDR={prefix}.1\nCREATED={1 if created else 0}\n"), "", 0
