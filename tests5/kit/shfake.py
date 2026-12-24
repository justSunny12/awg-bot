"""Подставная программа для прогонов скриптов поставки обвязкой tests5/kit/shkit.py.

Запускается как `python -I -S shfake.py <путь вызова> <аргументы…>`: имя программы —
последняя часть пути вызова. Каталог прогона — переменная SHK (журнал, правила,
состояние), временный корень хоста — SHK_ROOT; оба пути в записи журнала заменены
метками `<T>` и `<R>`.

Поведение — по порядку:
1. правило случая (`rules.json`): первое, чей образец (`fnmatch` по строке вызова
   с метками путей) подошёл, — код, вывод, ошибки; `times` — сколько раз оно
   действует, дальше правило молчит;
2. встроенная модель программы (ниже, `BUILTIN`): ключи и случайные числа — из
   счётчика, время — постоянное, интерфейсы — множеством имён в состоянии;
3. прочее — код 0 без вывода.

Сетевые утилиты (`NET`) без своего правила не исполняются: вызов пишется в
`net-unfaked`, обвязка роняет тест. Больше `CALLS_MAX` вызовов за прогон —
отказ с отметкой (скрипт ушёл в бесконечный цикл).
"""
from __future__ import annotations

import fcntl
import fnmatch
import json
import os
import sys
import time

# `hashlib` и `subprocess` — по месту: они нужны редким вызовам (отметка конфига `awg-quick`, `awg pubkey` не своего
# ключа, обёртки `timeout` и `ip netns exec`), а программа запускается на каждый вызов подставной — импорт на
# каждый запуск стоил трети его цены

EPOCH = 1800000000                    # постоянные часы хоста: 15.01.2027 08:00 UTC
CALLS_MAX = 3000
NET = {"curl", "wget", "dig", "nc", "ping", "host", "nslookup", "drill", "telnet"}
CONF_DIR = "/etc/amnezia/amneziawg"   # каталог конфигов awg-quick по умолчанию


class Ctx:
    def __init__(self) -> None:
        self.shk = os.environ["SHK"]
        self.root = os.environ["SHK_ROOT"]
        self.tdir = os.path.dirname(self.shk)

    def norm(self, s: str) -> str:
        return s.replace(self.root, "<R>").replace(self.tdir, "<T>")

    def host(self, p: str) -> str:
        """Путь хоста (абсолютный, как в скрипте до подмены корня) — под корнем."""
        return p if p.startswith(self.root) else self.root + p


def _locked(ctx: Ctx):
    f = open(os.path.join(ctx.shk, "lock"), "a+")
    fcntl.flock(f, fcntl.LOCK_EX)
    return f


def _state_load(ctx: Ctx) -> dict:
    with open(os.path.join(ctx.shk, "state.json"), encoding="utf-8") as f:
        return json.load(f)


def _state_save(ctx: Ctx, st: dict) -> None:
    p = os.path.join(ctx.shk, "state.json")
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, sort_keys=True)
    os.replace(p + ".tmp", p)


def _text(path: str) -> str | None:
    try:
        with open(path, "rb") as f:
            raw = f.read(65536)
        return raw.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _sha(ctx: Ctx, path: str) -> str:
    t = _text(path)
    if t is None:
        return "absent"
    import hashlib
    return hashlib.sha256(ctx.norm(t).encode("utf-8")).hexdigest()[:16]


# ── встроенные модели ────────────────────────────────────────────────────────

def _key(kind: str, n: int) -> str:
    """Заглушка ключа AWG: 43 знака base64 и «=», словом DUMMY."""
    body = f"DUMMY{kind}{n:04d}"
    return body + "A" * (43 - len(body)) + "="


def b_id(ctx, st, args, stdin):
    if args[:1] in (["-u"], ["-g"], ["-ru"], ["-rg"]):
        return 0, "0\n", ""
    if args[:1] in (["-un"], ["-nu"], ["-gn"], ["-ng"]):
        return 0, "root\n", ""
    return 0, "uid=0(root) gid=0(root) groups=0(root)\n", ""


def b_date(ctx, st, args, stdin):
    t = EPOCH
    fmt = "%a %b %e %H:%M:%S UTC %Y"
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("-u", "--utc", "-R"):
            pass
        elif a == "-d" and i + 1 < len(args):
            i += 1
            v = args[i]
            if not v.startswith("@") or not v[1:].isdigit():
                return 1, "", f"date: invalid date '{v}'\n"
            t = int(v[1:])
        elif a.startswith("--date="):
            v = a[7:]
            if not v.startswith("@") or not v[1:].isdigit():
                return 1, "", f"date: invalid date '{v}'\n"
            t = int(v[1:])
        elif a.startswith("+"):
            fmt = a[1:]
        else:
            return 1, "", f"date: extra operand '{a}'\n"
        i += 1
    fmt = fmt.replace("%s", str(t)).replace("%N", "000000000").replace("%z", "+0000")
    return 0, time.strftime(fmt, time.gmtime(t)) + "\n", ""


