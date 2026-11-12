#!/usr/bin/env bash
#
# build_release.sh — сборка поставок из репозитория. DEV-инструмент, в поставки
# НЕ входит.
#
# Формат — tar.gz (нативно для Linux, распаковка без доп. софта: tar+gzip есть
# на любом образе; unzip — нет). На продукт — ОДИН артефакт: внутри и код, и
# установщик. Два файла рядом означали «скачай оба и не перепутай версии»;
# теперь поставка неделима, и установка — одна команда.
#
# Артефакты (в ./dist по умолчанию):
#   awg-bot.tgz          продукт целиком: код, установщик, скрипты обвязки
#                        (файла юнита нет — его пишет install_unit в awg-bot.sh;
#                        состав синхронно с _ENTRIES в awgbot/util/dist.py)
#   awg-bot-release.json метаданные релиза (адресаты, минимумы, поколение ядра,
#                        условия на версию другой роли) — второй ассет релиза:
#                        копия docs/releases/v<версия>.json после проверки схемы,
#                        версии и поколения ядра (install/awg.lock); его пишет выпуск через
#                        tools/release_meta.py (docs/RELEASING.md §4). Нет файла
#                        у версии с 3.3.0 — сборка останавливается; локальной
#                        сборке без выпуска — AWG_BUILD_LOCAL=1 (артефакта нет)
#   awg-bot.tgz.sig      подпись поставки (третий ассет релиза): ed25519 над версией и
#                        sha256 архива основным ключом из связки ключей сборщика
#                        (tools/release_sign.py); проверяет установленная поставка
#                        (awgbot/core/verify.py). Нет ключей в поставке
#                        (awgbot/core/keys/main.pub) — подпись не собирается;
#                        AWG_BUILD_UNSIGNED=1 — сборка без подписи по явному слову
#   awg-bot-project.tgz  полный проект для разработки (с тестами; без .git,
#                        данных и локальных окружений)
#
# Запуск:  ./build_release.sh [OUT_DIR]
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-$ROOT/dist}"
mkdir -p "$OUT"
log() { printf '\033[0;36m[build]\033[0m %s\n' "$*"; }

_stage_copy() {  # _stage_copy SRC DEST_DIR — копия без питон-кэша
    local src="$1" dest="$2"; mkdir -p "$dest"; cp -r "$ROOT/$src" "$dest/"
    find "$dest" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
    find "$dest" -name '*.pyc' -delete 2>/dev/null || true
}
# Сборка на macOS кладёт в архив расширенные атрибуты (com.apple.provenance и
# т.п.), а GNU tar на целевом Linux их не понимает и сыплет «Ignoring unknown
# extended header keyword» на каждый файл. Распаковке это не мешает, но админ
# видит стену предупреждений при штатном обновлении. Флаги есть только у bsdtar,
# поэтому подставляем их, лишь если поддерживаются.
TAR_FLAGS=""
for _f in --no-xattrs --no-mac-metadata; do
    tar "$_f" -cf /dev/null -T /dev/null 2>/dev/null && TAR_FLAGS="$TAR_FLAGS $_f"
done
# Владелец в архиве — root. tar от root распаковывает с владельцем из архива,
# и код в /opt получал бы uid машины, где собрали: на хосте с таким же uid он
# был бы доступен на запись чужому пользователю. GNU и bsdtar — разные флаги.
if tar --owner=0 --group=0 -cf /dev/null -T /dev/null 2>/dev/null; then
    TAR_FLAGS="$TAR_FLAGS --owner=0 --group=0"
elif tar --uid 0 --gid 0 -cf /dev/null -T /dev/null 2>/dev/null; then
    TAR_FLAGS="$TAR_FLAGS --uid 0 --gid 0"
fi

_targz() {  # _targz STAGE_DIR OUT_TGZ — собрать во временном, затем копировать
    local tmp; tmp="$(mktemp -u).tgz"
    ( cd "$1" && tar $TAR_FLAGS -czf "$tmp" . ); cp -f "$tmp" "$2"; rm -f "$tmp"
}
_count() { tar tzf "$1" | grep -vc '/$'; }

