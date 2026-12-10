#!/usr/bin/env bash
#
# awg-resolver-setup.sh — резолвер пользователей на самом сервере: свой экземпляр
# dnsmasq слушает собственный адрес интерфейса в туннеле (<подсеть>.1), пользователи
# получают его в поле DNS обоими номерами.
#
# ЗАЧЕМ. Публичный адрес в поле DNS (1.1.1.1) — это Chrome/Edge, которые молча
# уходят на DoH мимо любого перехвата :53, и условная маршрутизация у такого
# человека работает «через раз»: набор адресов наполняет только наш резолвер.
# Приватному адресу браузеру не за что подхватить DoH. Заодно запросы пользователей
# не уходят третьей стороне открытым текстом, есть кэш и защита от DNS
# rebinding и DoH-эндпоинтов — с первого дня, а не только со шлюзом.
#
# УСТРОЙСТВО. Свой юнит awgbot-dns.service — `dnsmasq -k --conf-file=<главный
# файл>` — и свой каталог /etc/awgbot-dns: главный файл dnsmasq.conf (однократные
# ключи bind-interfaces и cache-size, свой pid-файл, conf-dir своего каталога
# дополнений) и каталог дополнений conf.d/ (*.conf). Системные /etc/dnsmasq.conf и
# /etc/dnsmasq.d этот экземпляр не читает, а системную службу dnsmasq скрипт не
# ставит, не настраивает и не перезапускает: чужие файлы (ubuntu-fan, docker) и чужой
# cache-size или bind-dynamic нашему экземпляру не мешают, а наши адреса, кэш и
# запреты DoH не перенастраивают чужую службу. Нужна только программа (пакет
# dnsmasq-base, без системного юнита): пакет dnsmasq ставит системную службу, которая
# на хосте с systemd-resolved сразу падает.
#
# ОДИН ВЛАДЕЛЕЦ. Главный файл, юнит и conf.d/awgbot-resolver.conf (адреса, апстримы,
# защиты) ведёт этот скрипт. В conf.d рядом лежат файл списков доменов (его пишет
# служба хоста) и адрес перехвата обвязки условной маршрутизации (routing-host-setup).
# Без bind-interfaces экземпляр сел бы на 0.0.0.0 и перекрыл 127.0.0.53
# systemd-resolved, поэтому ключ — в главном файле всегда.
# Порт 53 на нашем адресе (или на всех адресах) уже держит чужой процесс — отказ с
# его именем: чужое не трогаем, прежние свои файлы возвращаются. Проверка перед
# рестартом — `dnsmasq --test --conf-file=<главный файл>`: тот же разбор, что у юнита,
# вместе с каталогом дополнений. Отказ проверки или рестарта возвращает прежние свои
# файлы; первая установка, которая не поднялась, снимает свои файлы и юнит.
# Адрес интерфейса awg появляется позже старта экземпляра — юнит перезапускается
# сам без лимита попыток, пока не поднимется. Права на наборы nftables
# (CAP_NET_ADMIN) даёт свой юнит.
# Список DoH-эндпоинтов (NXDOMAIN) — один у этого скрипта, у
# routing-host-setup.sh и у обвязки шлюза: правится во всех трёх разом.
#
# СОСЕД. Резолвер администратора (awg-admin-dns-setup.sh) — отдельный экземпляр
# dnsmasq со своим юнитом и конфигом на 10.255.53.53: имена SMB локальных сетей шлюзов
# для устройств администратора, остальное он отдаёт сюда (server=<адрес этого
# резолвера>). Этот скрипт его не трогает: server= к новому адресу подтягивает
# бот — в финале переезда (сразу после remove старого адреса) и на старте.
#
# РЕЖИМЫ:
#   install ADDR   поставить программу (если её нет), свои файлы и юнит, добавить
#                  ADDR, запустить
#   add ADDR       добавить адрес к слушаемым (второй интерфейс переезда)
#   remove ADDR    снять адрес (старый интерфейс после финала переезда)
#   status         ADDRS=… ACTIVE=0|1 в stdout; код 0 — конфиг есть и экземпляр жив
#   plan ADDR      что сделал бы install, ничего не меняя (без root)
#
# ОКРУЖЕНИЕ: RESOLVER_DIR (/etc/awgbot-dns), RESOLVER_UNIT (awgbot-dns), UNIT_FILE
# (/etc/systemd/system/<RESOLVER_UNIT>.service), UPSTREAMS ("1.1.1.1 1.0.0.1").
# Идемпотентно. Коды: 0 — сделано, 1 — ошибка, 2 — неверный вызов.

