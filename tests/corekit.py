"""Общее для тестов модулей core: подставной хост `FakeHost`.

Модуль core получает хост объектом (`awgbot.core.os.host.Host`) и в тесте
проверяется по тому, какие команды он отдал и какие файлы записал. Подставной
хост ничего не запускает и пишет файлы в память, но проверяет команду и путь
теми же функциями, что настоящий (`program_of`, `absolute`), и отказывает теми
же отказами (`failed` с хвостом вывода, `limit`, `FileNotFoundError`): модуль,
который на настоящем хосте упал бы, падает и здесь.

Журнал `events` — общий для запусков, записей и удалений, в порядке вызовов:
тест утверждает «сначала записал конфиг, потом позвал программу» сравнением
списка. Чтения в журнал не попадают — они ничего на хосте не меняют.

    host = FakeHost(programs={"nft"})
    host.on(("nft", "-j", "list"), Done(0, '{"nftables": []}', ""))
    host.on(("nft", "-f"), ApiError("failed", {"cmd": "nft", "code": 1, "tail": "syntax"}))
    host.on(("nft",), lambda argv, stdin: Done(0, "", ""))

Здесь же `Kernel` — набор блокировок nft и цепочка FORWARD iptables в памяти
за подставным хостом, `Awg` — интерфейсы AWG за ним (конфиги файлами хоста,
программы `awg` и `awg-quick`), и `LocalCore` — core в том же процессе для
прежнего кода (`awgbot.infra.coreclient`); его ставит каждому тесту
`tests/conftest.py`.
"""
from __future__ import annotations

import atexit
import errno
import shutil
import tempfile
from dataclasses import dataclass, field
from typing import Callable, Collection, Mapping, Sequence, Union

from awgbot.core import server
from awgbot.core.desired import Desired
from awgbot.core.os.host import READ_MAX, Done, LinuxHost, absolute, program_of, tail
from awgbot.core.os.programs import PROGRAMS
from awgbot.proto.errors import ApiError

Answer = Union[Done, BaseException, Callable[[tuple[str, ...], "bytes | None"], Done]]


@dataclass(frozen=True)
class Event:
    """Шаг журнала подставного хоста.

    `kind` — `run`, `write` или `remove`. У запуска — `argv`, `stdin`, `env`
    (ровно то, что назвал вызывающий, без системного `PATH` и локали) и
    `timeout`; у записи — `path`, `data`, `mode`; у удаления — `path`."""
    kind: str
    argv: tuple[str, ...] = ()
    stdin: bytes | None = None
    env: Mapping[str, str] = field(default_factory=dict)
    timeout: float | None = None
    path: str = ""
    data: bytes | None = None
    mode: int | None = None


@dataclass
class File:
    data: bytes
    mode: int


