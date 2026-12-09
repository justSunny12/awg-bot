#!/usr/bin/env bash
#
# awg-kernel-install.sh — AmneziaWG ровно той версии, что прибита к поставке
# (install/awg.lock). Модуль ядра и amneziawg-tools, ТОЛЬКО из исходников.
#
# ЗАЧЕМ НЕ PPA. Пакет из репозитория обновляется apt'ом вместе со всем
# остальным, и однажды ядро awg уезжает вперёд бота: пользователи прежнего
# поколения перестают ходить, а никто не понимает почему. Версия awg —
# часть поставки, и меняет её только поставка (docs/ROADMAP.md, п.8).
#
# DKMS-ДЕРЕВО ПОД ВЕРСИЕЙ. Апстримный dkms.conf объявляет PACKAGE_VERSION
# "1.0.0" для всех сборок, из-за чего дерево одно и новая установка затирает
# старую. Здесь дерево кладётся в /usr/src/amneziawg-<версия> с настоящей
# версией в dkms.conf: сборки сосуществуют, откат на прежний тег возможен, а
# при смене ядра через apt DKMS пересобирает модуль сам. Сборка — явным
# перебором ВСЕХ установленных ядер: `dkms install` без -k ставит только под
# текущее, и загрузка в другое ядро оставила бы хост без awg.
#
# ТОЖДЕСТВО ВЕДЁТСЯ ПО ТЕГУ. Апстрим не бампает version.h: теги v3.1.20260812,
# …0827, …0828, …0906 все рапортуют «3.1.20260812». Сверять установленное по
# `modinfo -F version` значит не отличать их совсем — и молча пропускать смену
# тега в манифесте, ради которой всё и затевалось. Поэтому собранный тег
# пишется в состояние хоста (/etc/awg-bot/awg.state) и сверяется с манифестом,
# а строка версии остаётся для показа.
#
# «Работает ли то, что собрано» — по srcversion: это хеш исходников, и у него
# разные значения там, где строка версии одинакова. Сравнивается загруженный
# (/sys/module/amneziawg/srcversion) с лежащим на диске (modinfo -F srcversion).
#
# ИДЕМПОТЕНТНО: тег совпал с манифестом — ничего не собираем; только тарболы
# манифеста, которых нет в кэше исходников, докачиваются (их берёт набор шлюза
# `awg-bot gw-kit`; отказ сети — предупреждение, «уже собран» остаётся успехом).
#
# Использование (root):
#   awg-kernel-install.sh status      что стоит, что в манифесте; код 3 — расходятся
#   awg-kernel-install.sh install     довести до манифеста (ставит зависимости apt:
#                                     apt-get update, ожидание замка dpkg до 120 с;
#                                     заголовки ядра на Raspberry Pi OS — пакетом
#                                     варианта linux-headers-rpi-v8/-2712, он тянет
#                                     их и к следующим ядрам; на Debian/Ubuntu —
#                                     linux-headers-<release>, затем метапакет
#                                     архитектуры);
#                                     модуль раньше тулз, и под каждым ядром новый
#                                     собирается ДО снятия прежней версии: отказ
#                                     сборки оставляет прежний модуль и тулзы
#   awg-kernel-install.sh reload      загрузить установленный модуль вместо
#                                     работающего: ВСЕ awg-интерфейсы вниз и вверх;
#                                     отказ rmmod/modprobe — интерфейсы вверх на
#                                     прежнем модуле, затем ошибка
#   awg-kernel-install.sh prune       убрать сборки ПРЕЖНИХ тегов из DKMS и /usr/src;
#                                     отказывается, пока работает не то, что собрано;
#                                     после переезда профилей его запускает core
#                                     по просьбе бота (группа host, манифест — его константа)
#   awg-kernel-install.sh plan        показать, что сделал бы install
#
# Окружение: AWG_LOCK — путь к манифесту (по умолчанию рядом со скриптом).
set -euo pipefail

SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AWG_LOCK="${AWG_LOCK:-$SELF_DIR/awg.lock}"
# Кэш исходников — тарболы, распаковка и сборка — в каталоге root (тот же путь, что SRC_CACHE_DIR в
# awg-bot.sh): root качает сюда, сверяет sha256 и собирает из распакованного модуль ядра и тулзы, и
# каталог, куда может писать часть, дал бы ей подменить код между сверкой и сборкой
SRC_CACHE="${SRC_CACHE:-/var/lib/awg-core/awg-src}"
DKMS_SRC_ROOT="${DKMS_SRC_ROOT:-/usr/src}"
MODULE="amneziawg"

