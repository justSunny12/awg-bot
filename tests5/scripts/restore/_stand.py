"""Обвязка прогонов сценария восстановления (`install/lib/restore.sh`): функции скрипта по тексту (частей LIBS —
все, прочих — перечнем HELPERS), подставные
программы — функциями bash с журналом вызовов.

Хост — каталоги под каталогом теста: данные и настройки агента, настройки бота, каталог конфигов AWG, каталог
службы хоста (модели интерфейсов), стороны шлюзов, каталог копии службы хоста. Вход слияния агента —
подставной `./venv/bin/python` установки: читает копию и план с дескрипторов 3 и 4, кладёт файлы агента под
`.restore-new` и отдаёт архив файлов хоста (или отказ строкой JSON); запускает его подставной `systemd-run`
(дескрипторы 3 и 4 — из `OpenFile=`, окружение — из `--setenv=`, прочие свойства — строками в `seen-props`).
Разбор архива — настоящий `tools/restorefiles.py`. Журнал — строки `systemctl …`, `systemd-run …`,
`runuser <пользователь> <команда>`, `cli_tool …`, `awg …`, `python …`, `sync[<аргументы>] <последняя строка журнала
замены>`; состояние частей — файлами
`active/<юнит>`; окружение, с которым запущен вход, — строками `AWG_AGENT_*` в `seen-env`. Постоянные
сценария (коды отказа, имена, суффиксы) — из его же текста: стенд их не повторяет.
"""
from __future__ import annotations

import io
import json
import re
import subprocess
import sys
import tarfile
from dataclasses import dataclass, field
from pathlib import Path

from tests5.kit.shell import LIB_DIR, bash_path, fake_cmd, flat, parts_life, sh_func

ROOT = Path(__file__).resolve().parents[3]
LIBS = ("restore.sh", "restoreswap.sh", "previfaces.sh")
UNIT = "awg-bot-restore-ab12"                      # имя юнита восстановления, которое ставит служба хоста

AGENT_USER = "awg-agent"
BOT_USER = "awg-bot"
CORE = "awg-core"
AGENT = "awg-agent"
BOT = "awg-bot"
COPY = "restore-pending.tgz.enc"
PLAN = "restore-pending.plan.json"
KEY = "A" * 43 + "="                               # заглушка одноразового ключа: base64 по форме
CONF_OLD = "[Interface]\nPrivateKey = DUMMYold\nAddress = 10.8.1.1/24\n\n[Peer]\nPublicKey = DUMMYp1\nAllowedIPs = 10.8.1.2/32\n"
CONF_NEW = CONF_OLD + "\n[Peer]\nPublicKey = DUMMYp2\nAllowedIPs = 10.8.1.3/32\n"
# функции частей install/lib сверх LIBS (юниты интерфейсов и ядро — целиком частью previfaces.sh в LIBS)
HELPERS = ("part_run", "agent_env", "agent_sandbox", "agent_mark_put", "json_str", "tree_version", "prev_data_dir_ok", "prev_data_awg_dir",
           "core_stop", "jobs_probe", "update_unlock", "update_mark_clear")


_BASH_WITH_DEFAULT_INT = ("import os, signal, sys\n"
                          "signal.signal(signal.SIGINT, signal.SIG_DFL)\n"
                          "os.execvp(sys.argv[1], sys.argv[1:])\n")


def merge_doc(blocked: list[str] | None = None) -> dict:
    return {"line": "same", "empty": False, "created_at": "2026-11-01T12:00:00+00:00", "slots": [],
            "lost": [{"device": "phone", "profile": "Anna", "profile_id": 7, "address": "10.8.1.9/32"}],
            "expired": 1, "blocked": blocked if blocked is not None else ["10.8.1.3"]}


def archive(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), 0o600
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _functions(text: str) -> list[str]:
    return re.findall(r"^([a-z_]+)\(\) \{", text, re.M)


