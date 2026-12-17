#!/usr/bin/env bash
#
# awg-admin-dns-setup.sh — резолвер админа: второй экземпляр dnsmasq на
# собственном адресе (10.255.53.53/32 на dummy-интерфейсе), отдельно от
# резолвера пользователей (awg-resolver-setup.sh).
#
# ЗАЧЕМ. «SMB в туннеле»: SMB-серверы локальных сетей шлюзов видны по именам на
# устройствах админа — Finder (macOS, «Сеть» → awg.internal) и \\имя.awg.internal
# (Windows). Записи DNS-SD (RFC 6763) под awg.internal кладёт бот файлом
# записей; всё остальное этот резолвер отдаёт основному (server=<адрес
# резолвера пользователей>), и его защиты — кэш, блок DoH-эндпоинтов, rebind —
# наследуются. Отвечать только устройствам администратора — дело фильтра входа
# (core/fw/host/render.py): с ним :53 этого адреса файервол пускает с набора
# адресов администратора, остальным — drop; без фильтра своего ограничения по
# источнику у резолвера нет — пускает политика хоста. Отдельный
# экземпляр, а не записи в основном: имена локальных сетей не должны видеть
# прочие пользователи.
#
# УСТРОЙСТВО. Юнит awgbot-admin-dns.service: dummy-интерфейс с адресом /32,
# затем `dnsmasq -k --conf-file=<свой конфиг>` — свой конфиг целиком, без
# /etc/dnsmasq.conf и /etc/dnsmasq.d: однократные ключи основного экземпляра
# ему не мешают. Перезапуск без лимита попыток — как у основного резолвера; после
# рестарта скрипт, как и он, ждёт факта — адрес занят главным процессом своего юнита.
# Интерфейс с адресом при остановке юнита НЕ снимается: пока демон лежит,
# запрос устройства админа получает отказ, а не уходит маршрутом по умолчанию к
# провайдеру (в forward файервол бота тоже режет этот адрес); снимает его
# только remove. install идёт под замком LOCK: его зовут с тика и с канала.
# Файл записей (records.d/awg-smb.conf — сервисы SMB локальных сетей шлюзов)
# пишет core (`dns.records_put`): собирает по записям, проверяет
# `dnsmasq --test` и перезапускает экземпляр; скрипт его не трогает, снимает
# только remove вместе с каталогом.
#
# РЕЖИМЫ:
#   install UPSTREAM   конфиг (server=UPSTREAM — адрес резолвера пользователей),
#                      юнит, запуск; идемпотентно, рестарт — только при
#                      изменении конфига или юнита. Не прошёл dnsmasq --test
#                      или не поднялся: при первой установке снимается всё
#                      (иначе бот счёл бы резолвер поставленным), иначе —
#                      прежний конфиг назад
#   plan UPSTREAM      что сделал бы install, ничего не меняя (без root)
#   status             ADDR=… ACTIVE=0|1 UPSTREAM=… RECORDS=0|1; код 0 — жив
#   remove             остановить, снять юнит, конфиг и интерфейс
#
# КТО ЗОВЁТ. Установщик (awg-bot.sh ensure_resolver) — install сразу после
# резолвера пользователей; core по просьбе агента (dns.admin_ensure, сторона
# агента — awgbot/agent/resolver; адрес и UPSTREAM — параметрами, срок 110 с) — install на
# каждом старте (живые хосты; сверка конфига и юнита со своими) и в финале
# переезда (новый адрес резолвера пользователей); записи — core по тумблеру, каналу и тику монитора.
# Снимает его и `awg-bot uninstall` вместе с обвязкой РФ-доступа (без этого скрипта).
#
# ОКРУЖЕНИЕ: ADMIN_ADDR (10.255.53.53; бот и awg-bot.sh передают
# app.client_config.admin_dns), ADMIN_DIR (/etc/awgbot-admin-dns), ADMIN_IF
# (awgadmdns), ADMIN_UNIT (awgbot-admin-dns), UNIT_FILE
# (/etc/systemd/system/<ADMIN_UNIT>.service), LOCK (/run/<ADMIN_UNIT>.lock).
# Коды: 0 — сделано, 1 — ошибка, 2 — неверный вызов.

set -euo pipefail

ADMIN_ADDR="${ADMIN_ADDR:-10.255.53.53}"
ADMIN_DIR="${ADMIN_DIR:-/etc/awgbot-admin-dns}"
ADMIN_IF="${ADMIN_IF:-awgadmdns}"
ADMIN_UNIT="${ADMIN_UNIT:-awgbot-admin-dns}"
CONF="$ADMIN_DIR/dnsmasq.conf"
RECORDS_DIR="$ADMIN_DIR/records.d"
RECORDS="$RECORDS_DIR/awg-smb.conf"
UNIT_FILE="${UNIT_FILE:-/etc/systemd/system/$ADMIN_UNIT.service}"