c_info=$'\033[0;36m'; c_ok=$'\033[0;32m'; c_warn=$'\033[0;33m'; c_err=$'\033[0;31m'; c_off=$'\033[0m'
log()  { printf '%s[awg]%s %s\n' "$c_info" "$c_off" "$*"; }
ok()   { printf '%s[awg]%s %s\n' "$c_ok" "$c_off" "$*"; }
warn() { local code="$1"; shift; printf '%s[awg:![%s]]%s %s\n' "$c_warn" "$code" "$c_off" "$*" >&2; }
die()  { local code="$1"; shift; printf '%s[awg:ОШИБКА[%s]]%s %s\n' "$c_err" "$code" "$c_off" "$*" >&2; exit 1; }

MODE="${1:-status}"
case "$MODE" in
    status|install|reload|plan|prune) ;;
    -h|--help|help) awk 'NR>1 && !/^#/{exit} NR>1' "$0"; exit 0 ;;
    *) die usage "неизвестная команда: $MODE (status | install | reload | prune | plan)" ;;
esac
PLAN=0; [[ "$MODE" == "plan" ]] && PLAN=1
run() {  # run CMD… — в plan только печатает
    # Трассировка идёт в stderr: fetch() возвращает путь к файлу через stdout,
    # и строка «$ curl …» попала бы в этот путь — tar получил бы мусор.
    if [[ "$PLAN" -eq 1 ]]; then printf '  would: %s\n' "$*" >&2; else printf '  $ %s\n' "$*" >&2; "$@"; fi
}

# ── манифест ─────────────────────────────────────────────────────────────────
# Значения приезжают из awg.lock; объявляем их пустыми заранее, чтобы опечатка
# в манифесте давала внятный отказ ниже, а не пустую строку в середине сборки.
AWG_GENERATION=""; AWG_PROTOCOL_ID=""
AWG_MODULE_TAG=""; AWG_MODULE_VERSION=""; AWG_MODULE_URL=""; AWG_MODULE_SHA256=""
AWG_TOOLS_TAG=""; AWG_TOOLS_VERSION=""; AWG_TOOLS_URL=""; AWG_TOOLS_SHA256=""
[[ -f "$AWG_LOCK" ]] || die no_manifest "нет манифеста $AWG_LOCK"
# shellcheck disable=SC1090
. "$AWG_LOCK"
for v in AWG_GENERATION AWG_MODULE_TAG AWG_MODULE_VERSION AWG_MODULE_URL \
         AWG_MODULE_SHA256 AWG_TOOLS_TAG AWG_TOOLS_VERSION AWG_TOOLS_URL \
         AWG_TOOLS_SHA256; do
    [[ -n "${!v:-}" ]] || die no_manifest "в манифесте нет $v"
done

# ── что стоит ────────────────────────────────────────────────────────────────
AWG_STATE="${AWG_STATE:-/etc/awg-bot/awg.state}"
_KEY_MODULE_TAG="AWG_MODULE_TAG_BUILT"
_KEY_TOOLS_TAG="AWG_TOOLS_TAG_BUILT"

# Первая строка — без конвейера в head и проверка вывода — без `| grep -q`: под pipefail
# читатель, вышедший на первой строке, роняет писателя SIGPIPE, и конвейер «падает»
# (141) ровно тогда, когда строк больше одной (dkms status модуля под двумя ядрами)
first_line() { local l=""; IFS= read -r l <<<"${1:-}" || true; [[ -z "${1:-}" ]] || printf '%s\n' "$l"; }
state_get() {  # state_get KEY → значение или пусто
    [[ -f "$AWG_STATE" ]] || return 0
    first_line "$(sed -nE "s/^$1=(.*)$/\1/p" "$AWG_STATE")"
}
state_set() {  # state_set KEY VALUE
    mkdir -p "$(dirname "$AWG_STATE")"
    [[ -f "$AWG_STATE" ]] || printf '%s\n%s\n' \
        "# awg-bot: состояние ядра AmneziaWG на этом хосте. Файл ведут установщик" \
        "# и финал переезда профилей; руками править незачем." > "$AWG_STATE"
    if grep -qE "^$1=" "$AWG_STATE"; then
        sed -i -E "s|^$1=.*|$1=$2|" "$AWG_STATE"
    else
        printf '%s=%s\n' "$1" "$2" >> "$AWG_STATE"
    fi
}