class FakeHost:
    """Хост в памяти по протоколу `Host`."""

    def __init__(self, *, scripts: Sequence[str] = (), programs: Collection[str] = PROGRAMS) -> None:
        LinuxHost(scripts=scripts, programs=programs)          # те же требования к каталогам скриптов
        self._scripts = tuple(scripts)
        self._programs = frozenset(programs)
        self._rules: list[tuple[tuple[str, ...], Answer]] = []
        self.events: list[Event] = []
        self.files: dict[str, File] = {}

    # ── настройка ответов ────────────────────────────────────────────────────
    def on(self, prefix: Sequence[str], answer: Answer) -> None:
        """Ответ на команды, чей argv начинается с `prefix`. Из подходящих
        правил выбирается самое длинное начало, из равных — заданное позже.
        Ответ — `Done` (код не из `ok` даёт `failed`, как у настоящего),
        исключение (поднимается как есть) или функция `(argv, stdin) -> Done`."""
        self._rules.append((tuple(prefix), answer))

    def _answer(self, argv: tuple[str, ...]) -> Answer:
        best: tuple[int, Answer] | None = None
        for prefix, answer in self._rules:
            if argv[:len(prefix)] == prefix and (best is None or len(prefix) >= best[0]):
                best = (len(prefix), answer)
        return Done(0, "", "") if best is None else best[1]

    # ── что видно тесту ──────────────────────────────────────────────────────
    def commands(self) -> list[tuple[str, ...]]:
        """argv всех запусков по порядку."""
        return [e.argv for e in self.events if e.kind == "run"]

    def kinds(self) -> list[str]:
        return [e.kind for e in self.events]

    # ── протокол Host ────────────────────────────────────────────────────────
    def run(self, argv: Sequence[str], *, timeout: float, stdin: bytes | None = None,
            env: Mapping[str, str] | None = None, ok: Collection[int] = (0,)) -> Done:
        name = program_of(argv, self._programs, self._scripts)
        if not timeout > 0:
            raise ValueError("срок запуска — положительное число секунд")
        args = tuple(argv)
        self.events.append(Event("run", argv=args, stdin=stdin, env=dict(env or {}), timeout=timeout))
        answer = self._answer(args)
        if isinstance(answer, BaseException):
            raise answer
        done = answer if isinstance(answer, Done) else answer(args, stdin)
        if done.code not in ok:
            raise ApiError("failed", {"cmd": name, "code": done.code, "tail": tail(done.err or done.out)})
        return done

    def read(self, path: str, *, limit: int = READ_MAX) -> bytes:
        absolute(path)
        if path not in self.files:
            raise FileNotFoundError(errno.ENOENT, "No such file or directory", path)
        data = self.files[path].data
        if len(data) > limit:
            raise ApiError("limit", {"why": "file", "max": limit})
        return data

    def write(self, path: str, data: bytes, *, mode: int = 0o600) -> None:
        absolute(path)
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError("данные файла — байты")
        self.events.append(Event("write", path=path, data=bytes(data), mode=mode))
        self.files[path] = File(bytes(data), mode)

    def remove(self, path: str) -> bool:
        absolute(path)
        self.events.append(Event("remove", path=path))
        return self.files.pop(path, None) is not None

    def exists(self, path: str) -> bool:
        absolute(path)
        return path in self.files



def hostless_core_argv(python: str) -> list[str]:
    """Команда запуска процесса core без программ хоста.

    Настоящий `python -m awgbot core` зовёт настоящие nft и iptables того
    хоста, где идёт набор: под root — тронул бы его ядро, без root — получил
    бы отказ, и исход теста зависел бы от машины. Здесь тот же вход пакета
    (`awgbot/__main__.py` через runpy, как у `-m`), но перечень каталогов
    программ у core пуст: любая программа — «нет на хосте»."""
    shim = ("import runpy, sys\n"
            "import awgbot.core.os.host as host\n"
            "host.PATH_ENV = '/nonexistent-awg-test-path'\n"
            "sys.argv = ['awgbot', 'core']\n"
            "runpy.run_module('awgbot', run_name='__main__', alter_sys=True)\n")
    return [python, "-c", shim]


def core_over(host, root=None, *, awg_dir=None):
    """Собранный core над подставным хостом: принятое состояние — во временном
    каталоге (свой на вызов, убирается при выходе) или в названном `root`;
    `awg_dir` — каталог конфигов AWG (не назван — умолчание core)."""
    if root is None:
        root = tempfile.mkdtemp(prefix="awg-core-desired-")
        atexit.register(shutil.rmtree, root, True)
    from pathlib import Path
    desired = Desired(Path(root))
    desired.open()
    if awg_dir is None:
        return server.build(host, desired)
    return server.build(host, desired, awg_dir=awg_dir)


# ── ядро хоста для блокировок ────────────────────────────────────────────────
NFT_LOAD = ("nft", "-f", "-")
NFT_LIST = ("nft", "-j", "list", "set", "inet", "awg_bot_drop", "blocked4")
IPT_LIST = ("iptables", "-w", "5", "-S", "FORWARD")
IPT_DEL = ("iptables", "-w", "5", "-D", "FORWARD")


def legacy_rule(addr):
    """Прежнее правило блокировки так, как его печатает `iptables -S`."""
    return f"-A FORWARD -s {addr}/32 -j DROP"