def b_sleep(ctx, st, args, stdin):
    return 0, "", ""


def b_mktemp(ctx, st, args, stdin):
    is_dir = False
    base = None
    tmpl = None
    i = 0
    while i < len(args):
        a = args[i]
        if a == "-d":
            is_dir = True
        elif a in ("-q", "-u"):
            pass
        elif a == "-p" and i + 1 < len(args):
            i += 1
            base = args[i]
        elif a == "-t":
            base = base or os.environ.get("TMPDIR", "/tmp")
        elif a.startswith("-"):
            return 1, "", f"mktemp: invalid option -- '{a}'\n"
        else:
            tmpl = a
        i += 1
    if tmpl is None:
        tmpl = "tmp.XXXXXXXXXX"
        base = base or os.environ.get("TMPDIR", "/tmp")
    if base and not tmpl.startswith("/"):
        tmpl = os.path.join(base, tmpl)
    stem = tmpl.rstrip("X")
    width = len(tmpl) - len(stem)
    if width < 3:
        return 1, "", f"mktemp: too few X's in template '{tmpl}'\n"
    st["mktemp"] = st.get("mktemp", 0) + 1
    path = stem + f"{st['mktemp']:0{width}d}"
    try:
        if is_dir:
            os.mkdir(path, 0o700)
        else:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
    except OSError as e:
        return 1, "", f"mktemp: failed to create file via template '{tmpl}': {e.strerror}\n"
    return 0, path + "\n", ""


def b_od(ctx, st, args, stdin):
    # линейный конгруэнтный ряд вместо /dev/urandom: числа разные, прогон повторим
    st["od"] = st.get("od", 0) + 1
    v = (1103515245 * st["od"] + 12345) % (2 ** 32)
    return 0, f"{v:>11}\n", ""


def _links(st) -> dict:
    return st.setdefault("links", {})


def b_awg(ctx, st, args, stdin):
    sub = args[0] if args else ""
    if sub == "genkey":
        st["genkey"] = st.get("genkey", 0) + 1
        return 0, _key("key", st["genkey"]) + "\n", ""
    if sub == "genpsk":
        st["genpsk"] = st.get("genpsk", 0) + 1
        return 0, _key("psk", st["genpsk"]) + "\n", ""
    if sub == "pubkey":
        priv = (stdin or "").strip()
        if priv.startswith("DUMMYkey"):
            return 0, ("DUMMYpub" + priv[8:]) + "\n", ""
        import hashlib
        h = hashlib.sha256(priv.encode("utf-8")).hexdigest()
        body = "DUMMYpub" + "".join(c for c in h if c.isalnum())
        return 0, body[:43] + "=\n", ""
    if sub == "--version":
        return 0, "amneziawg-tools v3.0.0 - https://amnezia.org\n", ""
    if sub == "show" and args[1:2] == ["interfaces"]:
        names = sorted(n for n, t in _links(st).items() if t == "awg")
        return 0, (" ".join(names) + "\n") if names else "", ""
    if sub in ("setconf", "syncconf", "addconf", "set", "show") and len(args) > 1:
        if args[1] not in _links(st) and sub != "show":
            return 1, "", "Unable to modify interface: No such device\n"
        if sub == "show" and args[1] not in _links(st) and args[1] != "all":
            return 1, "", "Unable to access interface: No such device\n"
    return 0, "", ""


def _conf_of(ctx: Ctx, x: str) -> str:
    return x if "/" in x else ctx.host(f"{CONF_DIR}/{x}.conf")


def _if_of(x: str) -> str:
    b = os.path.basename(x)
    return b[:-5] if b.endswith(".conf") else b


def b_awg_quick(ctx, st, args, stdin):
    sub = args[0] if args else ""
    x = args[1] if len(args) > 1 else ""
    links = _links(st)
    if sub == "strip":
        t = _text(_conf_of(ctx, x))
        if t is None:
            return 1, "", f"awg-quick: `{x}' does not exist\n"
        drop = ("address", "dns", "mtu", "table", "preup", "postup", "predown", "postdown", "saveconfig")
        out = [ln for ln in t.splitlines()
               if ln.split("=", 1)[0].strip().lower() not in drop]
        return 0, "\n".join(out) + "\n", ""
    name = _if_of(x)
    if sub == "up":
        if _text(_conf_of(ctx, x)) is None:
            return 1, "", f"awg-quick: `{x}' does not exist\n"
        if name in links:
            return 1, "", f"awg-quick: `{name}' already exists\n"
        links[name] = "awg"
        return 0, "", ""
    if sub == "down":
        if name not in links:
            return 1, "", f"awg-quick: `{name}' is not a WireGuard interface\n"
        del links[name]
        return 0, "", ""
    return 0, "", ""


