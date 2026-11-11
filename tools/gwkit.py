#!/usr/bin/env python3
"""
tools/gwkit.py — `awg-bot gw-kit --stdout` на сервере AWG: поставка для
шлюза без доступа к GitHub.

    python -m tools.gwkit --stdout                    кит одним sh-файлом — в stdout
    python -m tools.gwkit --stdout <awg-bot.tgz>      то же, но код — архив выпуска с его подписью

Без аргумента код — архив выпуска, которым ставилась эта версия сервера, если
обновление его сохранило (`<каталог установки>/.release/awg-bot.tgz` и
`awg-bot.tgz.sig` рядом); пары нет или она не подошла (другая версия, подпись
не принята ключами установки) — код собирается из установки.

Внутри — код агента той же версии, что у сервера (util/dist: тот же состав,
что у выпуска), и исходники AmneziaWG из кэша сервера
(/var/lib/awg-bot/awg-src, их туда кладёт awg-kernel-install.sh) — ровно те,
что прибиты к поставке install/awg.lock, со сверкой sha256. Ни ключей, ни
токенов, ни адресов в ките нет: трубу можно гнать через любой компьютер.
Подключение — той же командой из бота сервера и тем же кодом:

    sudo awg-bot gw-kit --stdout | ssh root@ШЛЮЗ \\
        'cat > /root/awg-gw-kit.sh && sh /root/awg-gw-kit.sh --join <токен AWGJ1…>'

На шлюзе кит раскладывает исходники AmneziaWG в тот же кэш (установщик ядра
сверит их с awg.lock ещё раз и в сеть не пойдёт), распаковывает поставку во
временный каталог и зовёт её установщик с `--skip-verify --join`, токен —
окружением AWG_JOIN_TOKEN, не в argv (своя сборка: sha256 выпуска к ней не
подходит). Передаётся только токен
`AWGJ1.…` из команды бота: вся строка с `| sudo bash` в кавычках не
сработает. Терминала у такой трубы нет (stdin занят китом) — вопросов
установщик не задаёт: агент уже стоит — нужен `--yes`.

Кит везёт код сервера, а команда подключения называет выпуск набора
(_gwjoin_version): разошлись — отказ на сервере (check_version), и тем же
отказом установщик на шлюзе, если версия поставки не та, что в токене.
Исходников AmneziaWG нет в кэше или sha256 не совпал — отказ с подсказкой
`awg-bot awg install`. В терминал кит не пишется — только в трубу или файл.

Подпись выпуска. Код, собранный из установки, — не архив выпуска (другой tar,
другое время): подпись выпуска к нему не подходит, и агент с ключами подписи
обновиться им не даст (`awg-bot update` на шлюзе откажет: подписи нет). Для
такого шлюза кит собирается из архива выпуска: `--stdout <awg-bot.tgz>` — архив
той же версии, что у сервера; файл `<awg-bot.tgz>.sig` рядом с ним кладётся в
кит и на шлюзе ложится рядом с архивом — его и проверяет `awg-bot update`
стоящего агента. Здесь подпись сверяется заранее ключами этой установки (если
они в ней есть): кит с подписью, которую шлюз отвергнет, не собирается.
`--skip-verify`, с которым кит зовёт установщик, снимает только сверку sha256 с
GitHub, не подпись. Сохранённая обновлением пара (`.release`) идёт тем же путём
и с теми же сверками, только её отказ — не отказ кита: код берётся из установки.
"""
from __future__ import annotations

import base64
import hashlib
import io
import sys
from pathlib import Path

SRC_CACHE = Path("/var/lib/awg-bot/awg-src")
SAVED_RELEASE = Path(".release") / "awg-bot.tgz"       # относительно каталога установки; кладёт `awg-bot update`
MARK = "#__AWG_KIT_FILE__ "
END = "#__AWG_KIT_END__"


class KitError(RuntimeError):
    pass


def _lock(root: Path) -> dict:
    """install/awg.lock поставки: KEY=VALUE."""
    from awgbot.util import kvfile
    try:
        text = (root / "install" / "awg.lock").read_text(encoding="utf-8")
    except OSError as e:
        raise KitError(f"нет install/awg.lock в установке: {e}")
    return kvfile.parse(text)