class Kernel:
    """Ядро хоста за подставным хостом: набор блокировок nft и цепочка FORWARD
    iptables. `nft -f -` ставит набор из строки `elements = { … }` текста,
    `nft -j list set` показывает его (таблицы нет — код 1, как у настоящего);
    `iptables -S FORWARD` печатает цепочку, `-D` снимает ровно совпавшее
    правило (нет такого — код 1).

    `legacy` — адреса прежних правил `-s адрес/32 -j DROP`, `forward` — строки
    цепочки как есть (чужие правила иной формы)."""

    def __init__(self, host=None, *, legacy=(), forward=(), blocked=None):
        self.forward = [*forward, *(legacy_rule(a) for a in legacy)]
        self.set = blocked                         # None — таблицы нет
        if host is not None:
            self.wire(host)

    def wire(self, host):
        host.on(NFT_LOAD, self.nft_load)
        host.on(("nft", "-j", "list", "set"), self.nft_list)
        host.on(IPT_LIST, self.ipt_list)
        host.on(IPT_DEL, self.ipt_del)
        return self

    def legacy(self):
        """Адреса прежних правил, что ещё стоят (с дублями, по порядку)."""
        import re
        return [m.group(1) for m in (re.fullmatch(r"-A FORWARD -s (\S+)/32 -j DROP", r) for r in self.forward) if m]

    def nft_load(self, argv, stdin):
        found = [ln.strip() for ln in stdin.decode("ascii").splitlines() if ln.strip().startswith("elements = {")]
        self.set = found[0][len("elements = {"):-1].strip().split(", ") if found else []
        return Done(0, "", "")

    def nft_list(self, argv, stdin):
        import json
        if self.set is None:
            return Done(1, "", "Error: No such file or directory")
        item = {"family": "inet", "name": "blocked4", "table": "awg_bot_drop", "type": "ipv4_addr"}
        if self.set:
            item["elem"] = list(self.set)
        return Done(0, json.dumps({"nftables": [{"metainfo": {"json_schema_version": 1}}, {"set": item}]}), "")

    def ipt_list(self, argv, stdin):
        return Done(0, "\n".join(["-P FORWARD ACCEPT", *self.forward]) + "\n", "")

    def ipt_del(self, argv, stdin):
        rule = "-A FORWARD " + " ".join(argv[5:])
        if rule in self.forward:
            self.forward.remove(rule)
            return Done(0, "", "")
        return Done(1, "", "iptables: Bad rule (does a matching rule exist in that chain?).")


# ── интерфейсы AWG за подставным хостом ──────────────────────────────────────
# директивы awg-quick в [Interface]: `awg-quick strip` их убирает, `awg syncconf` их не знает
QUICK_KEYS = ("Address", "DNS", "MTU", "Table", "PreUp", "PostUp", "PreDown", "PostDown", "SaveConfig")


