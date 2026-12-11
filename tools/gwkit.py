"""
tools/gwkit.py — `awg-bot gw-kit --stdout` на сервере AWG: поставка для шлюза без доступа к GitHub.

    sudo awg-bot gw-kit --stdout | ssh root@ШЛЮЗ \\
        'cat > /root/awg-gw-kit.sh && sh /root/awg-gw-kit.sh --join <токен AWGJ1…>'

Кит — один sh-файл: архив выпуска, которым ставилась эта версия сервера, с его подписью (пара в
`<каталог установки>/.release`, её кладут первая установка и обновление, возвращает откат кода), и
исходники AmneziaWG ровно по `install/awg.lock` поставки. Ни ключей, ни токенов, ни адресов внутри нет:
трубу можно гнать через любой компьютер.

Код — только из пары: архив, собранный из установки, — не архив выпуска, подпись к нему не подходит, и
шлюз с ключами подписи потом не обновился бы. Пары нет или она не от этой установки (версия архива не та,
подпись не принята ключами установки) — отказ с подсказкой.

Исходники AmneziaWG — из кэша сервера (путь называет обёртка: кэш у root); тарбола нет или sha256 не
совпал с `awg.lock` — кит качает его с GitHub по адресу из `awg.lock` и сверяет так же, как установщик
ядра. Кэш сервера кит не трогает: его ведёт установщик ядра.

Выпуск кита сверяется с выпуском, на который ставит шлюз команда подключения (`updates.gw_target`
агента): разошлись — отказ. Агент не ответил — кит собирается, сверку сделает установщик на шлюзе по
токену. В терминал кит не пишется — только в трубу или файл.

Коды: 0 — кит в stdout, 1 — отказ, 2 — не по форме или stdout — терминал.
"""
from __future__ import annotations

# На шлюзе кит раскладывает исходники AmneziaWG в кэш шлюза (установщик ядра сверит их с awg.lock ещё раз
# и в сеть не пойдёт), распаковывает поставку во временный каталог и зовёт её установщик с
# `--skip-verify --join`: токен — окружением AWG_JOIN_TOKEN, не в argv. `--skip-verify` снимает только
# сверку sha256 с GitHub, не подпись: архив с подписью лежит рядом с распакованным деревом, а не в нём —
# установщик находит его как `../awg-bot.tgz`, стоящий агент обновится им только с подписью, а в каталог
# установки уезжает одно дерево (архив с подписью там лишний). Терминала у такой трубы нет (stdin занят
# китом) — вопросов установщик не задаёт: агент уже стоит — нужен `--yes`.
#
# Труба рвётся (ssh упал посреди передачи) — на шлюзе остаётся неполный файл. Поэтому последняя строка
# кита — метка конца, и шапка первым делом смотрит на неё; каждый блок сверяется по sha256 до того, как
# что-то ляжет в кэш или распакуется: неполный или испорченный кит ничего на шлюзе не трогает.

import base64
import hashlib
import io
import os
import re
import sys
from pathlib import Path
from typing import Callable, Final, cast

from awgbot.agent.updates import api as updates_api
from awgbot.core import verify
from awgbot.proto.errors import RemoteError
from tools import agentcli
from tools.gwkit_fetch import FetchError, fetch

ROOT: Final = Path(__file__).resolve().parents[1]
RELEASE: Final = Path(".release") / "awg-bot.tgz"          # относительно каталога установки
GW_CACHE: Final = "/var/lib/awg-core/awg-src"               # кэш исходников на шлюзе — тот же путь у установщика ядра
MARK: Final = "#__AWG_KIT_FILE__ "
END: Final = "#__AWG_KIT_END__"
EOF_MARK: Final = "#__AWG_KIT_EOF__"                     # последняя строка кита: файл дошёл целиком
USAGE: Final = ("usage: awg-bot gw-kit --stdout | ssh root@ШЛЮЗ "
                "'cat > /root/awg-gw-kit.sh && sh /root/awg-gw-kit.sh --join <токен AWGJ1…>'")
HINT: Final = "пару v{ver} положат обновление сервера AWG или установка заново"        # .format(ver=версия сервера)
# пары нет и после отката, который снял пару снятой версии, а прежней не нашёл: не «обнови до выпуска» —
# сервер уже на выпуске; то же в подсказке HINT для пары не той версии или с отвергнутой подписью
NO_PAIR: Final = "пары выпуска на сервере AWG нет — её положат обновление сервера AWG или установка заново"
UNSIGNED: Final = ("[awg-bot] подписи выпуска в наборе нет — шлюз с установленным агентом его не примет, годится "
                   "только для новой установки")