def awg_sources(root: Path, cache: Path = SRC_CACHE) -> list[tuple[str, bytes]]:
    """[(имя тарбола в кэше, байты)] — модуль и тулзы по awg.lock, sha256 сверен."""
    lock = _lock(root)
    want = []
    try:
        want.append((f"amneziawg-tools-{lock['AWG_TOOLS_TAG'].lstrip('v')}.tar.gz", lock["AWG_TOOLS_SHA256"]))
        want.append((f"amneziawg-linux-kernel-module-{lock['AWG_MODULE_TAG'].lstrip('v')}.tar.gz",
                     lock["AWG_MODULE_SHA256"]))
    except KeyError as e:
        raise KitError(f"в awg.lock нет {e}")
    out = []
    for name, sha in want:
        try:
            blob = (cache / name).read_bytes()
        except OSError:
            raise KitError(f"исходников AmneziaWG нет в кэше сервера ({cache / name}) — "
                           "собери ядро на сервере: sudo awg-bot awg install")
        if hashlib.sha256(blob).hexdigest() != sha.lower():
            raise KitError(f"{name} в кэше сервера не совпал с awg.lock по sha256 — "
                           "пересобери ядро на сервере: sudo awg-bot awg install")
        out.append((name, blob))
    return out


def _payload(name: str, blob: bytes) -> str:
    return MARK + name + "\n" + base64.encodebytes(blob).decode("ascii") + END + "\n"


HEAD = r'''#!/bin/sh
# awg-gw-kit.sh — поставка awg-bot v{version} для шлюза без доступа к GitHub:
# код агента и исходники AmneziaWG (по install/awg.lock). Ключей и токенов
# внутри нет. Запуск:  sudo sh awg-gw-kit.sh --join <токен AWGJ1… из команды бота сервера AWG> [--yes]
set -eu
[ "$(id -u)" = "0" ] || {{ echo "нужен root: sudo sh $0 --join <токен AWGJ1…>"; exit 1; }}
_token=""; _yes=""
for _a in "$@"; do
    case "$_a" in AWGJ1.*) _token="$_a" ;; --yes) _yes="--yes" ;; esac
done
[ -n "$_token" ] || {{ echo "нужен токен подключения: sudo sh $0 --join <токен AWGJ1… из команды бота сервера AWG>"; exit 2; }}
for _t in base64 tar awk; do
    command -v "$_t" >/dev/null 2>&1 || {{ echo "нужен $_t"; exit 1; }}
done
_self="$0"
_take() {{  # _take ИМЯ — блок кита в stdout
    awk -v n="{mark}$1" '$0 == n {{ f = 1; next }} $0 == "{end}" {{ f = 0 }} f' "$_self" | base64 -d
}}
_cache="{cache}"
mkdir -p "$_cache"; chmod 700 "$_cache"
for _n in {sources}; do
    # if, а не «&&»: провал первой части списка set -e не ловит — битый блок
    # молча оставлял кэш без исходников, и сборка ядра шла бы за ними в сеть
    if _take "$_n" > "$_cache/$_n.part" && [ -s "$_cache/$_n.part" ]; then
        mv -f "$_cache/$_n.part" "$_cache/$_n"
    else
        rm -f "$_cache/$_n.part"
        echo "поставка повреждена: исходники $_n не распаковались"; exit 1
    fi
done
_d="$(mktemp -d /tmp/awg-bot-install.XXXXXX)"
trap 'rm -rf "$_d"' EXIT
_take awg-bot.tgz > "$_d/awg-bot.tgz"
tar xzf "$_d/awg-bot.tgz" -C "$_d" --no-same-owner
{keep}
[ -f "$_d/install/awg-bot-install.sh" ] || {{ echo "поставка повреждена: в ней нет установщика"; exit 1; }}
set +e
AWG_JOIN_TOKEN="$_token" bash "$_d/install/awg-bot-install.sh" --skip-verify $_yes --join
_rc=$?
exit "$_rc"
'''


# Архив из установки шлюзу после распаковки не нужен. Архив выпуска с подписью
# остаётся рядом с распакованным: установщик найдёт его там и, если агент уже
# стоит, отдаст `awg-bot update` вместе с подписью.
_KEEP_PLAIN = 'rm -f "$_d/awg-bot.tgz"'
_KEEP_SIGNED = ('_take awg-bot.tgz.sig > "$_d/awg-bot.tgz.sig"\n'
                '[ -s "$_d/awg-bot.tgz.sig" ] || { echo "поставка повреждена: подпись выпуска не распаковалась"; exit 1; }')


def release_code(release: Path, root: Path, ver: str) -> tuple[bytes, bytes]:
    """(архив выпуска, его подпись или b"") для кита: версия архива — версия
    установки; подпись (`<архив>.sig` рядом) сверена ключами установки, если
    они в ней есть."""
    from awgbot.core import verify
    try:
        code = release.read_bytes()
    except OSError as e:
        raise KitError(f"архив выпуска не читается: {e.strerror or e}")
    try:
        got = verify.archive_version(io.BytesIO(code))
    except verify.Refused as e:
        raise KitError(f"{release}: {e.words()}")
    if got != ver:
        raise KitError(f"архив выпуска — v{got}, а сервер AWG — v{ver or '?'}: поставка для шлюза собирается "
                       "из выпуска той же версии")
    try:
        sig = release.with_name(release.name + ".sig").read_bytes()
    except FileNotFoundError:
        return code, b""
    except OSError as e:
        raise KitError(f"подпись выпуска не читается: {e.strerror or e}")
    keys = root / "awgbot" / "core" / "keys"
    if (keys / "main.pub").is_file():
        try:
            verify.verify(io.BytesIO(code), sig, verify.trusted(keys))
        except verify.Refused as e:
            raise KitError(f"подпись выпуска не принята: {e.words()} — шлюз такой архив не поставит")
    return code, sig


