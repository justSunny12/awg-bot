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
# ставит, не настраивает и не перезапускает (выключает — только в исключении ниже, «ОДИН
# ВЛАДЕЛЕЦ»): чужие файлы (ubuntu-fan, docker) и чужой
# cache-size или bind-dynamic нашему экземпляру не мешают, а наши адреса, кэш и
# запреты DoH не перенастраивают чужую службу. Нужна только программа (пакет
# dnsmasq-base, без системного юнита): пакет dnsmasq ставит системную службу, которая
# на хосте с systemd-resolved сразу падает.
#
# ОДИН ВЛАДЕЛЕЦ. Главный файл, юнит и conf.d/awgbot-resolver.conf (адреса, апстримы,
# защиты) ведёт этот скрипт. В conf.d рядом лежат файл списков доменов (его пишет
# служба хоста) и адрес перехвата обвязки условной маршрутизации (routing-host-setup).
# Без bind-interfaces экземпляр привязался бы к 0.0.0.0:53 — рядом с systemd-resolved
# (он держит 127.0.0.53:53) не поднялся бы вовсе, а без него занял бы порт на всех
# адресах хоста; поэтому ключ — в главном файле всегда.
# Порт 53 на нашем адресе (или на всех адресах IPv4) уже держит чужой процесс — отказ
# с его именем: чужое не трогаем, прежние свои файлы возвращаются. Единственное
# исключение — системная служба dnsmasq (пакет dnsmasq прежних установок): если все
# процессы-держатели — её, она выключается и убирается из автозагрузки, а скрипт
# предупреждает об этом строкой ВНИМАНИЕ; если же она — DNS самого сервера
# (/etc/resolv.conf спрашивает её, в том числе через заглушку systemd-resolved), выключить её
# значит оставить хост без DNS — отказ. Снос — только вместе с удачей своего экземпляра: любой
# отказ после выключения возвращает службу, как она была (включена ли, запущена ли).
# После рестарта скрипт ждёт факта: каждый наш адрес занят главным процессом своего
# юнита (юнит Type=simple «активен» сразу, а отказ привязки адреса приходит позже). Проверка перед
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
warn() { local code="$1"; shift; printf '[resolver:ВНИМАНИЕ[%s]] %s\n' "$code" "$*" >&2; }
SYS_UNIT="dnsmasq.service"      # системная служба пакета dnsmasq — чужая, кроме случая сноса
PLAN=0
FIRST=0
# Снос системной службы этим прогоном: выключена ли (SYS_OFF), какой была до того (SYS_EN, SYS_ACT), на каком
# адресе держала порт; SYS_BACK — хвост строки отказа, когда служба возвращена.
SYS_OFF=0; SYS_EN=0; SYS_ACT=0; SYS_ADDR=""; SYS_BACK=""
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
# Без bind-interfaces экземпляр привязался бы к 0.0.0.0:53 и не поднялся бы рядом с systemd-resolved.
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