installed_module() {   # версия модуля, доступного ТЕКУЩЕМУ ядру (на диске)
    first_line "$(modinfo -F version "$MODULE" 2>/dev/null || true)"
}
loaded_module() {      # версия работающего модуля (пусто — не загружен)
    cat "/sys/module/$MODULE/version" 2>/dev/null || true
}
installed_src() {      # srcversion модуля на диске — хеш ИСХОДНИКОВ
    first_line "$(modinfo -F srcversion "$MODULE" 2>/dev/null || true)"
}
loaded_src() {         # srcversion работающего модуля
    cat "/sys/module/$MODULE/srcversion" 2>/dev/null || true
}
built_tag() {          # тег, из которого собран модуль на этом хосте
    state_get "$_KEY_MODULE_TAG"
}
installed_tools() {    # "amneziawg-tools v3.1.20260812 - …" → 3.1.20260812
    command -v awg >/dev/null 2>&1 || { printf ''; return 0; }
    first_line "$(awg --version 2>/dev/null | sed -nE 's/^amneziawg-tools v?([^ ]+).*/\1/p' || true)"
}
kernels_with_headers() {  # все установленные ядра, у которых есть каталог сборки
    local d
    for d in /lib/modules/*/; do
        d="${d%/}"; [[ -e "$d/build/Makefile" ]] && basename "$d"
    done
}

cur_mod="$(installed_module)"; cur_loaded="$(loaded_module)"; cur_tools="$(installed_tools)"
cur_tag="$(built_tag)"; cur_tools_tag="$(state_get "$_KEY_TOOLS_TAG")"
need_mod=0; need_tools=0
# Модуль: сверяем ТЕГ. Нет записи о собранном теге (хост собирали руками или до
# появления состояния) — считаем, что стоит не то, и пересобираем: другого
# способа узнать правду нет, а version.h у всех тегов одинаков.
[[ -n "$cur_mod" && "$cur_tag" == "$AWG_MODULE_TAG" ]] || need_mod=1
# Тулзы печатают свою версию честно, но тег записываем тем же образом.
if [[ -n "$cur_tools_tag" ]]; then
    [[ "$cur_tools_tag" == "$AWG_TOOLS_TAG" ]] || need_tools=1
else
    [[ "$cur_tools" == "$AWG_TOOLS_VERSION" ]] || need_tools=1
fi

if [[ "$MODE" == "status" ]]; then
    printf 'манифест          : модуль %s, тулзы %s, поколение %s\n' \
        "$AWG_MODULE_TAG" "$AWG_TOOLS_TAG" "$AWG_GENERATION"
    printf 'собран из тега    : %s\n' "${cur_tag:-неизвестно (собирали не мы)}"
    printf 'модуль на диске   : %s (srcversion %s)\n' "${cur_mod:-нет}" "$(installed_src)"
    printf 'модуль загружен   : %s (srcversion %s)\n' "${cur_loaded:-нет}" "$(loaded_src)"
    printf 'amneziawg-tools   : %s\n' "${cur_tools:-нет}"
    printf 'ядра с заголовками: %s\n' "$(kernels_with_headers | tr '\n' ' ')"
    printf 'примечание        : апстрим не бампает version.h — строка версии у разных тегов одна\n'
    if [[ "$need_mod" -eq 0 && "$need_tools" -eq 0 ]]; then
        # Работает ли то, что собрано, — по srcversion: строки версий совпали
        # бы и у разных исходников.
        if [[ -n "$(loaded_src)" && "$(loaded_src)" != "$(installed_src)" ]]; then
            printf 'итог              : собрано по манифесту, но работает модуль других исходников — нужен reload или перезагрузка\n'
            exit 3
        fi
        printf 'итог              : совпадает с манифестом\n'; exit 0
    fi
    printf 'итог              : РАСХОДИТСЯ с манифестом\n'; exit 3
fi

# plan только печатает — root ему не нужен: посмотреть, что будет сделано,
# полезно и до того, как решаешься это делать.
[[ "$PLAN" -eq 1 || "${EUID:-$(id -u)}" -eq 0 ]] || die not_root "нужен root"

# ── reload: подменить работающий модуль установленным ────────────────────────
if [[ "$MODE" == "reload" ]]; then
    [[ "$need_mod" -eq 0 ]] || die awg_tag_mismatch "на диске не тег манифеста (собран из ${cur_tag:-неизвестного}) — сначала install"
    if [[ -n "$(loaded_src)" && "$(loaded_src)" == "$(installed_src)" ]]; then
        ok "работают те же исходники (srcversion $(loaded_src)) — reload не нужен"; exit 0
    fi
    ifaces="$(awg show interfaces 2>/dev/null | tr ' ' '\n' | grep -v '^$' || true)"
    # Все интерфейсы вниз — иначе rmmod откажет. Порядок подъёма — тот же, что
    # был: у интерфейса AWG сервера и линка свои PostUp, и они друг от друга не зависят.
    for i in $ifaces; do run awg-quick down "$i" || warn iface_not_down "$i: не опущен"; done
    # Отказ на подмене модуля — интерфейсы обратно и только потом ошибка:
    # иначе они лежат, а юниты awg-quick@ показывают active (exited).
    reload_fail() {
        local i
        for i in $ifaces; do run awg-quick up "$i" || warn iface_not_up "$i: не поднят — awg-quick up $i"; done
        die "$1" "$2"
    }
    if [[ -n "$cur_loaded" ]]; then run rmmod "$MODULE" || reload_fail module_busy "rmmod: модуль занят — что-то держит интерфейс; интерфейсы подняты обратно"; fi
    run modprobe "$MODULE" || reload_fail module "modprobe $MODULE не прошёл; интерфейсы подняты обратно на прежнем модуле"
    for i in $ifaces; do run awg-quick up "$i" || warn iface_not_up "$i: не поднят — awg-quick up $i"; done
    ok "работает $(loaded_module); интерфейсы: ${ifaces:-нет}"
    exit 0
fi

# ── prune: прежние сборки долой ──────────────────────────────────────────────
# Дерево прежнего тега держим ровно до тех пор, пока оно нужно для отката: пока
# новый модуль не заработал (совместимая смена) или пока не завершён переезд
# профилей (смена поколения). Дальше это мусор в /usr/src и в DKMS, который
# ещё и пересобирается при каждом обновлении ядра системы.
if [[ "$MODE" == "prune" ]]; then
    [[ -n "$cur_tag" ]] || die awg_untagged "неизвестно, что собрано (нет записи о теге) — сначала install"
    [[ "$need_mod" -eq 0 ]] || die awg_tag_mismatch "на диске не тег манифеста — сначала install"
    if [[ -n "$(loaded_src)" && "$(loaded_src)" != "$(installed_src)" ]]; then
        die awg_old_loaded "работает модуль прежних исходников — сначала reload (или перезагрузка), потом prune"
    fi
    keep="${AWG_MODULE_TAG#v}"
    removed=0
    cached=0
    # Версии DKMS: все, кроме текущего тега. Сюда попадает и апстримное
    # «1.0.0» с хостов, которые собирали руками.
    for v in $(dkms status -m "$MODULE" 2>/dev/null | sed -nE "s/^$MODULE[/, ]+([^,: ]+).*/\1/p" | sort -u); do
        [[ "$v" == "$keep" ]] && continue
        # неудавшееся снятие — не «убрано»: иначе итог «pruned», когда не ушло ничего
        if run dkms remove -m "$MODULE" -v "$v" --all; then
            removed=$((removed + 1))
        else
            warn dkms_remove "dkms remove $v не прошёл"
        fi
    done
    for d in "$DKMS_SRC_ROOT/$MODULE"-*; do
        [[ -d "$d" ]] || continue
        [[ "$d" == "$DKMS_SRC_ROOT/$MODULE-$keep" ]] && continue
        run rm -rf "$d"
        removed=$((removed + 1))
    done
    # Кэш тарболов прежних тегов — тоже
    for f in "$SRC_CACHE"/amneziawg-linux-kernel-module-*.tar.gz; do
        [[ -f "$f" ]] || continue
        [[ "$f" == *"-$keep.tar.gz" ]] && continue
        run rm -f "$f"
        cached=$((cached + 1))
    done
    [[ "$removed" -gt 0 ]] && run depmod -a
    ok "прежних сборок убрано: $removed; остаётся $AWG_MODULE_TAG"
    # итог для службы хоста — последней строкой stdout: без него удачная уборка читается как отказ
    if [[ $((removed + cached)) -gt 0 ]]; then echo "prune: pruned"; else echo "prune: nothing"; fi
    exit 0
fi

# ── install / plan ───────────────────────────────────────────────────────────
# Собрано по манифесту — сборки не будет; исходники в кэше при этом могут отсутствовать (сервер
# снимали с удалением данных, кэш чистили): их докачивает ветка «уже собран» ниже, после помощника
# загрузки — тарболы берёт набор шлюза (`awg-bot gw-kit`).
already=1
if [[ "$need_mod" -eq 1 || "$need_tools" -eq 1 ]]; then already=0; fi
[[ "$already" -eq 1 ]] || log "манифест: модуль $AWG_MODULE_TAG, тулзы $AWG_TOOLS_TAG; собрано из: ${cur_tag:-неизвестно}"

# 1) зависимости сборки — только apt-семейство; на другом дистрибутиве
#    честный отказ со списком, а не полусобранное состояние
step_deps() {
    if ! command -v apt-get >/dev/null 2>&1; then
        # plan обязан показывать план, а не отказ: «что будет сделано» спрашивают
        # в том числе там, где делать не собираются.
        [[ "$PLAN" -eq 1 ]] && { printf '  would: поставить dkms, build-essential, заголовки ядра, curl, tar\n' >&2; return 0; }
        die no_apt "не apt-дистрибутив: поставь вручную dkms, build-essential, заголовки ядра, curl, tar и повтори"
    fi
    local pkgs=(dkms build-essential curl ca-certificates tar make gcc pkg-config)
    local krel; krel="$(uname -r)"
    if [[ ! -e "/lib/modules/$krel/build/Makefile" ]]; then
        # Ubuntu/Debian: linux-headers-<release>; Raspberry Pi OS: заголовки
        # идут пакетом на «вкус» ядра (…+rpt-rpi-v8 → linux-headers-rpi-v8),
        # у старых образов — raspberrypi-kernel-headers.
        # Raspberry Pi OS: пакет ВАРИАНТА (linux-headers-rpi-v8/-2712) тянет
        # заголовки и к следующим ядрам — после обновления ядра через OMV DKMS
        # соберёт модуль сам; версионный linux-headers-<release> — одноразовый,
        # и после ребута на новом ядре модуля бы не было. Debian/Ubuntu —
        # версионный, затем метапакет архитектуры.
        local flavour="${krel##*+rpt-}" cands cand
        if [[ "$krel" == *+rpt-* ]]; then
            cands=("linux-headers-$flavour" "linux-headers-$krel" raspberrypi-kernel-headers)
        else
            cands=("linux-headers-$krel" "linux-headers-$(dpkg --print-architecture 2>/dev/null || echo amd64)")
        fi
        for cand in "${cands[@]}"; do
            if apt-cache show "$cand" >/dev/null 2>&1; then pkgs+=("$cand"); break; fi
        done
    fi
    log "зависимости: ${pkgs[*]}"
    # update — чтобы кандидат нашёлся на свежем образе; Lock::Timeout — OMV
    # мог держать dpkg своим apt, и самообновление падало «ядро не собралось»
    run env DEBIAN_FRONTEND=noninteractive apt-get update -q -o DPkg::Lock::Timeout=120 || true
    run env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        -o DPkg::Lock::Timeout=120 "${pkgs[@]}"
    [[ "$PLAN" -eq 1 ]] || [[ -e "/lib/modules/$krel/build/Makefile" ]] \
        || die no_headers "нет заголовков для ядра $krel (/lib/modules/$krel/build) — модуль не собрать; поставь их и повтори"
}

# 2) тарбол по манифесту, sha256 обязателен
cache_dir() {  # кэш исходников: свой каталог без ссылки на его месте, только владельцу; иначе отказ
    ( umask 077; mkdir -p "$SRC_CACHE" ) || die src_cache "кэш исходников $SRC_CACHE не создан"
    [[ -d "$SRC_CACHE" && ! -L "$SRC_CACHE" && -O "$SRC_CACHE" ]] \
        || die src_cache "кэш исходников $SRC_CACHE — ссылка или чужой каталог: собирать из него не буду"
    chmod 700 "$SRC_CACHE"
}
cache_entry_clear() {  # cache_entry_clear ПУТЬ — на месте файла кэша не обычный файл (ссылка, каталог) — убрать
    # Загрузка пишет по имени, а переименование кладёт файл внутрь каталога, на который указывает имя:
    # на месте файла кэша — только обычный файл или ничего
    [[ "$PLAN" -eq 1 ]] && return 0
    if [[ -L "$1" ]] || { [[ -e "$1" ]] && [[ ! -f "$1" ]]; }; then rm -rf -- "$1"; fi
    return 0
}
fetch() {   # fetch NAME URL SHA → путь к файлу
    local name="$1" url="$2" sha="$3" f="$SRC_CACHE/$1.tar.gz"
    cache_dir
    cache_entry_clear "$f"
    if [[ ! -f "$f" ]] || ! printf '%s  %s\n' "$sha" "$f" | sha256sum -c --quiet - >/dev/null 2>&1; then
        # недокачанное прошлого раза — не продолжается: файл заводит эта загрузка
        [[ "$PLAN" -eq 1 ]] || rm -rf -- "$f.part"
        run curl -4 -fsSL --retry 3 --connect-timeout 5 --speed-time 10 --speed-limit 1024 -o "$f.part" "$url" \
            || die src_fetch "$name: не скачан с $url — сеть или адрес манифеста"
        [[ "$PLAN" -eq 1 ]] && { printf '%s' "$f"; return 0; }
        printf '%s  %s\n' "$sha" "$f.part" | sha256sum -c --quiet - \
            || { rm -f "$f.part"; die sha_mismatch "$name: sha256 не совпал с манифестом — файл не тот, ставить не буду"; }
        mv -f "$f.part" "$f"
    fi
    printf '%s' "$f"
}

cache_one() {   # cache_one NAME URL SHA — тарбол манифеста в кэше; 0 — был или докачан
    local name="$1" url="$2" sha="$3" f="$SRC_CACHE/$1.tar.gz"
    [[ -f "$f" && ! -L "$f" ]] && printf '%s  %s\n' "$sha" "$f" | sha256sum -c --quiet - >/dev/null 2>&1 && return 0
    if [[ "$PLAN" -eq 1 ]]; then
        printf '  would: докачать %s в кэш исходников\n' "$name" >&2
        return 0
    fi
    # загрузка — в подоболочке: её отказ (сеть, sha256) не роняет «уже собран»
    if ( fetch "$name" "$url" "$sha" >/dev/null ); then
        ok "исходники $name докачаны в кэш (их берёт набор шлюза)"
        return 0
    fi
    warn src_not_cached "исходники $name в кэш не докачаны — набор шлюза их потребует"
    return 0
}

if [[ "$already" -eq 1 ]]; then
    ok "AmneziaWG $AWG_MODULE_TAG уже собран — ничего не делаю"
    if [[ -n "$(loaded_src)" && "$(loaded_src)" != "$(installed_src)" ]]; then
        warn reboot_needed "работает модуль других исходников: применить — перезагрузка"
    fi
    cache_one "amneziawg-tools-${AWG_TOOLS_TAG#v}" "$AWG_TOOLS_URL" "$AWG_TOOLS_SHA256"
    cache_one "amneziawg-linux-kernel-module-${AWG_MODULE_TAG#v}" "$AWG_MODULE_URL" "$AWG_MODULE_SHA256"
    exit 0
fi

# 3) amneziawg-tools: make из src, установка в /usr (awg, awg-quick, юнит awg-quick@)
step_tools() {
    local f d
    f="$(fetch "amneziawg-tools-${AWG_TOOLS_TAG#v}" "$AWG_TOOLS_URL" "$AWG_TOOLS_SHA256")"
    d="$SRC_CACHE/amneziawg-tools-${AWG_TOOLS_TAG#v}"
    run rm -rf "$d"; run mkdir -p "$d"
    run tar xzf "$f" -C "$d" --strip-components=1
    run make -C "$d/src" -j"$(nproc)"
    run make -C "$d/src" install
    [[ "$PLAN" -eq 1 ]] || hash -r
    [[ "$PLAN" -eq 1 ]] || [[ "$(installed_tools)" == "$AWG_TOOLS_VERSION" ]] \
        || die tools_version "после установки awg --version даёт '$(installed_tools)', ждали $AWG_TOOLS_VERSION"
    [[ "$PLAN" -eq 1 ]] || state_set "$_KEY_TOOLS_TAG" "$AWG_TOOLS_TAG"
    run systemctl daemon-reload
}

# 4) модуль: DKMS-дерево под версией, сборка под каждое ядро
step_module() {
    # Каталог дерева — по ТЕГУ: у разных тегов одинаковый version.h, и дерево
    # «по версии» они делили бы между собой, затирая друг друга.
    local mtag="${AWG_MODULE_TAG#v}"
    local f tmp tree="$DKMS_SRC_ROOT/$MODULE-$mtag" k
    f="$(fetch "amneziawg-linux-kernel-module-$mtag" "$AWG_MODULE_URL" "$AWG_MODULE_SHA256")"
    tmp="$SRC_CACHE/module-$mtag.unpack"
    run rm -rf "$tmp"; run mkdir -p "$tmp"
    run tar xzf "$f" -C "$tmp" --strip-components=1
    # Дерево DKMS — апстримной целью (кладёт только исходники, без тестов),
    # но в СВОЙ каталог; PACKAGE_VERSION — настоящая версия, а не 1.0.0.
    run rm -rf "$tree"
    run make -C "$tmp/src" dkms-install DKMSDIR="$tree"
    if [[ "$PLAN" -eq 0 ]]; then
        sed -i -E "s|^PACKAGE_VERSION=.*|PACKAGE_VERSION=\"$mtag\"|" "$tree/dkms.conf"
        grep -q "^PACKAGE_VERSION=\"$mtag\"" "$tree/dkms.conf" || die module_build "dkms.conf: версия не выставлена"
    fi
    run rm -rf "$tmp"
    if [[ -z "$(dkms status -m "$MODULE" -v "$mtag" 2>/dev/null || true)" ]]; then
        run dkms add -m "$MODULE" -v "$mtag"
    fi
    local built=0
    for k in $(kernels_with_headers); do
        # Сначала СБОРКА, потом снятие прежней версии: отказ сборки (нет
        # заголовков, апстрим сломал цель) оставлял ядро без модуля вовсе —
        # ни старого, ни нового, и после ребута modprobe не находил ничего.
        run dkms build -m "$MODULE" -v "$mtag" -k "$k" || die module_build "сборка модуля под ядро $k не прошла — смотри /var/lib/dkms/$MODULE/$mtag/build/make.log; прежний модуль на месте"
        # Прежняя версия под этим ядром снимается (uninstall, не remove: её
        # дерево остаётся для отката), иначе два .ko претендуют на одно место.
        local old
        for old in $(dkms status -m "$MODULE" -k "$k" 2>/dev/null | sed -nE "s/^$MODULE[/, ]+([^,: ]+).*installed.*/\1/p"); do
            [[ "$old" == "$mtag" ]] && continue
            run dkms uninstall -m "$MODULE" -v "$old" -k "$k" || warn dkms_remove "$old под $k не снят"
        done
        run dkms install -m "$MODULE" -v "$mtag" -k "$k" --force || die module_build "установка модуля под ядро $k не прошла"
        built=$((built + 1))
    done
    [[ "$built" -gt 0 || "$PLAN" -eq 1 ]] || die no_headers "ни одного ядра с заголовками — собирать не под что"
    run depmod -a
    [[ "$PLAN" -eq 1 ]] || [[ -n "$(installed_module)" ]] \
        || die module_build "после установки modinfo не видит модуль вовсе"
    # Тег собранного — наш единственный честный след: version.h у тегов общий.
    [[ "$PLAN" -eq 1 ]] || state_set "$_KEY_MODULE_TAG" "$AWG_MODULE_TAG"
}

step_deps
# Модуль — раньше тулз: не собрался модуль — тулзы остаются прежними, и хост
# не оказывается с новыми утилитами при старом модуле (несовпадение поколений
# роняет хендшейк).
[[ "$need_mod"   -eq 1 ]] && step_module
[[ "$need_tools" -eq 1 ]] && step_tools
[[ "$PLAN" -eq 1 ]] && { log "план показан, ничего не менялось"; exit 0; }

cur_loaded="$(loaded_module)"
if [[ -z "$cur_loaded" ]]; then
    # ничего не работает (чистый хост) — проверяем, что модуль вообще грузится
    modprobe "$MODULE" || die module "modprobe $MODULE не прошёл после сборки"
    ok "AmneziaWG $AWG_MODULE_TAG установлен и загружен; тулзы $AWG_TOOLS_TAG"
elif [[ "$(loaded_src)" != "$(installed_src)" ]]; then
    ok "AmneziaWG $AWG_MODULE_TAG установлен; работает пока модуль прежних исходников"
    warn reboot_needed "применить: перезагрузка"
else
    ok "AmneziaWG $AWG_MODULE_TAG установлен; он же и работает"
fi