MODE="${1:-}"; ARG="${2:-}"
LOCK="${LOCK:-/run/$ADMIN_UNIT.lock}"
log()  { printf '[admin-dns] %s\n' "$*"; }
die()  { local code="$1"; shift; printf '[admin-dns:ОШИБКА[%s]] %s\n' "$code" "$*" >&2; exit 1; }
PLAN=0
valid_addr() { [[ "$1" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]]; }
render_conf() {  # render_conf UPSTREAM — конфиг экземпляра в stdout
    cat <<EOF
# Сгенерировано awg-admin-dns-setup.sh — резолвер админа awg-bot (SMB в туннеле).
# Руками не править: переписывается ботом.
listen-address=$ADMIN_ADDR
bind-interfaces
port=53
no-resolv
no-hosts
server=$1
pid-file=/run/$ADMIN_UNIT.pid
cache-size=1000
conf-dir=$RECORDS_DIR,*.conf
EOF
}

render_unit() {
    local ip dnsmasq
    ip="$(command -v ip || echo /usr/sbin/ip)"
    dnsmasq="$(command -v dnsmasq || echo /usr/sbin/dnsmasq)"
    cat <<EOF
# Поставлено awg-admin-dns-setup.sh. Резолвер админа: имена SMB локальных сетей
# шлюзов для устройств админа в туннеле. Упал — у устройств админа нет DNS,
# поэтому поднимаем сам и без лимита попыток (адрес резолвера пользователей, куда
# он отдаёт остальное, появляется позже).
[Unit]
Description=awg-bot: резолвер админа (имена SMB локальных сетей шлюзов)
After=network-online.target awgbot-dns.service
Wants=network-online.target
StartLimitIntervalSec=0

[Service]
Type=simple
ExecStartPre=-$ip link add $ADMIN_IF type dummy
ExecStartPre=$ip addr replace $ADMIN_ADDR/32 dev $ADMIN_IF
ExecStartPre=$ip link set $ADMIN_IF up
ExecStart=$dnsmasq -k --conf-file=$CONF
# Интерфейс с адресом при остановке НЕ снимается: пока демон лежит, адрес
# остаётся локальным, и запрос устройства админа получает отказ, а не уходит
# маршрутом по умолчанию к провайдеру. Снимает его только «remove».
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
}

put_if_changed() {  # put_if_changed SRC DST MODE — 0: изменился, 1: тот же
    if [[ -f "$2" ]] && cmp -s "$1" "$2"; then rm -f "$1"; return 1; fi
    if [[ "$PLAN" -eq 1 ]]; then printf '  would: записать %s\n' "$2"; rm -f "$1"; return 0; fi
    mkdir -p "$(dirname "$2")"
    install -m "$3" "$1" "$2"; rm -f "$1"
    return 0
}

conf_test() {  # 0 — конфиг экземпляра принят dnsmasq (или проверить нечем)
    command -v dnsmasq >/dev/null 2>&1 || return 0
    dnsmasq --test --conf-file="$CONF" >/dev/null 2>&1
}

# bound — 0: адрес экземпляра слушает главный процесс своего юнита. Юнит Type=simple «активен» сразу
# после запуска, а отказ привязки адреса приходит позже: судим по факту, опросом до ~3 с.
bound() {
    local i mine listing
    for ((i = 0; i < 15; i++)); do
        mine="$(systemctl show -p MainPID --value "$ADMIN_UNIT" 2>/dev/null || true)"
        if [[ "$mine" =~ ^[1-9][0-9]*$ ]]; then
            # вывод — в переменную, не конвейером: awk, вышедший раньше, ронял бы ss по SIGPIPE
            listing="$(ss -Hlnup 'sport = :53' 2>/dev/null || true)"
            awk -v a="$ADMIN_ADDR" -v pid="pid=$mine," '{ loc = $4; sub(/:53$/, "", loc); sub(/%.*/, "", loc) }
                loc == a && index($0, pid) { found = 1 } END { exit !found }' <<<"$listing" && return 0
        fi
        sleep 0.2
    done
    return 1
}

restart_unit() {
    systemctl daemon-reload
    systemctl enable "$ADMIN_UNIT" >/dev/null 2>&1 || true
    systemctl restart "$ADMIN_UNIT" && systemctl is-active --quiet "$ADMIN_UNIT" && bound
}

take_lock() {  # install — по одному: бот зовёт его с тика и с канала
    command -v flock >/dev/null 2>&1 || return 0
    exec 9>"$LOCK"
    flock -w 60 9 || die locked "резолвер админа уже настраивается другим прогоном"
}