def _ip_list(links: dict) -> str:
    return "".join(f"{i}: {n}: <POINTOPOINT,NOARP,UP,LOWER_UP> mtu 1420\n"
                   for i, n in enumerate(sorted(links), start=1))


def b_ip(ctx, st, args, stdin):
    links = _links(st)
    a = [x for x in args if x not in ("-4", "-o", "-br", "-d")]
    if a[:2] == ["netns", "add"] and len(a) > 2:
        p = ctx.host(f"/run/netns/{a[2]}")
        if os.path.exists(p):
            return 1, "", f'Cannot create namespace file "/run/netns/{a[2]}": File exists\n'
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w").close()
        return 0, "", ""
    if a[:2] in (["netns", "del"], ["netns", "delete"]) and len(a) > 2:
        p = ctx.host(f"/run/netns/{a[2]}")
        if not os.path.exists(p):
            return 1, "", f'Cannot remove namespace file "/run/netns/{a[2]}": No such file or directory\n'
        os.remove(p)
        return 0, "", ""
    if a[:1] == ["link"] or a[:1] == ["l"]:
        rest = a[1:]
        verb = rest[0] if rest else "show"
        if verb in ("show", "list", "ls"):
            names = [x for x in rest[1:] if x != "dev"]
            if not names:
                return 0, _ip_list(links), ""
            n = names[0]
            if n not in links:
                return 1, "", f'Device "{n}" does not exist.\n'
            return 0, f"1: {n}: <POINTOPOINT,NOARP,UP,LOWER_UP> mtu 1420\n", ""
        if verb == "add" and len(rest) > 1:
            n = rest[1]
            if n in links:
                return 2, "", "RTNETLINK answers: File exists\n"
            t = rest[rest.index("type") + 1] if "type" in rest and rest.index("type") + 1 < len(rest) else ""
            links[n] = "awg" if t == "amneziawg" else t or "eth"
            if "peer" in rest and "name" in rest[rest.index("peer"):]:
                tail = rest[rest.index("peer"):]
                if tail.index("name") + 1 < len(tail):
                    links[tail[tail.index("name") + 1]] = links[n]
            return 0, "", ""
        if verb in ("del", "delete") and len(rest) > 1:
            n = [x for x in rest[1:] if x != "dev"][0]
            if n not in links:
                return 1, "", "Cannot find device \"%s\"\n" % n
            del links[n]
            return 0, "", ""
        if verb == "set" and len(rest) > 1:
            names = [x for x in rest[1:] if x != "dev"]
            n = names[0]
            if n not in links:
                return 1, "", "Cannot find device \"%s\"\n" % n
            if "name" in names and names.index("name") + 1 < len(names):
                new = names[names.index("name") + 1]
                links[new] = links.pop(n)
            return 0, "", ""
    return 0, "", ""


BUILTIN_CHAINS = {"INPUT", "FORWARD", "OUTPUT", "PREROUTING", "POSTROUTING"}


def b_iptables(ctx, st, args, stdin):
    if "-C" in args:
        return 1, "", "iptables: Bad rule (does a matching rule exist in that chain?).\n"
    if "-S" in args:
        i = args.index("-S")
        if i + 1 < len(args) and not args[i + 1].startswith("-") and args[i + 1] not in BUILTIN_CHAINS:
            return 1, "", "iptables: No chain/target/match by that name.\n"
    return 0, "", ""


def b_nft(ctx, st, args, stdin):
    a = [x for x in args if x not in ("-j", "-a", "-n", "-s", "-c")]
    if a[:1] == ["list"]:
        return 1, "", "Error: No such file or directory\n"
    return 0, "", ""


def b_getent(ctx, st, args, stdin):
    return 2, "", ""


BUILTIN = {"id": b_id, "date": b_date, "sleep": b_sleep, "mktemp": b_mktemp, "od": b_od,
           "awg": b_awg, "awg-quick": b_awg_quick, "ip": b_ip, "iptables": b_iptables,
           "ip6tables": b_iptables, "nft": b_nft, "getent": b_getent}