# sys_back RESTARTED — снесённую этим прогоном системную службу вернуть, какой была до сноса: снос — только
# вместе с удачей своего экземпляра. RESTARTED=1 — свой уже поднимался на новых файлах: он останавливается, чтобы
# служба заняла порт, как до прогона, а на прежних файлах его поднимает undo уже после неё. RESTARTED=0 — свой
# не перезапускался и работает на прежних файлах, его не трогаем.
sys_back() {
    [[ "$SYS_OFF" -eq 1 ]] || return 0
    SYS_OFF=0
    [[ "$1" -eq 0 ]] || systemctl stop "$RESOLVER_UNIT" >/dev/null 2>&1 || true
    [[ "$SYS_EN" -eq 0 ]] || systemctl enable "$SYS_UNIT" >/dev/null 2>&1 || true
    [[ "$SYS_ACT" -eq 0 ]] || systemctl start "$SYS_UNIT" >/dev/null 2>&1 || true
    SYS_BACK="; системная служба dnsmasq возвращена, как была до выключения"
    log "системная служба dnsmasq возвращена, как была до выключения"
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
    sys_back "$1"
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

# port_holder ADDR… — чужие слушатели :53 на наших адресах или на всех адресах IPv4 (с ними экземпляр
# не привязался бы) строками «имя адрес pid…»; свой экземпляр не в счёт. Пусто — свободно. [::] —
# сокет только IPv6, привязке IPv4 не мешает; сокет на оба семейства ss показывает как «*».
port_holder() {
    local mine listing
    mine="$(systemctl show -p MainPID --value "$RESOLVER_UNIT" 2>/dev/null || true)"
    # вывод — в переменную, не конвейером: awk, вышедший раньше, ронял бы ss по SIGPIPE
    listing="$(ss -Hlnup 'sport = :53' 2>/dev/null || true)"
    [[ -n "$listing" ]] || return 0
    awk -v addrs="$*" -v mine="$mine" '
        BEGIN { n = split(addrs, a, " "); for (i = 1; i <= n; i++) want[a[i]] = 1
                want["0.0.0.0"] = 1; want["*"] = 1 }
        { loc = $4; sub(/:53$/, "", loc); sub(/%.*/, "", loc)
          if (!(loc in want)) next
          if (mine ~ /^[1-9][0-9]*$/ && index($0, "pid=" mine ",")) next
          name = "?"; if (match($0, /\(\("[^"]*"/)) name = substr($0, RSTART + 3, RLENGTH - 4)
          pids = ""; rest = $0
          while (match(rest, /pid=[0-9]+/)) {
              pids = pids " " substr(rest, RSTART + 4, RLENGTH - 4); rest = substr(rest, RSTART + RLENGTH) }
          print name, loc pids }' <<<"$listing"
}

pid_addrs() {  # pid_addrs PID… — адреса :53, которые слушают эти процессы
    local listing
    listing="$(ss -Hlnup 'sport = :53' 2>/dev/null || true)"
    [[ -n "$listing" ]] || return 0
    awk -v pids="$*" '
        BEGIN { n = split(pids, p, " "); for (i = 1; i <= n; i++) want["pid=" p[i] ","] = 1 }
        { for (k in want) if (index($0, k)) {
              loc = $4; sub(/:53$/, "", loc); sub(/%.*/, "", loc); print loc; next } }' <<<"$listing"
}

# system_dnsmasq PID… — 0: каждый процесс — в группе системной службы dnsmasq. По имени процесса не
# судим: dnsmasq бывает чужим (libvirt, контейнеры, сеть другой программы), его снос — не наш случай.
# Путь группы — от корня (cgroup v2 и v1): служба dnsmasq внутри контейнера (/lxc.payload.c1/system.slice/…) не наша.
system_dnsmasq() {
    local pid
    [[ $# -gt 0 ]] || return 1
    for pid in "$@"; do
        grep -qE '^[0-9]+:[^:]*:/system\.slice/dnsmasq\.service$' "/proc/$pid/cgroup" 2>/dev/null || return 1
    done
}

# ns_of ФАЙЛ — адреса строк nameserver файла (нет файла — пусто)
ns_of() { sed -nE 's/^[[:space:]]*nameserver[[:space:]]+([^[:space:]]+).*$/\1/p' "$1" 2>/dev/null || true; }

HD_ANY=0; HD_OWN=""
# dns_is NS ADDR… — 0: сервер имён NS — системная служба: петля, адрес, который она слушает, а слушает она все
# адреса (0.0.0.0, *) — и любой собственный IPv4-адрес хоста.
dns_is() {
    local n="$1" a; shift
    [[ "$n" == 127.* || "$n" == "::1" ]] && return 0
    for a in "$@"; do [[ "$n" == "$a" ]] && return 0; done
    [[ "$HD_ANY" -eq 1 ]] || return 1
    # адреса хоста — только когда они нужны: вывод в переменную, отказ ip — как «своих адресов нет»
    [[ -n "$HD_OWN" ]] || HD_OWN=" $( { ip -4 -o addr show 2>/dev/null || true; } | awk '{ sub(/\/.*/, "", $4); print $4 }' | tr '\n' ' ')"
    [[ "$HD_OWN" == *" $n "* ]]
}

# host_dns ADDR… — 0: сам хост спрашивает DNS у системного dnsmasq (ADDR… — адреса, которые тот слушает).
# Без resolv.conf или без строк nameserver библиотека спрашивает 127.0.0.1. Заглушки systemd-resolved (127.0.0.53,
# 127.0.0.54) — не он сами, но спрашивают серверы из /run/systemd/resolve/resolv.conf: те судятся теми же правилами.
host_dns() {
    local ns n m a
    ns="$(ns_of /etc/resolv.conf)"
    [[ -n "$ns" ]] || return 0
    HD_ANY=0
    for a in "$@"; do [[ "$a" == "0.0.0.0" || "$a" == "*" ]] && HD_ANY=1; done
    for n in $ns; do
        if [[ "$n" == "127.0.0.53" || "$n" == "127.0.0.54" ]]; then
            for m in $(ns_of /run/systemd/resolve/resolv.conf); do
                [[ "$m" == "127.0.0.53" || "$m" == "127.0.0.54" ]] && continue
                dns_is "$m" "$@" && return 0
            done
            continue
        fi
        dns_is "$n" "$@" && return 0
    done
    return 1
}

taken() {  # taken ИМЯ АДРЕС — отказ «порт занят чужим»: своё прежнее назад, без рестарта
    undo 0
    die port_taken "порт 53 на $2 держит чужой процесс «$1» — его не трогаю; освободи порт и повтори, прежний конфиг возвращён$SYS_BACK"
}

# free_port ADDR… — порт 53 наших адресов свободен. Чужой слушатель — не наш: не останавливаем и не
# перенастраиваем, а называем (экземпляр с ним не поднялся бы, а рестарт уронил бы и работающий).
# Единственный снос — системная служба dnsmasq, когда держит порт только она и она не DNS самого
# хоста: выключается и убирается из автозагрузки, строка ВНИМАНИЕ говорит об этом администратору.
free_port() {
    local held name addr pids ln lp
    held="$(port_holder "$@")"
    [[ -n "$held" ]] || return 0
    read -r name addr _ <<<"${held%%$'\n'*}"
    pids="$(awk '{ for (i = 3; i <= NF; i++) print $i }' <<<"$held" | sort -u | tr '\n' ' ')"
    # shellcheck disable=SC2086 — перечень pid через пробел намеренно
    if ! system_dnsmasq $pids; then
        [[ "$PLAN" -eq 1 ]] && return 0
        # назван держатель вне группы службы: служба рядом с ним порт не освобождает
        while read -r ln; do
            lp="$(awk '{ for (i = 3; i <= NF; i++) print $i }' <<<"$ln" | tr '\n' ' ')"
            # shellcheck disable=SC2086 — перечень pid через пробел намеренно
            system_dnsmasq $lp || { read -r name addr _ <<<"$ln"; break; }
        done <<<"$held"
        taken "$name" "$addr"
    fi
    # shellcheck disable=SC2046,SC2086 — адреса и pid через пробел намеренно
    if host_dns $(pid_addrs $pids); then
        [[ "$PLAN" -eq 1 ]] && return 0
        undo 0
        die dnsmasq_host_dns "порт 53 на $addr держит системная служба dnsmasq, и это DNS самого сервера (/etc/resolv.conf) — её не выключаю, иначе сервер останется без DNS; переведи DNS сервера на другой резолвер или освободи порт и повтори, прежний конфиг возвращён"
    fi
    if [[ "$PLAN" -eq 1 ]]; then
        would "systemctl disable --now $SYS_UNIT >/dev/null 2>&1 || true"
        return 0
    fi
    # какой служба была до сноса — по этому она возвращается при любом отказе после него
    if systemctl is-enabled --quiet "$SYS_UNIT" 2>/dev/null; then SYS_EN=1; fi
    if systemctl is-active --quiet "$SYS_UNIT" 2>/dev/null; then SYS_ACT=1; fi
    systemctl disable --now "$SYS_UNIT" >/dev/null 2>&1 || true
    SYS_OFF=1; SYS_ADDR="$addr"
    held="$(port_holder "$@")"
    if [[ -n "$held" ]]; then
        read -r name addr _ <<<"${held%%$'\n'*}"
        taken "$name" "$addr"
    fi
}

# bound ADDR… — 0: каждый адрес слушает главный процесс своего юнита. Юнит Type=simple «активен» сразу
# после запуска, а отказ привязки адреса приходит позже: судим по факту, опросом до ~3 с.
bound() {
    local i a mine listing miss
    for ((i = 0; i < 15; i++)); do
        mine="$(systemctl show -p MainPID --value "$RESOLVER_UNIT" 2>/dev/null || true)"
        if [[ "$mine" =~ ^[1-9][0-9]*$ ]]; then
            listing="$(ss -Hlnup 'sport = :53' 2>/dev/null || true)"
            miss=0
            for a in "$@"; do
                awk -v a="$a" -v pid="pid=$mine," '{ loc = $4; sub(/:53$/, "", loc); sub(/%.*/, "", loc) }
                    loc == a && index($0, pid) { found = 1 } END { exit !found }' <<<"$listing" \
                    || { miss=1; break; }
            done
            [[ "$miss" -eq 0 ]] && return 0
        fi
        sleep 0.2
    done
    return 1
}

ensure_program() {
    # Нужна только программа: пакет dnsmasq-base системной службы не ставит. Замок dpkg
    # ждём: на свежем хосте его первые минуты держат плановые обновления системы.
    # Пакет — установленным вручную: на хостах прежних установок dnsmasq-base стоит
    # зависимостью пакета dnsmasq, и `apt purge dnsmasq && apt autoremove` унёс бы
    # программу — экземпляр падал бы на первом же перезапуске. Отказ пометки не останавливает:
    # программа на месте (бывает и не из пакета).
    if command -v dnsmasq >/dev/null 2>&1; then
        if [[ "$PLAN" -eq 1 ]]; then
            would "apt-mark manual -o DPkg::Lock::Timeout=120 dnsmasq-base >/dev/null 2>&1 || true"
        else
            apt-mark manual -o DPkg::Lock::Timeout=120 dnsmasq-base >/dev/null 2>&1 || true
        fi
        return 0
    fi
    log "ставлю пакет dnsmasq-base…"
    if [[ "$PLAN" -eq 1 ]]; then
        would "DEBIAN_FRONTEND=noninteractive apt-get install -y -q -o DPkg::Lock::Timeout=120 dnsmasq-base >/dev/null"
    else
        DEBIAN_FRONTEND=noninteractive apt-get install -y -q -o DPkg::Lock::Timeout=120 dnsmasq-base >/dev/null \
            || die pkg_install "пакет dnsmasq-base не установился — apt-get install -y dnsmasq-base и повтори"
    fi
}

restart_service() {  # restart_service ADDR… — проверка, порт, перезапуск своего юнита, адреса заняты им
    local out
    # Синтаксис — ДО рестарта: упавший экземпляр = все пользователи без DNS. Проверка —
    # тем же главным файлом, что даёт экземпляру юнит, вместе с каталогом дополнений.
    if [[ "$PLAN" -eq 0 ]] && command -v dnsmasq >/dev/null 2>&1 \
            && ! out="$(dnsmasq --test --conf-file="$MAIN_CONF" 2>&1)"; then
        log "конфиг резолвера не прошёл проверку: $out"
        undo 1
        die dnsmasq_test "конфиг резолвера отклонён dnsmasq — см. выше; прежний возвращён"
    fi
    free_port "$@"
    run systemctl daemon-reload
    if [[ "$PLAN" -eq 1 ]]; then
        would "systemctl enable ${RESOLVER_UNIT} >/dev/null 2>&1 || true"
    else
        systemctl enable "$RESOLVER_UNIT" >/dev/null 2>&1 || true
    fi
    if ! run systemctl restart "$RESOLVER_UNIT"; then
        undo 1
        die dnsmasq_down "резолвер не перезапустился — journalctl -u ${RESOLVER_UNIT} -o short-iso -e; прежний конфиг возвращён$SYS_BACK"
    fi
    if [[ "$PLAN" -eq 0 ]] && ! systemctl is-active --quiet "$RESOLVER_UNIT"; then
        undo 1
        die dnsmasq_down "резолвер не активен после запуска — journalctl -u ${RESOLVER_UNIT} -o short-iso -e; прежний конфиг возвращён$SYS_BACK"
    fi
    if [[ "$PLAN" -eq 0 ]] && ! bound "$@"; then
        undo 1
        die dnsmasq_down "резолвер не занял адреса $* — journalctl -u ${RESOLVER_UNIT} -o short-iso -e; прежний конфиг возвращён$SYS_BACK"
    fi
    # о сносе — только при удаче своего: при отказе служба уже возвращена
    if [[ "$SYS_OFF" -eq 1 ]]; then
        warn dnsmasq_disabled "системная служба dnsmasq держала порт 53 на $SYS_ADDR — выключена и убрана из автозагрузки (systemctl disable --now $SYS_UNIT); DNS пользователям отвечает свой экземпляр $RESOLVER_UNIT"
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