class Awg:
    """Интерфейсы AWG за подставным хостом: конфиги — файлами хоста
    (`<каталог>/<имя>.conf`), ядро — пиры каждого интерфейса в памяти.

    Программы ведут себя как настоящие в том, что важно core:
    - `awg pubkey` выводит открытый ключ из закрытого на вводе (не ключ — код 1);
    - `awg-quick strip <путь>` печатает конфиг без директив awg-quick (комментарии
      и прочие строки — как есть; файла нет — код 1);
    - `awg syncconf <имя> /dev/stdin` ставит в ядро пиров конфига с ввода; директива
      awg-quick на вводе — код 1 «Line unrecognized», как у настоящего;
    - `awg show <имя> dump` печатает строку интерфейса и пиров ядра (у пира из
      `live` — полная строка с рукопожатием и счётчиками, иначе краткая);
    - `awg-quick down/up <путь>` снимают и поднимают интерфейс из файла.
    `synced` — что ушло в `syncconf` (имя, ввод), по порядку.

        awg = Awg(host, awg_dir="/etc/amnezia/amneziawg")
        awg.put("awg0", CONF)
    """

    def __init__(self, host, *, awg_dir=None):
        from awgbot.core.iface.ops import AWG_DIR
        self.host = host
        self.dir = (awg_dir or AWG_DIR).rstrip("/")
        self.kernel: dict[str, dict[str, list[str]]] = {}
        self.live: dict[str, tuple[str, int, int, int]] = {}      # ключ → (откуда, рукопожатие, принято, отправлено)
        self.synced: list[tuple[str, bytes]] = []
        host.on(("awg", "pubkey"), self._pubkey)
        host.on(("awg-quick", "strip"), self._strip)
        host.on(("awg", "syncconf"), self._syncconf)
        host.on(("awg", "show"), self._show)
        host.on(("awg-quick", "down"), self._down)
        host.on(("awg-quick", "up"), self._up)

    # ── настройка и что видно тесту ──────────────────────────────────────────
    def path(self, iface="awg0"):
        return f"{self.dir}/{iface}.conf"

    def put(self, iface, text, *, up=True):
        """Конфиг интерфейса — файлом хоста (без журнала: это состояние до теста);
        `up` — интерфейс поднят, и пиры конфига уже в ядре."""
        self.host.files[self.path(iface)] = File(text.encode("utf-8"), 0o600)
        if up:
            self.kernel[iface] = _peers(text)
        return self

    def text(self, iface="awg0"):
        return self.host.files[self.path(iface)].data.decode("utf-8")

    def peers(self, iface="awg0"):
        """Пиры конфига: открытый ключ → разрешённые адреса."""
        return _peers(self.text(iface))

    def bind(self, monkeypatch):
        """Прежний код, который сам читает и пишет конфиг (`awg.read_file`,
        `awg.write_file`), — к тем же файлам, что правит core: один диск на двоих."""
        from awgbot.infra import awg as pkg

        def read_file(path):
            try:
                return self.host.read(path).decode("utf-8")
            except FileNotFoundError:
                raise pkg.AwgError(f"cat: {path}: No such file or directory") from None

        def write_file(path, content):
            mode = self.host.files[path].mode if path in self.host.files else 0o600
            self.host.write(path, content.encode("utf-8"), mode=mode)

        monkeypatch.setattr(pkg, "read_file", read_file)
        monkeypatch.setattr(pkg, "write_file", write_file)
        return self

    # ── программы ────────────────────────────────────────────────────────────
    def _pubkey(self, argv, stdin):
        from awgbot.util import wgkeys
        try:
            return Done(0, wgkeys.pubkey_of((stdin or b"").decode().strip()) + "\n", "")
        except (ValueError, UnicodeDecodeError):
            return Done(1, "", "Key is not the correct length or format")

    def _strip(self, argv, stdin):
        path = argv[2]
        if path not in self.host.files:
            return Done(1, "", f"awg-quick: `{path}' does not exist")
        return Done(0, _stripped(self.host.files[path].data.decode("utf-8")),
                    f"Warning: `{path}' is world accessible\n" if self.host.files[path].mode & 0o077 else "")

    def _syncconf(self, argv, stdin):
        text = (stdin or b"").decode("utf-8")
        for line in text.splitlines():
            key = line.split("#", 1)[0].split("=", 1)[0].strip()
            if key in QUICK_KEYS:
                return Done(1, "", f"Line unrecognized: `{line.strip()}'\nConfiguration parsing error\n")
        self.synced.append((argv[2], stdin or b""))
        self.kernel[argv[2]] = _peers(text)
        return Done(0, "", "")

    def _show(self, argv, stdin):
        iface = argv[2]
        if iface not in self.kernel:
            return Done(1, "", "Unable to access interface: No such device")
        lines = ["\t".join(["(hidden)", "(hidden)", "51820", "off"])]
        for pub, allowed in self.kernel[iface].items():
            nets = ",".join(allowed) or "(none)"
            if pub in self.live:
                where, hs, rx, tx = self.live[pub]
                lines.append("\t".join([pub, "(none)", where, nets, str(hs), str(rx), str(tx), "off"]))
            else:
                lines.append("\t".join([pub, "(none)", "(none)", nets, "off"]))
        return Done(0, "\n".join(lines) + "\n", "")

    def _iface_of(self, path):
        return path.rsplit("/", 1)[-1].removesuffix(".conf")

    def _down(self, argv, stdin):
        iface = self._iface_of(argv[2])
        if self.kernel.pop(iface, None) is None:
            return Done(1, "", f"awg-quick: `{iface}' is not a WireGuard interface")
        return Done(0, "", f"[#] ip link delete dev {iface}\n")

    def _up(self, argv, stdin):
        iface = self._iface_of(argv[2])
        if iface in self.kernel:
            return Done(1, "", f"awg-quick: `{iface}' already exists")
        if argv[2] not in self.host.files:
            return Done(1, "", f"awg-quick: `{argv[2]}' does not exist")
        self.kernel[iface] = _peers(self.host.files[argv[2]].data.decode("utf-8"))
        return Done(0, "", f"[#] ip link add {iface} type amneziawg\n")


def _peers(text):
    """Пиры текста конфига: открытый ключ → разрешённые адреса (как в файле)."""
    from awgbot.util import awgconf
    out: dict[str, list[str]] = {}
    for p in awgconf.split_conf(text)[1]:
        allowed = [ln.split("=", 1)[1] for ln in p["lines"] if ln.strip().startswith("AllowedIPs")]
        if p["pubkey"]:
            out[p["pubkey"]] = [v.strip() for a in allowed for v in a.split(",") if v.strip()]
    return out