# ── продукт: бот (единственный артефакт awg-bot.tgz, установщик внутри) ──────
build_bot() {
    local s; s="$(mktemp -d)"
    # корень архива («./») — 0755, а не 0700 от mktemp: раскладка кода (cp -a корня) переносит его
    # режим на каталог установки, а в него своим пользователем заходит гостевой экземпляр
    chmod 0755 "$s"
    for p in awgbot tools conf; do _stage_copy "$p" "$s"; done
    rm -f "$s/tools/release_meta.py" "$s/tools/release_sign.py"      # инструменты выпуска — не поставка
    mkdir -p "$s/install"
    # ВСЕ скрипты install, включая бутстрап: поставка — ОДИН архив, установщик
    # едет внутри него (docs/ROADMAP.md, п.8). Именно все, а не перечисление по
    # маскам: перечисление молча пропускает новый скрипт, и админ получает код
    # фичи без половины, которой её разворачивают. Ровно так
    # awg-host-migrate.sh не доехал до сервера.
    for _f in "$ROOT"/install/*.sh; do
        # install -m 0755, а не cp: cp тащит режим исходника, и скрипт с забытым
        # битом исполнения уезжает в поставку нерабочим. Ровно так один из скриптов
        # доехал до сервера как -rw------- и отвечал «command not found» в момент,
        # когда им закрывают SSH.
        install -m 0755 "$_f" "$s/install/"
    done
    # части awg-bot.sh: он читает их при разборе, сами не запускаются
    mkdir -p "$s/install/lib"
    for _f in "$ROOT"/install/lib/*.sh; do install -m 0644 "$_f" "$s/install/lib/"; done
    # Манифест версии AmneziaWG — не скрипт, но без него установщику нечего
    # ставить: версия ядра прибита к поставке (docs/ROADMAP.md, п.8).
    install -m 0644 "$ROOT/install/awg.lock" "$s/install/"
    install -m 0644 "$ROOT/install/gw-wg-allow.list" "$s/install/"   # белые списки конфигов канала: читают wgconf и скрипт обвязки
    install -m 0755 "$ROOT/awg-bot.sh" "$s/"                        # единый инструмент — в корне
    install -m 0755 "$ROOT/run.sh" "$s/"                            # форграунд-запуск, документирован как ./run.sh
    cp "$ROOT/requirements.txt" "$ROOT/.env.example" "$s/"         # юнит пишет install_unit, файла в поставке нет
    cp "$ROOT/docs/README-bot.md" "$s/README.md"
    _targz "$s" "$OUT/awg-bot.tgz"; rm -rf "$s"
    log "awg-bot.tgz: $(_count "$OUT/awg-bot.tgz") файлов (установщик внутри: install/awg-bot-install.sh)"
}

# ── подпись поставки: третий ассет ──────────────────────────────────────────
build_sig() {
    local py
    # ключей в поставке ещё нет — подписывать нечем и проверять некому: установленная поставка
    # без ключей подпись не проверяет (переходное состояние: сверка sha256 с выпуском, как прежде)
    if [ ! -f "$ROOT/awgbot/core/keys/main.pub" ]; then
        rm -f "$OUT/awg-bot.tgz.sig"              # подпись прошлой сборки в каталоге — не от этого архива
        log "awg-bot.tgz.sig: ключей подписи в поставке нет (awgbot/core/keys/main.pub) — подпись не собрана"
        return 0
    fi
    if [ "${AWG_BUILD_UNSIGNED:-0}" = "1" ]; then
        rm -f "$OUT/awg-bot.tgz.sig"
        log "awg-bot.tgz.sig: AWG_BUILD_UNSIGNED=1 — архив БЕЗ подписи: поставится только руками, с явным флагом"
        return 0
    fi
    py="${PYTHON:-$ROOT/.venv/bin/python}"; [ -x "$py" ] || py=python3
    # подпись основным ключом из связки ключей; инструмент сам проверяет её тем же модулем, что и поставка
    ( cd "$ROOT" && "$py" -m tools.release_sign sign "$OUT/awg-bot.tgz" ) || exit 1
}

# ── метаданные релиза: второй ассет рядом с поставкой ───────────────────────
build_meta() {
    local ver src py
    ver="$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' "$ROOT/awgbot/__version__.py")"
    src="$ROOT/docs/releases/v$ver.json"
    if [ ! -f "$src" ]; then
        # релизы до 3.3.0 метаданных не имеют; локальная сборка — по явному слову
        if [ "${AWG_BUILD_LOCAL:-0}" = "1" ] || [ "$(printf '%s\n3.3.0\n' "$ver" | sort -V | head -1)" != "3.3.0" ]; then
            rm -f "$OUT/awg-bot-release.json"     # метаданные прошлой сборки в каталоге — не от этой версии
            log "awg-bot-release.json: нет docs/releases/v$ver.json — артефакт не собран"
            return 0
        fi
        printf 'build_release.sh: нет docs/releases/v%s.json — его пишет tools/release_meta.py (docs/RELEASING.md §4)\n' "$ver" >&2
        exit 1
    fi
    py="${PYTHON:-$ROOT/.venv/bin/python}"; [ -x "$py" ] || py=python3
    # схема как у бота, версия — эта сборка, поколение — install/awg.lock
    ( cd "$ROOT" && "$py" -m tools.release_meta --check "$src" --expect-version "$ver" ) || exit 1
    install -m 0644 "$src" "$OUT/awg-bot-release.json"
    log "awg-bot-release.json: метаданные v$ver"
}

# ── полный проект (dev) ──────────────────────────────────────────────────────
build_project() {
    # Ровно то, что в репозитории (git archive): окружения, кэши и служебные
    # файлы разработки в архив не попадают, каким бы именем они ни назывались
    ( cd "$ROOT" && git archive --format=tar.gz --prefix=./ -o "$OUT/awg-bot-project.tgz" HEAD )
    log "awg-bot-project.tgz: $(_count "$OUT/awg-bot-project.tgz") файлов"
}

build_bot
build_sig
build_meta
build_project
log "готово → $OUT"