set -euo pipefail

RESOLVER_DIR="${RESOLVER_DIR:-/etc/awgbot-dns}"
RESOLVER_UNIT="${RESOLVER_UNIT:-awgbot-dns}"
UNIT_FILE="${UNIT_FILE:-/etc/systemd/system/$RESOLVER_UNIT.service}"
UPSTREAMS="${UPSTREAMS:-1.1.1.1 1.0.0.1}"
MAIN_CONF="$RESOLVER_DIR/dnsmasq.conf"
CONF_D="$RESOLVER_DIR/conf.d"
RESOLVER_CONF="$CONF_D/awgbot-resolver.conf"

MODE="${1:-}"; ADDR="${2:-}"
log()  { printf '[resolver] %s\n' "$*"; }
die()  { local code="$1"; shift; printf '[resolver:ОШИБКА[%s]] %s\n' "$code" "$*" >&2; exit 1; }
PLAN=0
FIRST=0
# Свои файлы, заменённые этим прогоном, и копии прежних (пусто — файла не было): отказ
# проверки, чужой порт или упавший рестарт возвращают их, а не оставляют пользователей без DNS.
STAGED_DST=(); STAGED_PREV=()
# Строка плана — команда так, как её прочтёт человек (с кавычками и перенаправлениями).
would() { printf '  would: %s\n' "$*"; }
# run ПРОГРАММА АРГУМЕНТ… — в плане печатает команду, иначе исполняет её по
# аргументам: значение доходит до программы как есть, строку оболочка не разбирает
# (скрипт работает от root). Перенаправления и проглоченный отказ — явным кодом на
# месте вызова, строку плана там пишет would.
run()  { if [[ "$PLAN" -eq 1 ]]; then would "$@"; else "$@"; fi; }

valid_addr() { [[ "$1" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]]; }

listen_addrs() {  # адреса из конфига, через пробел (bash 3.2: без mapfile)
    [[ -f "$RESOLVER_CONF" ]] || return 0
    sed -nE 's/^listen-address=([0-9.]+)$/\1/p' "$RESOLVER_CONF" | tr '\n' ' '
}

has_addr() {  # has_addr ADDR LIST…
    local want="$1"; shift
    local a; for a in "$@"; do [[ "$a" == "$want" ]] && return 0; done
    return 1
}

render_main() {  # главный файл экземпляра в stdout
    cat <<EOF
# Сгенерировано awg-resolver-setup.sh — резолвер пользователей awg-bot (свой экземпляр).
# Руками не править: файл переписывается при установке и переезде профилей.
# Однократные ключи — только здесь: экземпляр читает этот файл и свой каталог
# дополнений, чужие файлы dnsmasq в него не попадают.
# Без bind-interfaces экземпляр сел бы на 0.0.0.0 и перекрыл 127.0.0.53 systemd-resolved.
bind-interfaces
cache-size=10000
pid-file=/run/$RESOLVER_UNIT.pid
conf-dir=$CONF_D,*.conf
EOF
}

render_conf() {  # render_conf ADDR… — адреса, апстримы и защиты в stdout
    local a
    echo "# Сгенерировано awg-resolver-setup.sh — резолвер пользователей awg-bot."
    echo "# Руками не править: файл переписывается при переезде профилей."
    for a in "$@"; do echo "listen-address=$a"; done
    echo "no-resolv"
    for a in $UPSTREAMS; do echo "server=$a"; done
    cat <<'EOF'
# Ответ с приватным адресом отбрасывается: личные списки маршрутизации позволяют
# пользователю добавить свой домен, и без этого он увёл бы чужую сеть в туннель.
stop-dns-rebind
# Канареечный домен Firefox: NXDOMAIN выключает у него DoH.
address=/use-application-dns.net/
# DoH-эндпоинты: Chrome/Edge делают auto-upgrade на известные резолверы; имя
# эндпоинта клиент обязан отрезолвить обычным DNS — у нас, и NXDOMAIN здесь
# обрывает попытку в самом начале. По адресам ловить бесполезно: эндпоинт
# живёт на CDN, а не на анкасте резолвера.
address=/cloudflare-dns.com/
address=/chrome.cloudflare-dns.com/
address=/mozilla.cloudflare-dns.com/
address=/one.one.one.one/
address=/dns.google/
address=/dns.quad9.net/
address=/dns.nextdns.io/
address=/firefox.dns.nextdns.io/
address=/dns.adguard-dns.com/
address=/doh.opendns.com/
EOF
}