def _stripped(text):
    out, inside = [], False
    for line in text.splitlines():
        key = line.split("#", 1)[0].split("=", 1)[0].strip()
        if key.startswith("["):
            inside = key == "[Interface]"
        if inside and key in QUICK_KEYS:
            continue
        out.append(line)
    return "\n".join(out) + "\n"


# ── ключи по форме для сервисов поверх fake_awg ──────────────────────────────
def wgkey(tag: str) -> str:
    """Заглушка открытого ключа по форме WireGuard (43 знака base64 и «=») с
    узнаваемым началом `tag`: core не отдаёт пиров с ключом не по форме, а по
    началу ключа тест узнаёт пира в журнале (там — первые 8 знаков)."""
    import re
    assert re.fullmatch(r"[A-Za-z0-9+/]{1,43}", tag), tag
    return tag + "A" * (43 - len(tag)) + "="


def wg_form_keys(monkeypatch, state):
    """`fake_awg` (`state` — его состояние) выдаёт ключи устройств по форме
    WireGuard: `D001AAAA…=`, `D002AAAA…=` — сверка идёт через core, и ключ
    `pub1` у него не пир."""
    from awgbot.infra import awg

    def gen_keypair():
        state._n += 1
        priv, pub = wgkey(f"K{state._n:03d}"), wgkey(f"D{state._n:03d}")
        state.privpub[priv] = pub
        return priv, pub
    monkeypatch.setattr(awg, "gen_keypair", gen_keypair, raising=False)


def watch_conf_reads(monkeypatch):
    """Чтения конфига интерфейса процессом бота (`awg.read_file` пути `*.conf`)
    — в список, и отказом, как у нечитаемого файла; прочие пути — как были.
    Тест утверждает, что список пуст: закрытый ключ интерфейса в бота не попал."""
    from awgbot.infra import awg
    seen: list[str] = []
    before = awg.read_file

    def read_file(path):
        if str(path).endswith(".conf"):
            seen.append(str(path))
            raise awg.AwgError(f"бот сам читает конфиг интерфейса: {path}")
        return before(path)
    monkeypatch.setattr(awg, "read_file", read_file, raising=False)
    return seen


class LocalCore:
    """Core в том же процессе для прежнего кода, который зовёт его через
    `awgbot.infra.coreclient` (`coreclient.use(LocalCore())`).

    Собирается при первом вызове — тест, который core не зовёт, ничего не
    платит. Над подставным хостом и ядром `kernel`; клиент класса `agent`,
    как у прежнего процесса на хосте. `calls` — имена вызванных операций.

    Каталог конфигов AWG у core — `config.AWG_DIR` на момент сборки, как у
    юнита core на хосте (тот же каталог, что у бота). Конфигов интерфейсов из
    коробки нет: тест, которому нужен интерфейс, кладёт его сам (`awg()`), а
    тест, который его не ждал, получает отказ core, а не чужой конфиг."""

    def __init__(self, *, legacy=(), root=None):
        import threading
        self.host = FakeHost()
        self.kernel = Kernel(self.host, legacy=legacy)
        self.calls = []
        self._root = root
        self._awg = None
        self._built = None
        self._link = None
        self._lock = threading.Lock()

    @property
    def via(self):
        return "core"

    @property
    def core(self):
        """Собранный core (`restore`, `check`, `dispatcher`)."""
        self._ensure()
        return self._built

    def awg(self):
        """Интерфейсы AWG подставного хоста (`Awg`) в каталоге `config.AWG_DIR`
        на момент первого вызова — том же, что получит core."""
        from awgbot.common import config
        if self._awg is None:
            self._awg = Awg(self.host, awg_dir=config.AWG_DIR)
        return self._awg

    def _ensure(self):
        from awgbot.proto.transport.inproc import InProc
        with self._lock:
            if self._link is None:
                from awgbot.common import config
                self._built = core_over(self.host, self._root, awg_dir=config.AWG_DIR)
                link = InProc(self._built.dispatcher, client="agent", part="agent", via="core")
                link.hello()
                self._link = link
            return self._link

    def call(self, method, params=None, *, actor=None, idem=None, dl=None, fds=()):
        link = self._ensure()
        self.calls.append(method)
        return link.call(method, params, actor=actor, idem=idem, dl=dl, fds=fds)