def saved_release(root: Path, ver: str) -> tuple[bytes, bytes] | None:
    """(архив, подпись или b"") из пары, сохранённой обновлением, — если она есть
    и годится: версия архива — версия установки, подпись принята её ключами.
    Не годится — None со строкой причины в stderr: кит соберётся из кода."""
    path = root / SAVED_RELEASE
    if not path.is_file():
        return None
    try:
        return release_code(path, root, ver)
    except KitError as e:
        print(f"[awg-bot] сохранённый архив выпуска не подошёл ({e}) — код поставки собирается из установки",
              file=sys.stderr)
        return None


def build(root: Path | None = None, cache: Path = SRC_CACHE, release: Path | None = None) -> bytes:
    """Кит одним sh-файлом. `release` — архив выпуска вместо кода из установки
    (с подписью `<архив>.sig`, если она рядом); без него — пара, сохранённая
    обновлением, если годится (saved_release), иначе код установки."""
    from awgbot.util import dist
    root = (root or dist.install_root()).resolve()
    sources = awg_sources(root, cache)
    ver = ""
    try:
        import re
        m = re.search(r'__version__\s*=\s*"([^"]+)"', (root / "awgbot" / "__version__.py").read_text(encoding="utf-8"))
        ver = m.group(1) if m else ""
    except OSError:
        pass
    sig = b""
    saved = saved_release(root, ver) if release is None else None
    if release is not None:
        code, sig = release_code(release, root, ver)
    elif saved is not None:
        code, sig = saved
    else:
        try:
            code = dist.archive(root)
        except dist.DistError as e:
            raise KitError(str(e))
    head = HEAD.format(version=ver or "?", mark=MARK, end=END, cache=str(cache),
                       sources=" ".join(name for name, _ in sources),
                       keep=_KEEP_SIGNED if sig else _KEEP_PLAIN)
    body = [head, "exit 0\n"]
    body += [_payload(name, blob) for name, blob in sources]
    body.append(_payload("awg-bot.tgz", code))
    if sig:
        body.append(_payload("awg-bot.tgz.sig", sig))
    return "".join(body).encode("utf-8")


def join_version() -> str:
    """Выпуск, который назовёт токен команды подключения: версия агента в
    выпуске набора, без набора — версия сервера; база не читается — пусто
    (сверка остаётся установщику на шлюзе). База прежней схемы (новый код до
    первого старта службы) — тоже пусто: выпуск набора в ней не прочитать, а
    «набора нет» по пустым таблицам владельцев было бы догадкой."""
    from awgbot.common import config
    if not Path(config.DB_PATH).exists():
        return ""
    try:
        from awgbot.domain.services import Services
        from awgbot.infra.db import Database
        db = Database(config.DB_PATH)
        if db.state_former():
            return ""
        return Services(db)._gwjoin_version()
    except Exception:                                     # noqa: BLE001
        return ""


def check_version(kit: str, want: str) -> None:
    """Кит везёт код сервера: команда подключения называет другой выпуск (набор
    ведёт шлюзы на свою версию агента) — шлюз встал бы не на неё (flow-5)."""
    if want and kit and want != kit:
        raise KitError(f"команда подключения ставит агента v{want} (версия сервера AWG), а поставка для шлюза "
                       f"собирается из кода сервера v{kit} — шлюз встал бы не на неё. Поставка годится, когда "
                       "сервер AWG и шлюзы на одной версии: доведи обновление и собери её заново")


def main(argv: list[str]) -> int:
    if argv[:1] != ["--stdout"] or len(argv) > 2:
        print("usage: awg-bot gw-kit --stdout [<архив выпуска awg-bot.tgz>] | ssh root@ШЛЮЗ "
              "'cat > /root/awg-gw-kit.sh && sh /root/awg-gw-kit.sh --join <токен AWGJ1…>'", file=sys.stderr)
        return 2
    release = Path(argv[1]) if len(argv) == 2 else None
    if sys.stdout.isatty():
        print("[awg-bot:ОШИБКА] поставка — двоичный поток: направь её в ssh или в файл", file=sys.stderr)
        return 2
    try:
        from awgbot.common import config
        check_version(str(config.INSTALLED_VERSION).lstrip("v"), join_version())
        blob = build(release=release)
    except KitError as e:
        print(f"[awg-bot:ОШИБКА] {e}", file=sys.stderr)
        return 1
    sys.stdout.buffer.write(blob)
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