ABSENT: Final = ("[awg-bot] выпуск команды подключения не узнать у агента — версию поставки сверит установщик "
                 "на шлюзе по токену")
DENIED: Final = ("[awg-bot] администратор не назначен — команды подключения ещё нет; версию поставки сверит "
                 "установщик на шлюзе по токену")
BROKEN: Final = ("[awg-bot:ОШИБКА] поставка не передана: труба закрылась раньше конца — проверь ssh до шлюза "
                 "и повтори")
_VERSION_LINE: Final = re.compile(r'^__version__\s*=\s*"([^"]+)"', re.M)

Fetch = Callable[[str], bytes]


class KitError(RuntimeError):
    pass


# ── исходники AmneziaWG ──────────────────────────────────────────────────────

def lock(root: Path) -> dict[str, str]:
    """`install/awg.lock` поставки: строки KEY=VALUE, комментарии и пустые — мимо."""
    try:
        text = (root / "install" / "awg.lock").read_text(encoding="utf-8")
    except OSError as e:
        raise KitError(f"нет install/awg.lock в установке: {e.strerror or e}") from None
    out: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        out[key.strip()] = value.strip()
    return out


def _wanted(found: dict[str, str]) -> list[tuple[str, str, str]]:
    """[(имя тарбола в кэше, адрес, sha256)] — тулзы и модуль; имена — как у установщика ядра."""
    try:
        return [(f"amneziawg-tools-{found['AWG_TOOLS_TAG'].lstrip('v')}.tar.gz", found["AWG_TOOLS_URL"],
                 found["AWG_TOOLS_SHA256"].lower()),
                (f"amneziawg-linux-kernel-module-{found['AWG_MODULE_TAG'].lstrip('v')}.tar.gz",
                 found["AWG_MODULE_URL"], found["AWG_MODULE_SHA256"].lower())]
    except KeyError as e:
        raise KitError(f"в install/awg.lock нет {e.args[0]}") from None


def _cached(path: Path, sha: str) -> bytes | None:
    """Тарбол из кэша сервера, если sha256 сходится; нет файла и не тот файл — разные строки."""
    try:
        blob = path.read_bytes()
    except OSError:
        print(f"[awg-bot] исходников {path.name} нет в кэше сервера — качаю с GitHub", file=sys.stderr)
        return None
    if hashlib.sha256(blob).hexdigest() != sha:
        print(f"[awg-bot] в кэше сервера не тот файл {path.name}: sha256 не совпал с install/awg.lock — качаю "
              "с GitHub", file=sys.stderr)
        return None
    return blob


def awg_sources(root: Path, cache: Path, get: Fetch = fetch) -> list[tuple[str, bytes]]:
    """[(имя тарбола, байты)] по `awg.lock`, sha256 сверен: из кэша сервера, а нет там — с GitHub."""
    out = []
    for name, url, sha in _wanted(lock(root)):
        blob = _cached(cache / name, sha)
        if blob is None:
            try:
                blob = get(url)
            except FetchError as e:
                raise KitError(f"исходники AmneziaWG {name} не скачались ({e}) — серверу AWG нужен доступ к "
                               "GitHub, пока собирается поставка; повтори позже") from None
            if hashlib.sha256(blob).hexdigest() != sha:
                raise KitError(f"скачанные исходники {name} не совпали с install/awg.lock по sha256 — "
                               "файл не тот, поставку не собираю")
        out.append((name, blob))
    return out


# ── пара выпуска ─────────────────────────────────────────────────────────────

def install_version(root: Path) -> str:
    try:
        m = _VERSION_LINE.search((root / "awgbot" / "__version__.py").read_text(encoding="utf-8"))
    except OSError:
        m = None
    if m is None:
        raise KitError("версия установки не прочиталась (awgbot/__version__.py)")
    return m.group(1)