def lib_text() -> str:
    return "\n".join((LIB_DIR / n).read_text(encoding="utf-8") for n in LIBS)


def constants() -> str:
    """Глобальные сценария строками его текста (пути от глобальных стенда — после них)."""
    return "\n".join(re.findall(r"^RESTORE_[A-Z_]+=.*$", lib_text(), re.M))


@dataclass
class Stand:
    t: Path
    calls: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        t = self.t
        self.data = t / "var/lib/awg-bot"
        self.etc = t / "etc/awg-bot"
        self.agent_conf = self.etc / "agent"
        self.bot_conf = self.etc / "bot"
        self.core_state = t / "var/lib/awg-core"
        self.awg = t / "host/amneziawg"
        self.sides = t / "host/root"
        self.tmp = t / "tmp"
        self.work = self.tmp / "awg-core-restore-ab12"
        self.install = t / "opt/awg-bot"
        for d in (self.data, self.agent_conf, self.bot_conf, self.core_state / "iface", self.awg, self.sides,
                  self.work, self.install / "venv/bin", self.install / "awgbot", self.etc / "core", t / "active",
                  t / "links"):
            d.mkdir(parents=True, exist_ok=True)
        (self.install / "awgbot/__version__.py").write_text('__version__ = "5.0.0"\n', encoding="utf-8")
        (self.etc / "core/core.env").write_text(f"AWG_CORE_ROLE=server\nAWG_CORE_AWG_DIR={self.awg}\n", encoding="utf-8")
        # живое: база со спутниками, настройки агента, конфиг интерфейса и его модель у службы хоста
        (self.data / "bot.db").write_bytes(b"DUMMY live db")
        (self.data / "bot.db-wal").write_bytes(b"DUMMY live wal")
        (self.data / "bot.db-shm").write_bytes(b"DUMMY live shm")
        (self.agent_conf / "network.yaml").write_text("DUMMY: live\n", encoding="utf-8")
        (self.bot_conf / "display.yaml").write_text("DUMMY: live\n", encoding="utf-8")
        (self.awg / "awg0.conf").write_text(CONF_OLD, encoding="utf-8")
        (self.core_state / "iface/awg0.json").write_text('{"DUMMY": "model"}', encoding="utf-8")
        (self.work / COPY).write_bytes(b"AWGBK DUMMY prepared copy")
        self.plan({"signature": "DUMMY", "copy_key": KEY})
        for unit in (CORE, AGENT, BOT, "awg-quick@awg0.service"):
            (t / "active" / unit).touch()
        (t / "links/awg0").touch()
        self.entry_ok()

    # ── что подготовить ──────────────────────────────────────────────────────
    def plan(self, doc: dict) -> None:
        (self.work / PLAN).write_text(json.dumps(doc), encoding="utf-8")

    def entry_ok(self, members: dict[str, bytes] | None = None, blocked: list[str] | None = None,
                 merge: dict | None = None) -> None:
        got = members if members is not None else {"awg/awg0.conf": CONF_NEW.encode(), "bot/display.yaml": b"DUMMY: copy\n"}
        doc = merge if merge is not None else merge_doc(blocked)
        (self.t / "entry.tar").write_bytes(archive({**got, "restore-merge.json": json.dumps(doc).encode()}))
        self._entry(f'''
printf 'DUMMY merged db' > "{self.data}/bot.db.restore-new"
printf 'DUMMY: copy\\n' > "{self.agent_conf}/network.yaml.restore-new"
printf '{{"DUMMY": "ui"}}' > "{self.data}/restore-ui.json.restore-new"
cat "{self.t}/entry.tar"
exit 0
''')

    def entry_refuses(self, code: str, rc: int = 1) -> None:
        self._entry(f'''echo "INFO DUMMY log line" >&2
echo '{{"code": "{code}", "detail": "DUMMY why"}}' >&2
exit {rc}
''')

    def _entry(self, tail: str) -> None:
        fake_cmd(self.install / "venv/bin/python", f'''
echo "python $* role=$AWG_AGENT_ROLE data=$AWG_AGENT_DATA etc=$AWG_AGENT_ETC" >> "{self.t}/log"
env | grep '^AWG_AGENT_' | sort > "{self.t}/seen-env"
cat <&3 > "{self.t}/seen-copy"; cat <&4 > "{self.t}/seen-plan"
{tail}''')

    # ── прогон ───────────────────────────────────────────────────────────────
    def run(self, *, drop_rc: int = 0, lock_busy: bool = False, sticky: str = "", mv_fail: str = "",
            extra: str = "", call: str | None = None) -> subprocess.CompletedProcess:
        text = flat()
        own = _functions(lib_text())
        t = self.t
        prog = "\n".join([
            "set -euo pipefail",
            f'T="{t}"; INSTALL_DIR="{self.install}"; ETC_DIR="{self.etc}"; DATA_DIR="{self.data}"',
            f'AGENT_CONF="{self.agent_conf}"; BOT_CONF="{self.bot_conf}"; CORE_ENV="{self.etc}/core/core.env"',
            f'CORE_STATE_DIR="{self.core_state}"; UPDATE_ROOT_DIR="{self.core_state}"; GW_SIDES_DIR="{self.sides}"',
            f'AWG_CONF_DEFAULT="{self.awg}"; UNIT_PATH="{t}/units/awg-bot.service"; IFACE_FIXED_UNITS=""',
            f'CORE_SERVICE="{CORE}"; AGENT_SERVICE="{AGENT}"; SERVICE="{BOT}"; AGENT_USER="{AGENT_USER}"; BOT_USER="{BOT_USER}"',
            f'BOT_ENV="{self.etc}/core/bot.env"; PARTS_PAUSE_FILE="{t}/parts-paused"; BOT_DATA_DIR="{t}/var/lib/awg-bot-ui"',
            'log() { echo "LOG $*"; }; ok() { echo "OK $*"; }; warn() { echo "WARN $*" >&2; }',
            'die() { echo "DIE $*" >&2; exit 1; }',
            'J() { echo "$*" >> "$T/log"; }',
            'getent() { [[ "$2" == awg-agent || "$2" == awg-bot ]]; }',
            'chown() { :; }',
            'runuser() { J "runuser $2 ${*:4}"; shift 3; "$@"; }',
            f'update_lock() {{ {"return 1" if lock_busy else "return 0"}; }}',
            'install_role() { echo server; }',
            'core_get() { sed -n "s/^$1=//p" "$CORE_ENV"; }',
            # части и юниты: работает — файл active/<юнит>; sticky — не останавливается
            f'STICKY="{sticky}"',
            'systemctl() { J "systemctl $*"; local a=("$@") u="${@: -1}"; case "$1" in'
            ' stop) [[ " $STICKY " == *" $u "* ]] || rm -f "$T/active/$u" ;;'
            ' start|restart) touch "$T/active/$u" ;;'
            ' try-restart) : ;;'
            ' is-active) [[ -e "$T/active/$u" ]] ;;'
            # части включены, пока нет файла disabled/<юнит>; прочие юниты — по active/<юнит>
            ' is-enabled) case "$u" in "$CORE_SERVICE"|"$AGENT_SERVICE"|"$SERVICE") [[ ! -e "$T/disabled/$u" ]] ;;'
            ' *) [[ -e "$T/active/$u" ]] ;; esac ;;'
            ' show) [[ -e "$T/active/$u" ]] && echo active || echo inactive ;;'
            ' esac; }',
            'ip() { [[ "$1" == link && -e "$T/links/${3:-}" ]]; }',
            'awg() { J "awg $*"; }',
            # сброс на диск: что сбрасывается и какая строка журнала в этот миг последняя
            'sync() { J "sync[$*] $(tail -n 1 "$RESTORE_SWAP" 2>/dev/null || true)"; }',
            'awg-quick() { [[ "$1" == strip ]] && cat "$2"; return 0; }',
            # временный юнит входа: дескрипторы — по OpenFile= по порядку, окружение — --setenv=
            'systemd-run() { J "systemd-run $*"; local wd="" v; local -a f=() e=(); : > "$T/seen-props"',
            '  while [[ $# -gt 0 ]]; do case "$1" in',
            '    --property=OpenFile=*) v="${1#--property=OpenFile=}"; f+=("${v%%:*}") ;;',
            '    --property=WorkingDirectory=*) wd="${1#--property=WorkingDirectory=}"; echo "${1#--property=}" >> "$T/seen-props" ;;',
            '    --property=*) echo "${1#--property=}" >> "$T/seen-props" ;;',
            '    --setenv=*) e+=("${1#--setenv=}") ;;',
            '    --) shift; break ;;',
            '  esac; shift; done',
            '  ( cd "$wd" && exec env "${e[@]}" "$@" 3<"${f[0]}" 4<"${f[1]}" ); }',
            f'cli_tool() {{ J "cli_tool $* core=$([[ -e $T/active/{CORE} ]] && echo up || echo down)"; return {drop_rc}; }}',
            f'MVFAIL="{mv_fail}"',
            'mv() { local d="${@: -1}"; if [[ -n "$MVFAIL" && "$d" == *"$MVFAIL" && "${@: -2:1}" == *.restore-new ]]; then echo "mv: DUMMY refused" >&2; return 1; fi; command mv "$@"; }',
            *(sh_func(text, n) for n in HELPERS),
            parts_life(text),
            "\n".join(sh_func(text, n) for n in own),
            # разбор архива входа — настоящим инструментом (в установке его зовёт cli_tool от root)
            f'restore_files_tool() {{ ( cd "{ROOT}" && "{sys.executable}" -m tools.restorefiles "$@" ); }}',
            constants(),
            f'RESTORE_TMP_DIR="{self.tmp}"',
            extra,
            call if call is not None else f'cmd_restore_yes "{self.work}/{COPY}"',
        ])
        # сценарий на хосте идёт из терминала или юнитом — INT у него по умолчанию; прогон же наследует
        # расположение сигналов от процесса тестов, а запущенный фоном (`&`) из неинтерактивной оболочки
        # получает INT игнорируемым, и тогда `trap … INT` в bash молча не ставится (POSIX: сигнал,
        # игнорируемый при входе, не перехватить) — Ctrl+C показа не проверить. Сброс — до exec bash
        r = subprocess.run([sys.executable, "-c", _BASH_WITH_DEFAULT_INT, "bash", "-c", prog], capture_output=True,
                           text=True, timeout=60, env={"PATH": bash_path("/usr/bin:/bin"), "AWG_RESTORE_UNIT": UNIT})
        log = t / "log"
        self.calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
        # функция, которой стенд не собрал, отвечает пустым и молча ведёт прогон по чужой ветке
        assert "command not found" not in r.stderr, r.stderr
        return r

    # ── что видно после ──────────────────────────────────────────────────────
    def marker(self, name: str) -> dict | None:
        p = self.data / name
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None

    @property
    def journal(self) -> Path:
        return self.core_state / "restore-swap"

    @property
    def keep(self) -> Path:
        return self.core_state / "restore-data"

    def leftovers(self) -> list[str]:
        return sorted(str(p.relative_to(self.t)) for p in self.t.rglob("*")
                      if p.name.endswith((".restore-new", ".restore-old")))

    def index(self, prefix: str) -> int:
        for i, c in enumerate(self.calls):
            if c.startswith(prefix):
                return i
        raise AssertionError(f"нет вызова «{prefix}»: {self.calls}")


__all__ = ["AGENT", "AGENT_USER", "BOT", "BOT_USER", "CONF_NEW", "CONF_OLD", "CORE", "KEY", "LIBS", "UNIT", "Stand",
           "archive", "constants", "lib_text", "merge_doc"]
