"""Обвязка тестов скриптов поставки: `awg-bot.sh` одним текстом, глобальные core, подставные программы.

awg-bot.sh одним текстом: части из install/lib (их awg-bot.sh читает при
разборе строками `. "$SELF_DIR/install/lib/<имя>.sh"`) склеены на месте этих
строк. Тесты берут функции по тексту и гоняют копии скрипта во временных
каталогах — без каталога lib рядом; склейка повторяет то, что видит bash."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "awg-bot.sh"
LIB_DIR = ROOT / "install" / "lib"

# части других скриптов поставки в том же каталоге: их читает свой скрипт, не awg-bot.sh
OTHER_LIBS = frozenset({
    "dnsport.sh",                                         # awg-resolver-setup.sh: порт 53 и снос системной службы
    "upgrade42.sh", "upgrade42-prev.sh", "upgrade42-back.sh", "upgrade42-old.sh", "upgrade42-net.sh",
    "upgrade42-switch.sh"})                               # перенос с 4.2.0: только его шаги, не каждый запуск awg-bot
_SOURCE = re.compile(r'^\. "\$SELF_DIR/install/lib/([a-z_]+\.sh)"\n', re.M)


def flat() -> str:
    text = SCRIPT.read_text(encoding="utf-8")
    out, n = _SOURCE.subn(lambda m: (LIB_DIR / m.group(1)).read_text(encoding="utf-8"), text)
    libs = sorted(p.name for p in LIB_DIR.glob("*.sh") if p.name not in OTHER_LIBS)
    assert n == len(libs), f"awg-bot.sh читает не все части install/lib: {libs}"
    return out


def unflat(text: str) -> str:
    """Обратное `flat()`: тексты частей на их местах — снова строками чтения. Обвязки правят в склейке
    только строки самого awg-bot.sh (глобальные, require_root, чтение подмен), части в ней — как в install/lib."""
    for part in sorted(LIB_DIR.glob("*.sh")):
        if part.name in OTHER_LIBS:
            continue
        body = part.read_text(encoding="utf-8")
        assert text.count(body) == 1, f"часть {part.name} в склейке не ровно один раз"
        text = text.replace(body, f'. "$SELF_DIR/install/lib/{part.name}"\n', 1)
    return text


def lib_beside(script: str | os.PathLike[str]) -> Path:
    """Части install/lib рядом со склеенным скриптом, как в каталоге установки: склейка их не читает, но
    скрипт копирует себя с ними (исполнитель рядом с журналом возврата, хвост uninstall)."""
    lib = Path(script).parent / "install" / "lib"
    lib.mkdir(parents=True, exist_ok=True)
    for part in LIB_DIR.glob("*.sh"):
        shutil.copyfile(part, lib / part.name)
    return lib


# ── глобальные core ──────────────────────────────────────────────────────────
# Обвязки, которые берут функции по тексту, задают глобальные скрипта сами.
# Имена core и частей (службы, цель, пользователи, таблицы блокировок и транзита) — дословно из awg-bot.sh; пути
# (файлы юнитов, каталог принятого состояния, данные бота) — под base, чтобы ни один тест не тронул настоящие
# /etc/systemd/system, /var/lib/awg-core и /var/lib/awg-bot-ui.
CORE_NAMES = ("CORE_SERVICE", "CORE_DROP_TABLE", "CORE_ROUTE_TABLE", "SERVICE", "AGENT_SERVICE", "TARGET_UNIT",
              "AGENT_USER", "BOT_USER")
CORE_PATHS = ("CORE_UNIT_PATH", "CORE_STATE_DIR", "AGENT_UNIT_PATH", "TARGET_PATH", "BOT_DATA_DIR", "GUARD_UNIT_PATH",
              "GW_GUARD_UNIT_PATH")
# Пути хоста вне каталогов установки, которые трогают снимок данных и возврат на
# прежнюю версию (каталог конфигов AWG по умолчанию, стороны шлюзов, каталог
# обвязки шлюза, /proc, каталоги файлов настроек хоста продукта): под base/host —
# отдельно от каталога настроек теста (он уходит в снимок целиком) и заведомо не
# настоящие /etc/amnezia, /root, /etc/awg-gw, /etc/awgbot-dns и прочие.
HOST_PATHS = ("AWG_CONF_DEFAULT", "GW_SIDES_DIR", "GW_ETC_DIR", "PROC_DIR", "SSHD_RUN_DIR",
              "USERS_DNS_DIR", "USERS_DNS_UNIT", "ADMIN_DNS_DIR", "SYSCTL_D_DIR", "NFT_D_DIR", "NFT_MAIN_CONF",
              "LINK_UNIT_TEMPLATE")


def host_path(base: object, name: str) -> str:
    return f"{base}/host{core_value(name)}"


def core_value(name: str) -> str:
    """Значение глобальной core из awg-bot.sh, как оно записано."""
    m = re.search(rf'^{name}="([^"]*)"', SCRIPT.read_text(encoding="utf-8"), re.M)
    assert m, f"в awg-bot.sh нет глобальной {name}"
    return m.group(1)


def core_globals(base: object) -> str:
    """Строка присваиваний глобальных core; пути — под base (каталог теста или
    `$R` временного корня). Для каталога каталоги путей создаются заранее:
    `cat > "$CORE_UNIT_PATH"` в несуществующий каталог упал бы."""
    if isinstance(base, Path):
        for name in CORE_PATHS:
            (base / core_value(name).lstrip("/")).parent.mkdir(parents=True, exist_ok=True)
    out = [f'{n}="{core_value(n)}"' for n in CORE_NAMES]
    out += [f'{n}="{base}{core_value(n)}"' for n in CORE_PATHS]
    out += [f'{n}="{host_path(base, n)}"' for n in HOST_PATHS]
    return "; ".join(out)



# ── глобальные настроек ──────────────────────────────────────────────────────
# Каталог настроек и производные от него (каталоги частей, файлы службы хоста): производные
# записаны в awg-bot.sh через "$ETC_DIR/…" — обвязка берёт их строки как есть, под свой ETC_DIR.
ETC_NAMES = ("AGENT_CONF", "BOT_CONF", "CORE_CONF", "CORE_ENV", "BOT_ENV")


def etc_globals(base: object, *, etc: object | None = None) -> str:
    """Строка присваиваний ETC_DIR и производных: ETC_DIR — под base (`<base>/etc/awg-bot`) или
    ровно `etc`; производные — как записаны в awg-bot.sh (раскрывает их bash)."""
    root = etc if etc is not None else f"{base}{core_value('ETC_DIR')}"
    return "; ".join([f'ETC_DIR="{root}"'] + [f'{n}="{core_value(n)}"' for n in ETC_NAMES])


def put_core_env(etc: str | os.PathLike[str], role: str | None = "server", **keys: str) -> Path:
    """Файл окружения службы хоста установки с каталогом настроек `etc`: роль (None — без строки
    роли) и прочие ключи `AWG_CORE_*` строками `КЛЮЧ=значение`."""
    path = Path(etc) / "core" / "core.env"
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# DUMMY core.env"] + ([f"AWG_CORE_ROLE={role}"] if role is not None else [])
    lines += [f"{k}={v}" for k, v in keys.items()]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def sh_func(text: str, name: str) -> str:
    """Функция скрипта по тексту: от `имя() {` до `}` в первой колонке."""
    m = re.search(rf"^{re.escape(name)}\(\) \{{.*?^\}}$", text, re.S | re.M)
    assert m, f"нет функции {name}()"
    return m.group(0)


# жизненный цикл частей в обновлении, откате и стороже (install/lib/parts.sh) — для обвязок, которые берут
# функции по тексту: останов и запуск агента и бота, владельцы каталогов частей перед запуском
PARTS_LIFE = ("parts_owners", "parts_give", "parts_stop", "parts_up", "parts_down", "parts_start", "parts_check",
              "parts_pause", "parts_resume")


def parts_life(text: str | None = None) -> str:
    """Функции частей; признак паузы на диске — по PARTS_PAUSE_FILE обвязки (не задан — нигде)."""
    src = text if text is not None else flat()
    names = "; ".join(f'{n}="{core_value(n)}"' for n in ("SERVICE", "AGENT_SERVICE", "AGENT_USER", "BOT_USER"))
    # роль обвязка не назвала — сервер AWG: у него все три части
    server = "declare -F is_gateway_role >/dev/null || is_gateway_role() { return 1; }"
    return "\n".join([names, server, "PARTS_PAUSED=0", 'PARTS_PAUSE_FILE="${PARTS_PAUSE_FILE:-/nonexistent/parts-paused}"',
                      *(sh_func(src, n) for n in PARTS_LIFE)])


# Владельцев частям отдаёт только то, чем владеет root (`find … -user 0 -o -group 0`); тест идёт не от root —
# его файлы под этим `find` и есть «файлы root»: uid и gid 0 в условиях подменяются на свои, прочее — как есть
_FIND_AS_ROOT = (
    'n=$#; prev=""\n'
    'for a in "$@"; do\n'
    '  case "$prev" in -user) [ "$a" = 0 ] && a="$(id -u)" ;; -group) [ "$a" = 0 ] && a="$(id -g)" ;; esac\n'
    '  set -- "$@" "$a"; prev="$a"\n'
    'done\n'
    'shift "$n"\n'
    'exec /usr/bin/find "$@"\n')


def find_as_root(bin_dir: str | os.PathLike[str]) -> Path:
    """`find` в `bin_dir`, для которого файлы теста — файлы root (см. выше)."""
    return fake_cmd(Path(bin_dir) / "find", _FIND_AS_ROOT)


# функции файла окружения службы хоста — одним куском с отметкой смены, которую ведёт core_set
CORE_FUNCS = ("core_form", "core_default", "core_get", "core_set", "core_env_seed")


def core_funcs(text: str | None = None) -> str:
    src = text if text is not None else flat()
    return "\n".join(["CORE_ENV_CHANGED=0", *(sh_func(src, n) for n in CORE_FUNCS)])

def core_paths_into(src: str, base: Path) -> str:
    """Скрипт целиком: пути core — под base (имена — как есть)."""
    for name in CORE_PATHS:
        val = base / core_value(name).lstrip("/")
        val.parent.mkdir(parents=True, exist_ok=True)
        src, n = re.subn(rf'^{name}="[^"]*"', f'{name}="{val}"', src, count=1, flags=re.M)
        assert n == 1, name
    for name in HOST_PATHS:
        src, n = re.subn(rf'^{name}="[^"]*"', f'{name}="{host_path(base, name)}"', src, count=1, flags=re.M)
        assert n == 1, name
    return src


# ── подмены команд: без проверки первого запуска ─────────────────────────────
#
# macOS проверяет каждый НОВЫЙ исполняемый файл при первом запуске (~0,4 с на
# файл). Тест, который заводит шесть подмен (systemctl, nft, dig…) и извлекает
# скрипт поставки, тратил на это секунды с разбросом — отсюда плавающие
# таймауты ожиданий. Ссылка на уже проверенный файл и запуск через `sh`
# проверку не проходят вовсе — на этом и построено.

_FAKE_RUNNER_TEXT = '#!/bin/sh\n# подмена команды в тестах: тело — рядом с именем вызова\n. "$0.body"\n'


def _fake_runner() -> Path:
    """Один прогретый исполняемый файл на пользователя — тела подмен он
    подключает через `.`, так что `$0`, `$@` и `exit` ведут себя как у
    обычного скрипта."""
    d = Path(tempfile.gettempdir()) / f"awgbot-tests-{os.getuid()}"
    runner = d / "fake-run.sh"
    if not (runner.is_file() and runner.read_text(encoding="utf-8") == _FAKE_RUNNER_TEXT):
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / f"fake-run.{os.getpid()}.tmp"
        tmp.write_text(_FAKE_RUNNER_TEXT, encoding="utf-8"); tmp.chmod(0o755)
        (d / "fake-run.sh.body").write_text("exit 0\n", encoding="utf-8")
        os.replace(tmp, runner)
    subprocess.run([str(runner)], capture_output=True)             # прогрев — проверка один раз
    return runner


def fake_cmd(path: str | os.PathLike[str], body: str) -> Path:
    """Подмена команды для прогона: `path` — ссылка на прогретый файл, тело —
    в `<path>.body` (ведущий `#!/bin/sh` отбрасывается). Повторный вызов на то
    же имя переписывает тело. Возвращает путь тела."""
    path = Path(path)
    if body.startswith("#!"):
        body = body.split("\n", 1)[1] if "\n" in body else ""
    bodyf = path.with_name(path.name + ".body")
    bodyf.write_text(body, encoding="utf-8")
    if not path.is_symlink():
        path.symlink_to(_fake_runner())
    return bodyf


# mktemp без шаблона на macOS берёт личный временный каталог пользователя
# (confstr), мимо TMPDIR; GNU mktemp слушает TMPDIR, а без него — /tmp. Скрипт
# поставки, чьё временное после exec убирать уже некому, или оборванный тестом
# оставлял там tmp.* на каждый прогон — сотни за неделю. Подмена даёт шаблон из
# TMPDIR, когда его нет; с шаблоном — настоящий mktemp как есть.
_MKTEMP_IN_TMPDIR = (
    'for _a in "$@"; do case "$_a" in -*) ;; *) PATH=/usr/bin:/bin exec mktemp "$@" ;; esac; done\n'
    'PATH=/usr/bin:/bin exec mktemp "$@" "${TMPDIR:-/tmp}/tmp.XXXXXXXXXX"\n')


def fake_mktemp(bin_dir: str | os.PathLike[str]) -> Path:
    """`mktemp` в `bin_dir`, который и на macOS кладёт временное в TMPDIR:
    тест ставит в окружение скрипта TMPDIR в свой каталог и `bin_dir` в PATH."""
    return fake_cmd(Path(bin_dir) / "mktemp", _MKTEMP_IN_TMPDIR)


def tmp_env(tmp_path: str | os.PathLike[str], bin_dir: str | os.PathLike[str] | None = None,
            path: str = "/usr/bin:/bin") -> dict[str, str]:
    """Окружение подпроцесса, чьё временное остаётся в каталоге теста:
    TMPDIR=<tmp_path>/tmpdir и mktemp, который его слушает, первым в PATH."""
    bin_dir = Path(bin_dir) if bin_dir else Path(tmp_path) / "tmpbin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    fake_mktemp(bin_dir)
    tmpdir = Path(tmp_path) / "tmpdir"; tmpdir.mkdir(exist_ok=True)
    return {"PATH": f"{bin_dir}:{path}", "TMPDIR": str(tmpdir)}


# ── macOS: инструменты хостов поставки из brew ───────────────────────────────
# Хосты поставки — bash 5 и flock (util-linux); на macOS системный bash — 3.2, flock нет, а `/bin` закрыт
# защитой системы. Системный `/bin/dash` macOS (сборка Apple dash-16, macOS 27.2) изредка падает сам: ответвлённая
# подоболочка конвейера получает SIGSEGV по одному и тому же адресу (около одного на 3–9 тыс. конвейеров
# `printf … | awk …`, 16.12.2026; dash из brew в тех же условиях — 0 на 240 тыс.) — скрипт видит пустой ввод и
# отказывает словами, которых в коде нет. Тестам на macOS нужны bash 5, flock и dash из brew
# (`brew install bash flock dash-shell`); dash — константой SH ниже; подменяет запуски
# `tests5/conftest.py`:
# - запуск bash (`bash`, `/bin/bash`, `/usr/bin/bash` или скрипт с bash в первой строке) идёт bash 5;
# - его PATH, если тест опирается на системные каталоги (`/usr/bin`, `/bin`), получает bash 5 первым
#   (`bash` по имени внутри скриптов) и flock последним (подставные теста впереди). PATH из одних каталогов
#   теста («на хосте нет flock») и запуски прочих программ — как их задал тест.
_BREW = ("/opt/homebrew/bin", "/usr/local/bin")
_SYSTEM_BASH = ("bash", "/bin/bash", "/usr/bin/bash")
_SYSTEM_DIRS = {"/usr/bin", "/bin"}


def brew_tool(name: str) -> str | None:
    """Путь инструмента из brew или None."""
    for d in _BREW:
        p = os.path.join(d, name)
        if os.access(p, os.X_OK):
            return p
    return None


# на шлюзе sh — dash: проверяем им, где он есть; на macOS — только из brew (системный падает, шапка выше;
# без brew-сборки прогон останавливает tests5/conftest.py)
SH = (brew_tool("dash") if sys.platform == "darwin" else shutil.which("dash")) or "sh"


def _first_line(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.readline()


def bash_path(path: str) -> str:
    """PATH для запуска, который зовёт bash не сам, а через посредника (python, sh): правило Popen видит
    только строку посредника. На macOS — bash 5 и flock из brew, как у bash-запуска; иначе как есть."""
    return MAC.path(path) if MAC is not None else path


class MacTools:
    """bash 5 и flock из brew; каталоги со ссылками на них — перед PATH запуска и после него."""

    def __init__(self, bash: str, flock: str):
        self.bash = bash
        self.front = tempfile.mkdtemp(prefix="awg-mac-bash-")
        self.back = tempfile.mkdtemp(prefix="awg-mac-flock-")
        os.symlink(bash, os.path.join(self.front, "bash"))
        os.symlink(flock, os.path.join(self.back, "flock"))

    def path(self, path: str) -> str:
        """PATH bash-запуска: системные каталоги в нём есть — bash 5 первым, flock последним; иначе как есть."""
        if not _SYSTEM_DIRS & set(path.split(":")):
            return path
        return f"{self.front}:{path}:{self.back}"

    def close(self) -> None:
        """Каталоги ссылок — прочь (конец процесса тестов)."""
        shutil.rmtree(self.front, ignore_errors=True)
        shutil.rmtree(self.back, ignore_errors=True)

    def argv(self, argv: object) -> tuple[object, bool]:
        """Строка запуска и признак «это bash». bash по имени или системный — bash 5. Скрипт, извлечённый
        тестом в файл (`*.sh`) и запущенный напрямую, на macOS проходит проверку первого запуска — он идёт
        через интерпретатор своей первой строки (`$0` тот же, проверки нет); прочий файл с bash в первой
        строке — через bash 5. Прочие — как есть."""
        if not (isinstance(argv, (list, tuple)) and argv and isinstance(argv[0], str)):
            return argv, False
        head = argv[0]
        if head in _SYSTEM_BASH or os.path.basename(head) == "bash":
            return [self.bash, *argv[1:]], True
        if "/" not in head or not os.path.isfile(head) or os.path.islink(head):
            return argv, False
        bash = b"bash" in _first_line(head)
        if bash:
            return [self.bash, *argv], True
        if head.endswith(".sh"):
            return ["/bin/sh", *argv], False
        return argv, False


MAC: MacTools | None = None             # заводит tests5/conftest.py на macOS