def wants_stdin(prog: str, args: list[str]) -> bool:
    """Программы, чей ввод несёт данные (правила, ключ), а не наследуется зря: в
    цикле `while read … done < файл` подмена, читающая stdin, съела бы ввод цикла."""
    if prog == "nft":
        return any(args[i] == "-f" and i + 1 < len(args) and args[i + 1] in ("-", "/dev/stdin")
                   for i in range(len(args)))
    if prog == "awg":
        return args[:1] == ["pubkey"] or "/dev/stdin" in args
    if prog in ("iptables-restore", "ip6tables-restore"):
        return True
    if prog == "ip":
        return "-batch" in args and "-" in args
    return False


def file_args(ctx: Ctx, prog: str, args: list[str]) -> dict:
    """Содержимое файлов, которые программа читает как данные: правила nft -f
    <файл>, конфиги awg setconf/syncconf — временные, после прогона их уже нет."""
    paths: list[str] = []
    if prog == "nft":
        paths = [args[i + 1] for i in range(len(args) - 1) if args[i] == "-f" and args[i + 1] not in ("-", "/dev/stdin")]
    elif prog == "awg" and args[:1] and args[0] in ("setconf", "syncconf", "addconf") and len(args) > 2:
        paths = [args[2]]
    elif prog in ("iptables-restore", "ip6tables-restore"):
        paths = [a for a in args if a.startswith("/")]
    out = {}
    for p in paths:
        t = _text(p)
        out[ctx.norm(p)] = ctx.norm(t) if t is not None else None
    return out


def main() -> int:
    ctx = Ctx()
    prog = os.path.basename(sys.argv[1])
    args = sys.argv[2:]
    line = ctx.norm(" ".join([prog] + args))
    stdin = None
    if wants_stdin(prog, args):
        stdin = sys.stdin.buffer.read().decode("utf-8", "replace")

    # обёртки: исполняют остаток командой из PATH (запись — до вложенной)
    inner = None
    if prog == "ip" and args[:2] == ["netns", "exec"] and len(args) > 3:
        inner = args[3:]
    elif prog == "timeout":
        rest = list(args)
        while rest and rest[0].startswith("-"):
            rest = rest[2:] if rest[0] in ("-s", "-k", "--signal", "--kill-after") else rest[1:]
        inner = rest[1:]

    lk = _locked(ctx)
    try:
        st = _state_load(ctx)
        st["calls"] = st.get("calls", 0) + 1
        if st["calls"] > CALLS_MAX:
            _state_save(ctx, st)
            open(os.path.join(ctx.shk, "calls-over"), "a").close()
            return 99
        rec: dict = {"argv": [ctx.norm(x) for x in [prog] + args]}
        if inner is not None:
            rec["rc"] = None
            with open(os.path.join(ctx.shk, "calls.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            _state_save(ctx, st)
        else:
            rc, out, err = 0, "", ""
            with open(os.path.join(ctx.shk, "rules.json"), encoding="utf-8") as f:
                rules = json.load(f)
            used = st.setdefault("used", {})
            hit = None
            for i, r in enumerate(rules):
                if not fnmatch.fnmatchcase(line, r["m"]):
                    continue
                if "times" in r and used.get(str(i), 0) >= r["times"]:
                    continue
                hit = r
                used[str(i)] = used.get(str(i), 0) + 1
                break
            if hit is not None:
                rc, out, err = hit.get("rc", 0), hit.get("out", ""), hit.get("err", "")
                if hit.get("stdin") and stdin is None:
                    stdin = sys.stdin.buffer.read().decode("utf-8", "replace")
                out = out.replace("<R>", ctx.root).replace("<T>", ctx.tdir)
            elif prog in NET:
                open(os.path.join(ctx.shk, "net-unfaked"), "a").write(line + "\n")
                rc, err = 1, f"{prog}: сеть в прогоне скрипта закрыта\n"
            elif prog in BUILTIN:
                rc, out, err = BUILTIN[prog](ctx, st, args, stdin)
            if stdin is not None:
                rec["stdin"] = ctx.norm(stdin).split("\n")
            files = file_args(ctx, prog, args)
            if files:
                rec["files"] = {p: (t.split("\n") if t is not None else None) for p, t in files.items()}
            if prog == "awg-quick" and len(args) > 1 and args[0] in ("up", "down"):
                rec["conf"] = _sha(ctx, _conf_of(ctx, args[1]))
            rec["rc"] = rc
            with open(os.path.join(ctx.shk, "calls.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            _state_save(ctx, st)
    finally:
        lk.close()

    if inner is not None:
        if not inner:
            return 0
        import subprocess
        return subprocess.run(inner, env=os.environ).returncode
    sys.stdout.write(out)
    sys.stderr.write(err)
    return rc


if __name__ == "__main__":
    sys.exit(main())