render_unit() {
    local dnsmasq
    dnsmasq="$(command -v dnsmasq || echo /usr/sbin/dnsmasq)"
    cat <<EOF
# Поставлено awg-resolver-setup.sh. Резолвер пользователей — единственный DNS у
# всех, кто получил конфиг с приватным адресом: упал — люди без DNS. Поэтому
# поднимаем сам и без лимита попыток: адрес интерфейса awg появляется позже
# старта, и с bind-interfaces первые запуски после загрузки честно падают, пока
# awg-quick не поднял интерфейс.
[Unit]
Description=awg-bot: резолвер пользователей (DNS в туннеле)
After=network-online.target
Wants=network-online.target
StartLimitIntervalSec=0

[Service]
Type=simple
ExecStart=$dnsmasq -k --conf-file=$MAIN_CONF
# Без CAP_NET_ADMIN директивы nftset= выполняются вхолостую: экземпляр сбрасывает
# привилегии, резолвит исправно, а наборы транзита остаются пустыми — без единой ошибки.
AmbientCapabilities=CAP_NET_ADMIN
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
}

put_file() {  # put_file SRC DST — свой файл из SRC; тот же — не трогаем, прежний — в сторону
    local prev=""
    if [[ -f "$2" ]] && cmp -s "$1" "$2"; then rm -f "$1"; return 0; fi
    if [[ "$PLAN" -eq 1 ]]; then printf '  would: записать %s\n' "$2"; rm -f "$1"; return 0; fi
    if [[ -f "$2" ]]; then prev="$(mktemp)"; cp "$2" "$prev"; fi
    mkdir -p "$(dirname "$2")"
    install -m 0644 "$1" "$2"; rm -f "$1"
    STAGED_DST[${#STAGED_DST[@]}]="$2"; STAGED_PREV[${#STAGED_PREV[@]}]="$prev"
}

stage() {  # stage ADDR… — свои файлы под этот список адресов
    local tmp
    [[ $# -gt 0 ]] || die no_addrs "нечего слушать: список адресов пуст"
    [[ "$PLAN" -eq 1 ]] && printf '  would: слушать %s\n' "$*"
    tmp="$(mktemp)"; render_main > "$tmp"; put_file "$tmp" "$MAIN_CONF"
    tmp="$(mktemp)"; render_conf "$@" > "$tmp"; put_file "$tmp" "$RESOLVER_CONF"
    tmp="$(mktemp)"; render_unit > "$tmp"; put_file "$tmp" "$UNIT_FILE"
    [[ "$PLAN" -eq 1 ]] || mkdir -p "$CONF_D"
}

drop_backups() {
    local i
    for ((i = 0; i < ${#STAGED_DST[@]}; i++)); do
        [[ -z "${STAGED_PREV[$i]}" ]] || rm -f "${STAGED_PREV[$i]}"
    done
    STAGED_DST=(); STAGED_PREV=()
}

undo() {  # undo RESTART — прежние свои файлы назад; RESTART=1 — экземпляр поднять на них
    local i
    for ((i = 0; i < ${#STAGED_DST[@]}; i++)); do
        if [[ -n "${STAGED_PREV[$i]}" ]]; then
            cp "${STAGED_PREV[$i]}" "${STAGED_DST[$i]}"; rm -f "${STAGED_PREV[$i]}"
        else
            rm -f "${STAGED_DST[$i]}"
        fi
    done
    STAGED_DST=(); STAGED_PREV=()
    if [[ "$FIRST" -eq 1 ]]; then
        # первая установка не поднялась — юнит без конфига падал бы на каждой загрузке
        systemctl disable --now "$RESOLVER_UNIT" >/dev/null 2>&1 || true
        systemctl daemon-reload 2>/dev/null || true
        # каталоги — только пустые: в conf.d могут лежать списки доменов службы хоста
        rmdir "$CONF_D" "$RESOLVER_DIR" 2>/dev/null || true
        log "новые файлы резолвера сняты"
        return 0
    fi
    log "конфиг резолвера возвращён к прежнему"
    if [[ "$1" -eq 1 ]]; then
        systemctl daemon-reload 2>/dev/null || true
        systemctl restart "$RESOLVER_UNIT" 2>/dev/null || true
    fi
}

# port_holder ADDR… — «имя адрес» чужого слушателя :53 на одном из наших адресов или на
# всех адресах сразу (с ним экземпляр не привязался бы); свой экземпляр не в счёт. Пусто — свободно.
port_holder() {
    local mine listing
    mine="$(systemctl show -p MainPID --value "$RESOLVER_UNIT" 2>/dev/null || true)"
    # вывод — в переменную, не конвейером: awk, вышедший на первой строке, ронял бы ss по SIGPIPE
    listing="$(ss -Hlnup 'sport = :53' 2>/dev/null || true)"
    [[ -n "$listing" ]] || return 0
    awk -v addrs="$*" -v mine="$mine" '
        BEGIN { n = split(addrs, a, " "); for (i = 1; i <= n; i++) want[a[i]] = 1
                want["0.0.0.0"] = 1; want["*"] = 1; want["[::]"] = 1 }
        { loc = $4; sub(/:53$/, "", loc); sub(/%.*/, "", loc)
          if (!(loc in want)) next
          if (mine ~ /^[1-9][0-9]*$/ && index($0, "pid=" mine ",")) next
          name = "?"; if (match($0, /\(\("[^"]*"/)) name = substr($0, RSTART + 3, RLENGTH - 4)
          print name, loc; exit }' <<<"$listing"
}

ensure_program() {
    # Нужна только программа: пакет dnsmasq-base системной службы не ставит. Замок dpkg
    # ждём: на свежем хосте его первые минуты держат плановые обновления системы.
    command -v dnsmasq >/dev/null 2>&1 && return 0
    log "ставлю пакет dnsmasq-base…"
    if [[ "$PLAN" -eq 1 ]]; then
        would "DEBIAN_FRONTEND=noninteractive apt-get install -y -q -o DPkg::Lock::Timeout=120 dnsmasq-base >/dev/null"
    else
        DEBIAN_FRONTEND=noninteractive apt-get install -y -q -o DPkg::Lock::Timeout=120 dnsmasq-base >/dev/null \
            || die pkg_install "пакет dnsmasq-base не установился — apt-get install -y dnsmasq-base и повтори"
    fi
}

restart_service() {  # restart_service ADDR… — проверка, порт, перезапуск своего юнита
    local out who
    # Синтаксис — ДО рестарта: упавший экземпляр = все пользователи без DNS. Проверка —
    # тем же главным файлом, что даёт экземпляру юнит, вместе с каталогом дополнений.
    if [[ "$PLAN" -eq 0 ]] && command -v dnsmasq >/dev/null 2>&1 \
            && ! out="$(dnsmasq --test --conf-file="$MAIN_CONF" 2>&1)"; then
        log "конфиг резолвера не прошёл проверку: $out"
        undo 1
        die dnsmasq_test "конфиг резолвера отклонён dnsmasq — см. выше; прежний возвращён"
    fi
    # Чужой слушатель :53 на нашем адресе — не наш: не останавливаем и не перенастраиваем,
    # а называем. Экземпляр с ним не поднялся бы, а рестарт уронил бы и работающий.
    if [[ "$PLAN" -eq 0 ]]; then
        who="$(port_holder "$@")"
        if [[ -n "$who" ]]; then
            undo 0
            die port_taken "порт 53 на ${who#* } держит чужой процесс «${who%% *}» — его не трогаю; освободи порт и повтори, прежний конфиг возвращён"
        fi
    fi
    run systemctl daemon-reload
    if [[ "$PLAN" -eq 1 ]]; then
        would "systemctl enable ${RESOLVER_UNIT} >/dev/null 2>&1 || true"
    else
        systemctl enable "$RESOLVER_UNIT" >/dev/null 2>&1 || true
    fi
    if ! run systemctl restart "$RESOLVER_UNIT"; then
        undo 1
        die dnsmasq_down "резолвер не перезапустился — journalctl -u ${RESOLVER_UNIT} -o short-iso -e; прежний конфиг возвращён"
    fi
    if [[ "$PLAN" -eq 0 ]] && ! systemctl is-active --quiet "$RESOLVER_UNIT"; then
        undo 1
        die dnsmasq_down "резолвер не активен после запуска — journalctl -u ${RESOLVER_UNIT} -o short-iso -e; прежний конфиг возвращён"
    fi
    drop_backups
    return 0
}

verify() {  # verify ADDR — отвечает ли адрес (если есть чем спросить)
    [[ "$PLAN" -eq 1 ]] && return 0
    if command -v dig >/dev/null 2>&1; then
        dig +time=3 +tries=1 +short "@$1" example.com >/dev/null 2>&1 \
            || log "предупреждение: dig @$1 не ответил — адрес ещё не поднят или апстрим недоступен"
    fi
}

case "$MODE" in
    install|plan)
        [[ "$MODE" == "plan" ]] && PLAN=1
        valid_addr "$ADDR" || { echo "[resolver:ОШИБКА[arg_shape]] нужен адрес: $0 $MODE 10.8.1.1" >&2; exit 2; }
        [[ "$PLAN" -eq 1 || "${EUID:-$(id -u)}" -eq 0 ]] || die not_root "нужен root"
        have="$(listen_addrs)"
        # shellcheck disable=SC2086 — список адресов через пробел намеренно
        has_addr "$ADDR" $have || have="$have $ADDR"
        [[ -f "$RESOLVER_CONF" ]] || FIRST=1
        # программа — до юнита: его ExecStart называет её путь
        ensure_program
        stage $have
        restart_service $have
        verify "$ADDR"
        log "резолвер слушает: ${have# }"
        ;;
    add)
        valid_addr "$ADDR" || { echo "[resolver:ОШИБКА[arg_shape]] нужен адрес: $0 add 10.9.1.1" >&2; exit 2; }
        [[ "${EUID:-$(id -u)}" -eq 0 ]] || die not_root "нужен root"
        [[ -f "$RESOLVER_CONF" ]] || exec "$0" install "$ADDR"
        have="$(listen_addrs)"
        has_addr "$ADDR" $have && { log "уже слушаем $ADDR"; exit 0; }
        stage $have "$ADDR"
        restart_service $have "$ADDR"
        verify "$ADDR"
        # shellcheck disable=SC2086 — список адресов через пробел намеренно (listen_addrs кончает его пробелом)
        all="$(echo $have "$ADDR")"
        log "добавлен $ADDR; слушаем: $all"
        ;;
    remove)
        valid_addr "$ADDR" || { echo "[resolver:ОШИБКА[arg_shape]] нужен адрес: $0 remove 10.8.1.1" >&2; exit 2; }
        [[ "${EUID:-$(id -u)}" -eq 0 ]] || die not_root "нужен root"
        [[ -f "$RESOLVER_CONF" ]] || { log "конфига нет — снимать нечего"; exit 0; }
        have="$(listen_addrs)"
        has_addr "$ADDR" $have || { log "$ADDR и так не слушали"; exit 0; }
        keep=""
        for a in $have; do [[ "$a" == "$ADDR" ]] || keep="$keep $a"; done
        [[ -n "${keep// /}" ]] || die last_addr "$ADDR — последний адрес; снять его значит оставить пользователей без DNS"
        stage $keep
        restart_service $keep
        log "снят $ADDR; слушаем:$keep"
        ;;
    status)
        have="$(listen_addrs)"
        active=0; systemctl is-active --quiet "$RESOLVER_UNIT" 2>/dev/null && active=1
        printf 'ADDRS=%s\nACTIVE=%s\n' "${have% }" "$active"
        [[ -f "$RESOLVER_CONF" && "$active" -eq 1 ]]
        ;;
    -h|--help)
        awk 'NR>1 && !/^#/{exit} NR>1' "$0"; exit 0 ;;
    "")
        awk 'NR>1 && !/^#/{exit} NR>1' "$0"
        printf '[resolver:ОШИБКА[usage]] режим не назван\n' >&2; exit 2 ;;
    *)
        awk 'NR>1 && !/^#/{exit} NR>1' "$0"
        printf '[resolver:ОШИБКА[usage]] неизвестный режим «%s»\n' "$MODE" >&2; exit 2 ;;
esac
