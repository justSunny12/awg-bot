"""Эталоны вызовов скриптов поставки: настоящий скрипт целиком, подставные программы,
снимок прогона — журнал вызовов, дерево файлов под временным корнем, код и вывод.

Прогон случая (`run_case`):
- **корень хоста** — `<T>/fs`. Копия скрипта лежит там, откуда её зовёт служба хоста
  (`<R>/opt/awg-bot/install/`; помощники локальной сети — в `<R>/usr/local/sbin/`), или,
  по полю случая `place`, там, откуда её зовёт юнит на загрузке (`<R>/usr/local/sbin/`:
  спутники — в каталоге поставки, `sbin`; или их нет вовсе, `sbin-alone`), зашитые
  в тексте пути хоста (`/etc`, `/var`, `/run`, `/root`, `/opt`, `/proc`, `/sys`,
  `/usr/local`, `/usr/sbin`) в копии уведены под корень (`rewrite`). Других правок
  текста нет, кроме одной: у bash-скриптов проверка root `${EUID:-$(id -u)}` читает
  `id -u` (EUID bash берёт у процесса, а не из окружения);
- **PATH** — только два каталога прогона: подставные программы (`FAKES`, тела —
  `tests5/kit/shfake.py`) и ссылки на базовые утилиты (`UTILS`: текст, файлы, оболочки).
  Системных программ нет вовсе; сетевые утилиты без правила случая роняют тест;
- **поведение подмен** — правила случая (образец по строке вызова) поверх встроенных
  моделей `shfake.py`; интерфейсы — множеством имён (`links`), его меняют `ip link`,
  `awg-quick up/down`;
- **журнал** видит только подмены: базовые утилиты (`cp`, `install`, `rm`, `sed` …) в нём
  не пишутся — их след в дереве файлов и в строках `$ …` вывода. Программа, которой нет
  ни среди подмен, ни среди утилит, роняет прогон (`not found` в stderr), если скрипт
  не увёл stderr в /dev/null.

Нормализация снимка:
- пути: корень → `<R>`, каталог прогона → `<T>` (и в реальной, и в исходной форме
  пути — на macOS временный каталог живёт за ссылкой `/private`);
- время — постоянное (`date` подмены: 1800000000), ключи и пароли — заглушки DUMMY из
  счётчика (`awg genkey/genpsk/pubkey`), «случайные» числа обфускации — ряд счётчика
  (`od`), временные файлы — по порядку (`mktemp`: шаблон с номером вызова);
- pid в имени временного интерфейса зондов (`awgq$$`) → `awgq<PID>`;
- вызовы программ, которые скрипт запускает параллельно (`Case.unordered`, `xargs -P`), —
  в каждой подряд идущей пачке по строке вызова;
- удалённые прогоном исходные файлы — перечнем `gone`;
- дерево — по пути, у файла режим и sha256 нормализованного текста (у меток — без
  sha256: правка самого скрипта не должна задевать каждый эталон); текст строками —
  если файл не длиннее `TEXT_MAX` строк; копия самого скрипта — меткой `= script`,
  помощник, записанный генератором шлюза, — меткой `= heredoc <метка>`;
  файл, оставшийся каким его положил случай, — меткой `seed`;
- заглушки ключей (44 знака) — короткой меткой `<DUMMY-метка>` (добивка «A» и «=» сняты):
  в дереве репозитория строке вида ключа не место;
- текст — списком строк (`split("\n")`: последний пустой элемент = перевод строки
  в конце), JSON — с отступом 1, ключи в порядке построения.

Эталон — `tests5/fixtures/shsnap/<скрипт>/<режим>.<случай>.json`; переснять —
`python -m tests5.scripts.links.test_shsnap [имя скрипта…]`.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from tests5.kit.shell import SH as _KIT_SH
from tests5.kit.shell import fake_cmd

ROOT = Path(__file__).resolve().parents[2]
INSTALL = ROOT / "install"
SNAP = ROOT / "tests5" / "fixtures" / "shsnap"
SHFAKE = Path(__file__).resolve().parent / "shfake.py"
TEXT_MAX = 400

FAKES = ("ip", "awg", "awg-quick", "nft", "iptables", "ip6tables", "iptables-restore", "systemctl",
         "sysctl", "modprobe", "dnsmasq", "apt-get", "apt-mark", "dpkg", "dpkg-query", "id", "flock", "od", "date", "sleep",
         "mktemp", "ss", "journalctl", "networkctl", "getent", "timeout", "logger", "chown",
         "avahi-browse", "systemd-run", "systemd-cat",
         # сетевые: без правила случая — отказ и провал теста
         "curl", "wget", "dig", "nc", "ping", "host", "nslookup")
UTILS = ("cat", "cp", "mv", "rm", "mkdir", "rmdir", "chmod", "ln", "ls", "grep", "awk", "tr", "cut",
         "sort", "uniq", "head", "tail", "wc", "basename", "dirname", "cmp", "tee", "touch", "env",
         "install", "readlink", "expr", "xargs", "paste", "printf", "test", "[", "true", "false",
         "base64", "find", "diff", "comm", "fold", "seq", "stat", "realpath", "bash")
HELPERS = (("LAN_LISTS", "LISTSEOF"), ("LAN_DOMAIN", "DOMEOF"), ("LAN_SERVICES", "SVCEOF"))
# Файлы поставки, которые скрипт читает или зовёт рядом с собой (каталог поставки): кладутся с ним той же
# правкой путей, в дерево снимка не попадают, пока прогон их не тронул.
COMPANIONS = {"awg-resolver-setup.sh": ("lib/dnsport.sh",),
              "routing-host-setup.sh": ("awg-resolver-setup.sh", "lib/dnsport.sh")}
SYS_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
# пути хоста, зашитые в текст скрипта: начало абсолютного пути, не часть слова
_HOST_PATH = re.compile(r"(?<![A-Za-z0-9_.$}/])/(etc|var|run|root|opt|proc|sys|usr/local|usr/sbin)(?=[/\s\"'}:;)|]|$)")
SH = _KIT_SH if _KIT_SH != "sh" else "/bin/sh"     # dash — правило выбора в tests5.kit.shell


class ShkitError(AssertionError):
    """Прогон не годится в эталон: сеть без подмены, программа не найдена, цикл."""


def rule(m: str, rc: int = 0, out: str = "", err: str = "", times: int | None = None,
         stdin: bool = False) -> dict:
    """Правило подмены: образец `fnmatch` по строке вызова (пути — метками `<R>`, `<T>`)."""
    r: dict = {"m": m, "rc": rc}
    if out:
        r["out"] = out
    if err:
        r["err"] = err
    if times is not None:
        r["times"] = times
    if stdin:
        r["stdin"] = True
    return r


@dataclass(frozen=True)
class Case:
    """Случай: скрипт, аргументы, окружение, исходные файлы и поведение подмен.

    `seed` — путь → текст или (текст, режим): абсолютный путь — под корнем хоста,
    `<T>/…` — в каталоге прогона (вход вызывающего, например временный конфиг службы
    хоста). `links` — интерфейсы, что уже стоят (имя или имя=вид). `absent` —
    подмены, которых в PATH нет (программа не установлена)."""
    script: str
    name: str
    argv: tuple[str, ...] = ()
    env: dict = field(default_factory=dict)
    seed: dict = field(default_factory=dict)
    links: tuple[str, ...] = ()
    rules: tuple[dict, ...] = ()
    absent: tuple[str, ...] = ()
    helper: str = ""                # помощник из routing-gw-setup.sh: переменная и метка heredoc
    pre: tuple[tuple[str, ...], ...] = ()   # прогоны того же скрипта до снимка: готовят состояние
    unordered: tuple[str, ...] = ()         # программы, которые скрипт зовёт параллельно (xargs -P)
    # где лежит копия: install — каталог поставки, спутники рядом (так зовёт служба хоста); sbin — копия в
    # /usr/local/sbin, спутники в каталоге поставки (так зовёт юнит на загрузке); sbin-alone — то же без спутников
    place: str = "install"

    @property
    def stem(self) -> str:
        return Path(self.script).stem

    @property
    def path(self) -> Path:
        return SNAP / self.stem / f"{self.name}.json"


def rewrite(text: str, root: Path) -> str:
    out = _HOST_PATH.sub(lambda m: f"{root}/{m.group(1)}", text)
    return out.replace('"${EUID:-$(id -u)}"', '"$(id -u)"')


def helper_text(var: str, tag: str, root: Path) -> str:
    """Помощник локальной сети — тело heredoc `cat > "$VAR.new" <<'TAG'` из
    routing-gw-setup.sh (так его кладёт сам генератор шлюза), с теми же путями под корнем."""
    src = rewrite((INSTALL / "routing-gw-setup.sh").read_text(encoding="utf-8"), root)
    return src.split(f'cat > "${var}.new" <<\'{tag}\'\n', 1)[1].split(f"\n{tag}\n", 1)[0] + "\n"


def _interp(text: str) -> list[str]:
    first = text.split("\n", 1)[0]
    if "bash" in first:
        return [shutil.which("bash", path=SYS_PATH) or "/bin/bash"]
    return [SH]


def _put(path: Path, val) -> None:
    text, mode = (val if isinstance(val, tuple) else (val, 0o644))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)


class Run:
    """Каталог прогона: корень хоста, подмены, утилиты, состояние."""

    def __init__(self, tmp: Path):
        self.t = Path(os.path.realpath(tmp))
        self.alias = str(tmp)
        self.r = self.t / "fs"
        self.shk = self.t / "shk"
        self.fake = self.t / "fake"
        self.util = self.t / "util"
        for d in ("etc/systemd/system", "etc/dnsmasq.d", "etc/amnezia/amneziawg", "etc/sysctl.d",
                  "run", "var/lib", "usr/local/sbin", "root", "opt/awg-bot/install",
                  "proc/sys/net/ipv4", "sys/fs/cgroup", "tmp"):
            (self.r / d).mkdir(parents=True, exist_ok=True)
        for d in (self.shk, self.fake, self.util, self.t / "in"):
            d.mkdir(parents=True, exist_ok=True)

    def sub(self, s: str) -> str:
        return s.replace("<R>", str(self.r)).replace("<T>", str(self.t))

    def norm(self, s: str) -> str:
        for real, alias in ((str(self.r), "<R>"), (str(self.t), "<T>")):
            s = s.replace(real, alias)
        if self.alias != str(self.t):
            s = s.replace(self.alias + "/fs", "<R>").replace(self.alias, "<T>")
        # подмены — ссылки на один общий файл вне прогона: `readlink -f` подмены даёт его путь, разный на машинах
        runner = getattr(self, "runner", "")
        return s.replace(runner, "<FAKE-RUN>") if runner else s

    def tools(self, absent: tuple[str, ...]) -> None:
        body = f'exec "{sys.executable}" -I -S "{SHFAKE}" "$0" "$@"\n'
        for name in FAKES:
            if name not in absent:
                fake_cmd(self.fake / name, body)
                self.runner = os.path.realpath(self.fake / name)
        for name in UTILS:
            real = shutil.which(name, path=SYS_PATH)
            if real:
                (self.util / name).symlink_to(real)
        (self.util / "sh").symlink_to(SH)
        real_sed = shutil.which("sed", path=SYS_PATH)
        # sed -i по-GNU и на macOS: BSD sed берёт первое слово после -i суффиксом копии
        fake_cmd(self.util / "sed",
                 f'if "{real_sed}" --version >/dev/null 2>&1; then exec "{real_sed}" "$@"; fi\n'
                 f'if [ "$1" = "-i" ]; then shift; exec "{real_sed}" -i "" "$@"; fi\n'
                 f'exec "{real_sed}" "$@"\n')


def _lines(s: str) -> list[str]:
    return s.split("\n")


def _dirs(root: Path) -> dict[Path, int]:
    return {Path(dp): Path(dp).stat().st_mode & 0o7777 for dp, _, _ in os.walk(root)}


def _tree(run: Run, seeds: dict[Path, tuple[str, int]], script_text: str, target: Path,
          pre: dict[Path, int], known: dict[str, str], beside: dict[Path, str] | None = None) -> dict:
    """Дерево под корнем после прогона: каталоги — новые или со сменённым режимом
    (заготовку и каталоги исходных файлов кладёт обвязка), файлы — все, кроме самой
    копии скрипта и файлов поставки рядом с ней (`beside`), пока они не тронуты."""
    out: dict = {}
    for dirpath, dirnames, filenames in os.walk(run.r):
        dirnames.sort()
        d = Path(dirpath)
        dmode = d.stat().st_mode & 0o7777
        if pre.get(d) != dmode:
            out[run.norm(str(d)) + "/"] = {"mode": f"{dmode:04o}"}
        for fn in sorted(filenames):
            p = d / fn
            if p == target and p.read_text(encoding="utf-8", errors="replace") == script_text \
                    and p.stat().st_mode & 0o7777 == 0o755:
                continue
            if beside and p in beside and p.read_text(encoding="utf-8", errors="replace") == beside[p]:
                continue
            st = p.lstat()
            key = run.norm(str(p))
            if p.is_symlink():
                out[key] = {"link": run.norm(os.readlink(p))}
                continue
            mode = f"{st.st_mode & 0o7777:04o}"
            raw = p.read_bytes()
            try:
                text = run.norm(raw.decode("utf-8"))
            except UnicodeDecodeError:
                out[key] = {"mode": mode, "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}
                continue
            seeded = seeds.get(p)
            if raw.decode("utf-8") in known:              # метка вместо текста: копия входа
                out[key] = {"mode": mode, "text": known[raw.decode("utf-8")]}
                continue
            if seeded is not None and seeded == (raw.decode("utf-8"), st.st_mode & 0o7777):
                out[key] = {"mode": mode, "text": "seed"}
                continue
            ent: dict = {"mode": mode, "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}
            if text.count("\n") <= TEXT_MAX:
                ent["text"] = _lines(text)
            else:
                ent["lines"] = text.count("\n")
            out[key] = ent
    return out


def _order(calls: list[dict], progs: tuple[str, ...]) -> list[dict]:
    """Подряд идущие вызовы программ, которые скрипт запускает параллельно, — по
    строке вызова: их взаимный порядок решает планировщик, а не скрипт."""
    if not progs:
        return calls
    out: list[dict] = []
    run: list[dict] = []
    for c in calls + [{"cmd": ""}]:
        if c["cmd"].split(" ", 1)[0] in progs:
            run.append(c)
            continue
        out.extend(sorted(run, key=lambda x: x["cmd"]))
        run = []
        out.append(c)
    return out[:-1]


def run_case(case: Case, tmp: Path) -> dict:
    """Прогон случая в каталоге `tmp` — снимок (словарь, ещё не текст)."""
    run = Run(tmp)
    if case.helper:
        var, tag = case.helper.split(":")
        text = helper_text(var, tag, run.r)
        target = run.r / "usr/local/sbin" / case.script
    else:
        if case.place not in ("install", "sbin", "sbin-alone"):
            raise ShkitError(f"{case.script} {case.name}: место копии {case.place!r} — install | sbin | sbin-alone")
        text = rewrite((INSTALL / case.script).read_text(encoding="utf-8"), run.r)
        target = run.r / ("opt/awg-bot/install" if case.place == "install" else "usr/local/sbin") / case.script
    allow = INSTALL / "gw-wg-allow.list"
    _put(target, (text, 0o755))
    beside: dict[Path, str] = {}
    home = run.r / "opt/awg-bot/install"       # спутники — всегда в каталоге поставки
    for rel in COMPANIONS.get(case.script, ()) if not case.helper and case.place != "sbin-alone" else ():
        beside[home / rel] = rewrite((INSTALL / rel).read_text(encoding="utf-8"), run.r)
        _put(home / rel, (beside[home / rel], 0o755 if rel.endswith("setup.sh") else 0o644))
    seeds: dict[Path, tuple[str, int]] = {}
    if case.script == "routing-gw-setup.sh":
        # белый список ключей конфигов — рядом с копией, как в каталоге поставки
        allow_text = allow.read_text(encoding="utf-8")
        _put(target.parent / allow.name, allow_text)
        seeds[target.parent / allow.name] = (allow_text, 0o644)
    for p, val in case.seed.items():
        full = Path(run.sub(p)) if p.startswith("<T>") else run.r / p.lstrip("/")
        t, m = (val if isinstance(val, tuple) else (val, 0o644))
        _put(full, (run.sub(t), m))
        seeds[full] = (run.sub(t), m)
    run.tools(case.absent)
    pre = _dirs(run.r)
    links = {"lo": "lo"}
    for spec in case.links:
        n, _, kind = spec.partition("=")
        links[n] = kind or ("awg" if n.startswith("awg") else "eth")
    (run.shk / "state.json").write_text(json.dumps({"links": links}), encoding="utf-8")
    (run.shk / "rules.json").write_text(json.dumps(list(case.rules), ensure_ascii=False), encoding="utf-8")
    env = {"PATH": f"{run.fake}:{run.util}", "HOME": str(run.r / "root"), "TMPDIR": str(run.r / "tmp"),
           "LC_ALL": "C", "SHK": str(run.shk), "SHK_ROOT": str(run.r)}
    env.update({k: run.sub(v) for k, v in case.env.items()})
    for prep in case.pre:
        r = subprocess.run(_interp(text) + [str(target), *(run.sub(a) for a in prep)], cwd=run.r / "root",
                           env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=180,
                           preexec_fn=lambda: os.umask(0o022))
        if r.returncode != 0:
            raise ShkitError(f"{case.script} {case.name}: подготовка {prep} — код {r.returncode}: {r.stderr!r}")
        (run.shk / "calls.jsonl").unlink(missing_ok=True)
    argv = [run.sub(a) for a in case.argv]
    p = subprocess.Popen(_interp(text) + [str(target), *argv], cwd=run.r / "root", env=env,
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         preexec_fn=lambda: os.umask(0o022))
    try:
        out_b, err_b = p.communicate(timeout=180)
    except subprocess.TimeoutExpired:
        p.kill()
        p.communicate()
        raise ShkitError(f"{case.script} {case.name}: прогон не кончился за 180 с")
    pid = str(p.pid)

    def fin(s: str) -> str:
        return run.norm(s).replace(f"awgq{pid}", "awgq<PID>")

    stdout, stderr = fin(out_b.decode("utf-8", "replace")), fin(err_b.decode("utf-8", "replace"))
    if (run.shk / "net-unfaked").exists():
        raise ShkitError(f"{case.script} {case.name}: сетевая утилита без подмены случая:\n"
                         + (run.shk / "net-unfaked").read_text(encoding="utf-8"))
    if (run.shk / "calls-over").exists():
        raise ShkitError(f"{case.script} {case.name}: больше вызовов, чем бывает, — цикл")
    missing = [ln for ln in stderr.splitlines() if ln.endswith(": not found") or "command not found" in ln]
    if missing:
        raise ShkitError(f"{case.script} {case.name}: программы нет ни в подменах, ни в утилитах:\n"
                         + "\n".join(missing))
    calls = []
    log = run.shk / "calls.jsonl"
    if log.exists():
        for ln in log.read_text(encoding="utf-8").splitlines():
            rec = json.loads(ln)
            calls.append({"cmd": shlex.join(fin(a) for a in rec.pop("argv")), **rec})
    calls = _order(calls, case.unordered)
    # копии самого скрипта и помощников из его heredoc — меткой, не текстом
    known = {text: "= script"}
    if case.script == "routing-gw-setup.sh":
        for var, tag in HELPERS:
            known[helper_text(var, tag, run.r)] = f"= heredoc {tag}"
    snap = {"script": f"install/{case.script}" if not case.helper else f"routing-gw-setup.sh:{case.helper}",
            "argv": shlex.join(case.argv), "env": dict(sorted(case.env.items())),
            "rc": p.returncode, "stdout": _lines(stdout), "stderr": _lines(stderr),
            "calls": calls, "tree": _tree(run, seeds, text, target, pre, known, beside),
            "gone": sorted(run.norm(str(p)) for p in seeds if not p.exists() and p.is_relative_to(run.r))}
    return snap


# заглушка ключа (44 знака base64: DUMMY, метка, добивка «A», «=») — в эталоне короткой
# меткой: строка вида ключа в дереве репозитория — находка сторожа выпуска
_DUMMY_KEY = re.compile(r"(?<![A-Za-z0-9+/])DUMMY([A-Za-z0-9+/]{38})=(?![A-Za-z0-9+/=])")


def _short_key(m: re.Match) -> str:
    return "<DUMMY-" + (m.group(1).rstrip("A") or "-") + ">"


def dumps(snap: dict) -> str:
    return _DUMMY_KEY.sub(_short_key, json.dumps(snap, ensure_ascii=False, indent=1)) + "\n"


def etalon(case: Case) -> dict:
    """Снимок случая из его эталона — тем видом, каким его сверяет `test_shsnap` (ключи-заглушки укорочены). Свойство
    неизменённого случая читается отсюда: прогон ради него повторял бы прогон эталона, а равенство прогона эталону
    держит `test_shsnap`; эталон, переснятый вслепую, свойство нарушит."""
    found: dict = json.loads(case.path.read_text(encoding="utf-8"))
    return found


def as_etalon(snap: dict) -> dict:
    """Снимок прогона тем же видом, что `etalon` (для сравнения с ним)."""
    found: dict = json.loads(dumps(snap))
    return found