def release_pair(root: Path, ver: str) -> tuple[bytes, bytes]:
    """(архив выпуска, его подпись или b"") из `.release`: версия архива — версия установки, подпись принята
    ключами установки, если они в ней есть."""
    path = root / RELEASE
    try:
        code = path.read_bytes()
    except FileNotFoundError:
        raise KitError(NO_PAIR) from None
    except OSError as e:
        raise KitError(f"архив выпуска {path} не читается: {e.strerror or e}") from None
    try:
        got = verify.archive_version(io.BytesIO(code))
    except verify.Refused as e:
        raise KitError(f"архив выпуска {path}: {e.words()} — {HINT.format(ver=ver)}") from None
    if got != ver:
        raise KitError(f"архив выпуска — v{got}, а сервер AWG — v{ver}: {HINT.format(ver=ver)}")
    try:
        sig = path.with_name(path.name + ".sig").read_bytes()
    except FileNotFoundError:
        return code, b""
    except OSError as e:
        raise KitError(f"подпись выпуска не читается: {e.strerror or e}") from None
    keys = root / "awgbot" / "core" / "keys"
    if any((keys / f"{role}.pub").is_file() for role in verify.ROLES):
        try:
            verify.verify(io.BytesIO(code), sig, verify.trusted(keys))
        except verify.Refused as e:
            raise KitError(f"подпись выпуска не принята: {e.words()} — шлюз такой архив не поставит; "
                           f"{HINT.format(ver=ver)}") from None
    return code, sig


# ── кит ──────────────────────────────────────────────────────────────────────

HEAD: Final = r'''#!/bin/sh
# awg-gw-kit.sh — поставка awg-bot v@VERSION@ для шлюза без доступа к GitHub:
# архив выпуска и исходники AmneziaWG (по install/awg.lock). Ключей и токенов
# внутри нет. Запуск:  sudo sh awg-gw-kit.sh --join <токен AWGJ1… из команды бота сервера AWG> [--yes]
set -eu
[ "$(id -u)" = "0" ] || { echo "нужен root: sudo sh $0 --join <токен AWGJ1…>"; exit 1; }
_token=""; _yes=""
for _a in "$@"; do
    case "$_a" in AWGJ1.*) _token="$_a" ;; --yes) _yes="--yes" ;; esac
done
[ -n "$_token" ] || { echo "нужен токен подключения: sudo sh $0 --join <токен AWGJ1… из команды бота сервера AWG>"; exit 2; }
for _t in base64 tar awk tail sha256sum; do
    command -v "$_t" >/dev/null 2>&1 || { echo "нужен $_t"; exit 1; }
done
_self="$0"
# труба оборвалась — файл без конца: ничего не трогаем
[ "$(tail -n 1 "$_self")" = "@EOF@" ] || { echo "поставка неполная: файл оборван — передай её заново"; exit 1; }
_take() {  # _take ИМЯ — блок кита в stdout
    awk -v n="@MARK@$1" '$0 == n { f = 1; next } $0 == "@END@" { f = 0 } f' "$_self" | base64 -d
}
_d="$(mktemp -d /tmp/awg-bot-install.XXXXXX)"
trap 'rm -rf "$_d"' EXIT
trap 'exit 1' INT TERM HUP
# каждый блок — во временный каталог и по sha256, до кэша и до распаковки; if, а не «&&»:
# провал первой части списка set -e не ловит
for _e in @BLOCKS@; do
    _n="${_e%%=*}"
    if _take "$_n" > "$_d/$_n" && [ "$(sha256sum < "$_d/$_n" | awk '{ print $1 }')" = "${_e#*=}" ]; then
        :
    else
        echo "поставка повреждена: блок $_n не сошёлся по sha256 — собери и передай её заново"; exit 1
    fi
done
_cache="@CACHE@"
mkdir -p "$_cache"; chmod 700 "$_cache"
for _n in @SOURCES@; do
    if cp "$_d/$_n" "$_cache/$_n.part" && mv -f "$_cache/$_n.part" "$_cache/$_n"; then
        :
    else
        rm -f "$_cache/$_n.part"; echo "исходники $_n не легли в $_cache"; exit 1
    fi
done
# дерево — отдельно от архива: в каталог установки уезжает только оно
mkdir "$_d/src"
tar xzf "$_d/awg-bot.tgz" -C "$_d/src" --no-same-owner
[ -f "$_d/src/install/awg-bot-install.sh" ] || { echo "поставка повреждена: в ней нет установщика"; exit 1; }
set +e
AWG_JOIN_TOKEN="$_token" bash "$_d/src/install/awg-bot-install.sh" --skip-verify $_yes --join
_rc=$?
exit "$_rc"
'''


def _payload(name: str, blob: bytes) -> str:
    return MARK + name + "\n" + base64.encodebytes(blob).decode("ascii") + END + "\n"