purge() {  # снять всё своё: юнит, интерфейс, конфиг
    systemctl disable --now "$ADMIN_UNIT" >/dev/null 2>&1 || true
    rm -f "$UNIT_FILE"
    systemctl daemon-reload || true
    ip link del "$ADMIN_IF" >/dev/null 2>&1 || true
    rm -rf "$ADMIN_DIR"
}

case "$MODE" in
    install|plan)
        [[ "$MODE" == "plan" ]] && PLAN=1
        valid_addr "$ARG" || { echo "[admin-dns:ОШИБКА[arg_shape]] нужен адрес резолвера пользователей: $0 $MODE 10.8.1.1" >&2; exit 2; }
        valid_addr "$ADMIN_ADDR" || { echo "[admin-dns:ОШИБКА[arg_shape]] ADMIN_ADDR не адрес: $ADMIN_ADDR" >&2; exit 2; }
        [[ "$PLAN" -eq 1 || "${EUID:-$(id -u)}" -eq 0 ]] || die not_root "нужен root"
        if [[ "$PLAN" -eq 0 ]] && ! command -v dnsmasq >/dev/null 2>&1; then
            die no_dnsmasq "нет dnsmasq — сначала свой резолвер пользователей (awg-resolver-setup.sh install)"
        fi
        [[ "$PLAN" -eq 1 ]] || take_lock
        first=0; [[ -f "$CONF" ]] || first=1
        changed=0
        tmp="$(mktemp)"; render_conf "$ARG" > "$tmp"
        prev=""
        if [[ -f "$CONF" && "$PLAN" -eq 0 ]]; then prev="$(mktemp)"; cp "$CONF" "$prev"; fi
        put_if_changed "$tmp" "$CONF" 0644 && changed=1
        [[ "$PLAN" -eq 1 ]] || mkdir -p "$RECORDS_DIR"
        tmp="$(mktemp)"; render_unit > "$tmp"
        put_if_changed "$tmp" "$UNIT_FILE" 0644 && changed=1
        if [[ "$PLAN" -eq 1 ]]; then
            log "would: резолвер админа $ADMIN_ADDR → $ARG (юнит $ADMIN_UNIT)"
            exit 0
        fi
        if [[ "$changed" -eq 0 ]] && systemctl is-active --quiet "$ADMIN_UNIT"; then
            [[ -n "$prev" ]] && rm -f "$prev"
            log "без изменений: $ADMIN_ADDR → $ARG"
            exit 0
        fi
        if ! conf_test; then
            # конфиг не принят — работающий демон не трогаем
            if [[ -n "$prev" ]]; then cp "$prev" "$CONF"; rm -f "$prev"; fi
            [[ "$first" -eq 1 ]] && purge
            die dnsmasq_test "конфиг резолвера админа отклонён dnsmasq — dnsmasq --test --conf-file=$CONF"
        fi
        if ! restart_unit; then
            if [[ "$first" -eq 1 ]]; then
                # первая установка не поднялась — снять всё: иначе «поставлен» по
                # наличию конфига, и конфиги устройств админа ушли бы с мёртвым DNS
                purge
            elif [[ -n "$prev" ]]; then
                cp "$prev" "$CONF"; rm -f "$prev"; restart_unit || true
            fi
            die dnsmasq_down "резолвер админа не поднялся — journalctl -u $ADMIN_UNIT -o short-iso -e"
        fi
        [[ -n "$prev" ]] && rm -f "$prev"
        log "резолвер админа слушает $ADMIN_ADDR, остальное — к $ARG"
        ;;
    status)
        active=0; systemctl is-active --quiet "$ADMIN_UNIT" 2>/dev/null && active=1
        # первая строка — не конвейером в head: под pipefail head роняет sed SIGPIPE, когда строк больше
        up=""; [[ -f "$CONF" ]] && up="$(sed -nE 's/^server=([0-9.]+)$/\1/p' "$CONF")" && up="${up%%$'\n'*}"
        rec=0; [[ -s "$RECORDS" ]] && rec=1
        printf 'ADDR=%s\nACTIVE=%s\nUPSTREAM=%s\nRECORDS=%s\n' "$ADMIN_ADDR" "$active" "$up" "$rec"
        [[ -f "$CONF" && "$active" -eq 1 ]]
        ;;
    remove)
        [[ "${EUID:-$(id -u)}" -eq 0 ]] || die not_root "нужен root"
        purge
        log "резолвер админа снят"
        ;;
    -h|--help)
        awk 'NR>1 && !/^#/{exit} NR>1' "$0"; exit 0 ;;
    "")
        awk 'NR>1 && !/^#/{exit} NR>1' "$0"
        printf '[admin-dns:ОШИБКА[usage]] режим не назван\n' >&2; exit 2 ;;
    *)
        awk 'NR>1 && !/^#/{exit} NR>1' "$0"
        printf '[admin-dns:ОШИБКА[usage]] неизвестный режим «%s»\n' "$MODE" >&2; exit 2 ;;
esac