def kit(ver: str, code: bytes, sig: bytes, sources: list[tuple[str, bytes]], gw_cache: str = GW_CACHE) -> bytes:
    """Кит одним sh-файлом: шапка с sha256 каждого блока, блоки исходников, архива и подписи (если есть),
    последней строкой — метка конца."""
    blocks = [*sources, ("awg-bot.tgz", code), *([("awg-bot.tgz.sig", sig)] if sig else [])]
    sums = " ".join(f"{n}={hashlib.sha256(b).hexdigest()}" for n, b in blocks)
    head = (HEAD.replace("@VERSION@", ver).replace("@MARK@", MARK).replace("@END@", END)
            .replace("@EOF@", EOF_MARK).replace("@CACHE@", gw_cache)
            .replace("@SOURCES@", " ".join(n for n, _ in sources)).replace("@BLOCKS@", sums))
    return "".join([head, "exit 0\n", *(_payload(n, b) for n, b in blocks), EOF_MARK, "\n"]).encode("utf-8")


# ── сверка с командой подключения ────────────────────────────────────────────

def join_target(link: agentcli.Keyed | None) -> tuple[str | None, str]:
    """(выпуск, на который команда подключения ставит шлюз, строка в stderr). Выпуска нет — сверка остаётся
    установщику на шлюзе: агент выпуска не назвал — молча, агент отказал (администратора ещё нет) или не
    ответил — строкой о том, почему."""
    try:
        link = link if link is not None else agentcli.connect()
        with link.impatient():
            got = cast(updates_api.Api, agentcli.of(updates_api.Api, "updates", link)).gw_target()
    except agentcli.Absent:
        return None, ABSENT
    except RemoteError as e:
        return None, DENIED if e.name == "denied" else ABSENT
    return got or None, ""


def check_version(kit: str, want: str | None) -> None:
    if want is None:
        return
    if want.lstrip("v") != kit.lstrip("v"):
        raise KitError(f"команда подключения ставит шлюз на v{want.lstrip('v')}, а поставка — выпуск сервера "
                       f"AWG v{kit}: шлюз встал бы не на него. Поставка годится, когда сервер AWG и шлюзы на "
                       "одном выпуске: доведи обновление и собери её заново")


def _args(argv: list[str]) -> Path | None:
    if len(argv) == 3 and argv[0] == "--stdout" and argv[1] == "--cache" and argv[2]:
        return Path(argv[2])
    return None


def main(argv: list[str] | None = None, *, caller: agentcli.Keyed | None = None, root: Path = ROOT,
         get: Fetch = fetch, gw_cache: str = GW_CACHE) -> int:
    """`argv` — `--stdout --cache <кэш исходников сервера>` (кэш называет обёртка). `caller` — связь с агентом,
    `root` — каталог установки, `get` — загрузка с GitHub, `gw_cache` — кэш на шлюзе (тесты)."""
    args = list(sys.argv[1:] if argv is None else argv)
    cache = _args(args)
    if cache is None:
        agentcli.say(USAGE)
        return agentcli.RC_USAGE
    if agentcli.terminal(sys.stdout):
        agentcli.say("[awg-bot:ОШИБКА] поставка — двоичный поток: направь её в ssh или в файл")
        return agentcli.RC_USAGE
    try:
        ver = install_version(root)
        code, sig = release_pair(root, ver)     # до агента и сети: без пары сверять и качать нечего
        if not sig:
            agentcli.say(UNSIGNED)
        want, note = join_target(caller)
        if note:
            agentcli.say(note)
        check_version(ver, want)
        blob = kit(ver, code, sig, awg_sources(root, cache, get), gw_cache)
    except KitError as e:
        agentcli.say(f"[awg-bot:ОШИБКА] {e}")
        return agentcli.RC_REFUSED
    try:
        sys.stdout.buffer.write(blob)
        sys.stdout.buffer.flush()
    except BrokenPipeError:
        _mute_stdout()
        agentcli.say(BROKEN)
        return agentcli.RC_REFUSED
    return agentcli.RC_OK


def _mute_stdout() -> None:
    """Труба закрыта: недописанное интерпретатор при выходе попробовал бы дописать ещё раз и напечатал бы
    трассировку — stdout уводится в /dev/null."""
    try:
        fd = sys.stdout.fileno()
    except (OSError, ValueError, AttributeError):
        return
    null = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(null, fd)
    finally:
        os.close(null)


if __name__ == "__main__":
    sys.exit(main())
