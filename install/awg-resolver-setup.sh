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
# ОДИН ВЛАДЕЛЕЦ. Главный файл, юнит, conf.d/awgbot-resolver.conf (адреса пользователей) и
# conf.d/awgbot-intercept.conf (адреса перехвата обвязки условной маршрутизации — их называет
# routing-host-setup.sh входом intercept) ведёт этот скрипт, оба файла — одной функцией по двум
# спискам адресов. Каждый файл есть, только пока есть его адреса: файл резолвера без адресов
# пользователей читался бы как «резолвер пользователей есть». Общие строки (апстримы, защиты) —
# в файле резолвера, без него — в файле перехвата. Апстримы — как в прежних выпусках: с
# резолвером пользователей 1.1.1.1 и 1.0.0.1, под одним перехватом 1.1.1.1 и 9.9.9.9 (второй
# провайдер — запасной на случай отказа первого). В conf.d рядом лежит файл списков доменов (его
# пишет служба хоста). Экземпляр живёт, пока ему есть что слушать: без единого адреса он сел бы
# на все адреса хоста — тогда он остановлен, его файлы и юнит сняты.
# СНОС И ЗАМОК. Системную службу dnsmasq (исключение ниже) выключают только прогоны по действию
# администратора, чей исход доходит до него строкой: install/add/remove и intercept со словом
# --takeover (его даёт только развёртывание обвязки из бота). Загрузка, откат, обновление и
# снятие перехвата её не выключают — отказ dnsmasq_system: о лежащем адресе скажет монитор.
# Меняющие входы идут по одному (flock): иначе перехват, читающий файл резолвера, и переезд,
# переписывающий его, теряли бы адрес друг друга, а возврат системной службы одного прогона
# перемешался бы со сносом другого.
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
# Список DoH-эндпоинтов (NXDOMAIN) — один у этого скрипта и у обвязки шлюза: правится в
# обоих разом.
#
# СОСЕД. Резолвер администратора (awg-admin-dns-setup.sh) — отдельный экземпляр
# dnsmasq со своим юнитом и конфигом на 10.255.53.53: имена SMB локальных сетей шлюзов
# для устройств администратора, остальное он отдаёт сюда (server=<адрес этого
# резолвера>). Этот скрипт его не трогает: server= к новому адресу подтягивает
# бот — в финале переезда (сразу после remove старого адреса) и на старте.
#
# РЕЖИМЫ:
#   install [--no-takeover] ADDR  поставить программу (если её нет), свои файлы и юнит,
#                  добавить ADDR, запустить; --no-takeover — системную службу не
#                  выключать (обновление: его строку администратор может не увидеть)
#   add ADDR       добавить адрес к слушаемым (второй интерфейс переезда)
#   remove ADDR    снять адрес (старый интерфейс после финала переезда)
#   status         ADDRS=… ACTIVE=0|1 в stdout; код 0 — адреса пользователей есть и экземпляр жив
#   plan ADDR      что сделал бы install, ничего не меняя (без root)
#   intercept [--takeover] ADDR…  адреса перехвата обвязки условной маршрутизации (резолвер
#                  пользователей не обязателен): программа — если её нет, свои файлы,
#                  перезапуск — только если что-то сменилось или экземпляр не держит
#                  свои адреса
#   unintercept    снять адреса перехвата: программу не ставит, файл назад не
#                  возвращает; есть адреса пользователей — перезапуск, только если файл
#                  перехвата был; нет — экземпляр остановлен, свои файлы и юнит сняты
#
# Разбор порта 53, снос системной службы и ожидание привязки — часть install/lib/dnsport.sh.
#
# ОКРУЖЕНИЕ: RESOLVER_DIR (/etc/awgbot-dns), RESOLVER_UNIT (awgbot-dns), UNIT_FILE
# (/etc/systemd/system/<RESOLVER_UNIT>.service), UPSTREAMS ("1.1.1.1 1.0.0.1"),
# UPSTREAMS_ICPT ("1.1.1.1 9.9.9.9"), RESOLVER_LOCK (/run/awgbot-dns.lock).
# Идемпотентно. Коды: 0 — сделано, 1 — ошибка, 2 — неверный вызов.

set -euo pipefail

RESOLVER_DIR="${RESOLVER_DIR:-/etc/awgbot-dns}"
RESOLVER_UNIT="${RESOLVER_UNIT:-awgbot-dns}"
UNIT_FILE="${UNIT_FILE:-/etc/systemd/system/$RESOLVER_UNIT.service}"
UPSTREAMS="${UPSTREAMS:-1.1.1.1 1.0.0.1}"
UPSTREAMS_ICPT="${UPSTREAMS_ICPT:-1.1.1.1 9.9.9.9}"
LOCK="${RESOLVER_LOCK:-/run/awgbot-dns.lock}"
MAIN_CONF="$RESOLVER_DIR/dnsmasq.conf"
CONF_D="$RESOLVER_DIR/conf.d"
RESOLVER_CONF="$CONF_D/awgbot-resolver.conf"
INTERCEPT_CONF="$CONF_D/awgbot-intercept.conf"

MODE="${1:-}"; ADDR="${2:-}"
log()  { printf '[resolver] %s\n' "$*"; }
die()  { local code="$1"; shift; printf '[resolver:ОШИБКА[%s]] %s\n' "$code" "$*" >&2; exit 1; }
warn() { local code="$1"; shift; printf '[resolver:ВНИМАНИЕ[%s]] %s\n' "$code" "$*" >&2; }
SYS_UNIT="dnsmasq.service"      # системная служба пакета dnsmasq — чужая, кроме случая сноса
PLAN=0
TAKEOVER=1                      # 0 — системную службу не выключать: отказ dnsmasq_system (dnsport.sh)
FIRST=0                        # файла резолвера до вызова не было (первая установка)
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
# shellcheck source=install/lib/dnsport.sh
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/dnsport.sh"
# Снос системной службы — только вместе с удачей своего экземпляра: выход после сноса мимо undo (отказ программы
# под set -e, срез по сроку) возвращает и службу, и свои прежние файлы.
on_exit() { [[ "$SYS_OFF" -eq 1 ]] || return 0; undo 1; }
trap on_exit EXIT
# код выхода по сигналу — 128 + его номер, как у оболочки без ловушки
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

valid_addr() { [[ "$1" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]]; }

take_lock() {  # меняющие входы — по одному (шапка, «СНОС И ЗАМОК»)
    exec 9>"$LOCK"
    flock -w 120 9 || die locked "резолвер уже настраивается другим прогоном — повтори позже"
}

icpt_addrs() {  # адреса перехвата из своего файла, через пробел
    [[ -f "$INTERCEPT_CONF" ]] || return 0
    sed -nE 's/^listen-address=([0-9.]+)$/\1/p' "$INTERCEPT_CONF" | tr '\n' ' '
}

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

render_common() {  # render_common АПСТРИМ… — апстримы и защиты в stdout
    local a
    echo "no-resolv"
    for a in "$@"; do echo "server=$a"; done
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

drop_file() {  # drop_file DST — свой файл снять; прежний — в сторону (undo вернёт)
    local prev
    [[ -f "$1" ]] || return 0
    if [[ "$PLAN" -eq 1 ]]; then printf '  would: снять %s\n' "$1"; return 0; fi
    prev="$(mktemp)"; cp "$1" "$prev"; rm -f "$1"
    STAGED_DST[${#STAGED_DST[@]}]="$1"; STAGED_PREV[${#STAGED_PREV[@]}]="$prev"
}

conf_addrs() {  # все адреса, которые слушает экземпляр по своему каталогу дополнений, через пробел
    local f
    for f in "$CONF_D"/*.conf; do
        [[ -f "$f" ]] || continue
        sed -nE 's/^listen-address=([0-9.]+)$/\1/p' "$f"
    done | awk '!seen[$0]++' | tr '\n' ' '
}

uniq_words() { printf '%s\n' "$@" | awk 'NF && !seen[$0]++' | tr '\n' ' '; }

# stage_files "АДРЕСА ПОЛЬЗОВАТЕЛЕЙ" "АДРЕСА ПЕРЕХВАТА" — свои файлы под два списка (через пробел): файл резолвера
# есть ⇔ есть адреса пользователей, файл перехвата есть ⇔ есть адреса перехвата; общие строки — в файле резолвера,
# без него — в файле перехвата со своими апстримами (шапка, «ОДИН ВЛАДЕЛЕЦ»). Оба списка пусты — слушать нечего.
stage_files() {
    local users="$1" icpt="$2" tmp a
    [[ -n "${users// /}${icpt// /}" ]] || die no_addrs "нечего слушать: список адресов пуст"
    # shellcheck disable=SC2086 — список адресов через пробел намеренно
    [[ "$PLAN" -eq 1 && -n "${users// /}" ]] && printf '  would: слушать %s\n' "$(echo $users)"
    tmp="$(mktemp)"; render_main > "$tmp"; put_file "$tmp" "$MAIN_CONF"
    if [[ -n "${users// /}" ]]; then
        tmp="$(mktemp)"
        {
            echo "# Сгенерировано awg-resolver-setup.sh — резолвер пользователей awg-bot."
            echo "# Руками не править: файл переписывается при переезде профилей."
            for a in $users; do echo "listen-address=$a"; done
            # shellcheck disable=SC2086 — апстримы через пробел намеренно
            render_common $UPSTREAMS
        } > "$tmp"
        put_file "$tmp" "$RESOLVER_CONF"
    else
        drop_file "$RESOLVER_CONF"
    fi
    tmp="$(mktemp)"; render_unit > "$tmp"; put_file "$tmp" "$UNIT_FILE"
    if [[ -n "${icpt// /}" ]]; then
        tmp="$(mktemp)"
        {
            echo "# Сгенерировано awg-resolver-setup.sh — адреса перехвата DNS обвязки условной"
            echo "# маршрутизации (routing-host-setup.sh). Руками не править."
            for a in $icpt; do echo "listen-address=$a"; done
            # shellcheck disable=SC2086 — апстримы через пробел намеренно
            [[ -n "${users// /}" ]] || render_common $UPSTREAMS_ICPT
        } > "$tmp"
        put_file "$tmp" "$INTERCEPT_CONF"
    else
        drop_file "$INTERCEPT_CONF"
    fi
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
    sys_back "$1"
    # Первая установка гасит экземпляр, только если его главный файл или юнит заведены ею же (юнит без конфига
    # падал бы на каждой загрузке): экземпляр, который уже слушал файл, чужой для этого вызова (адрес перехвата),
    # поднимается на прежних файлах. Адресов не осталось вовсе — экземпляр сел бы на все адреса хоста: тоже гаснет.
    if [[ -z "$(conf_addrs)" ]] || { [[ "$FIRST" -eq 1 ]] && [[ ! -f "$MAIN_CONF" || ! -f "$UNIT_FILE" ]]; }; then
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

verify() {  # verify ADDR — отвечает ли адрес (если есть чем спросить)
    [[ "$PLAN" -eq 1 ]] && return 0
    if command -v dig >/dev/null 2>&1; then
        dig +time=3 +tries=1 +short "@$1" example.com >/dev/null 2>&1 \
            || log "предупреждение: dig @$1 не ответил — адрес ещё не поднят или апстрим недоступен"
    fi
}

# Без лишнего: программа и привязка всех адресов экземпляра — перехват обвязки он слушает вместе с адресами
# пользователей.
do_install() {
    local have
    have="$(listen_addrs)"
    # shellcheck disable=SC2086 — список адресов через пробел намеренно
    has_addr "$ADDR" $have || have="$have $ADDR"
    [[ -f "$RESOLVER_CONF" ]] || FIRST=1
    # программа — до юнита: его ExecStart называет её путь
    ensure_program
    stage_files "$have" "$(icpt_addrs)"
    # shellcheck disable=SC2046,SC2086 — список адресов через пробел намеренно
    restart_service $(uniq_words $have $(conf_addrs))
    verify "$ADDR"
    log "резолвер слушает: ${have# }"
}

need_root() { [[ "${EUID:-$(id -u)}" -eq 0 ]] || die not_root "нужен root"; }

case "$MODE" in
    install|plan)
        [[ "$MODE" == "plan" ]] && PLAN=1
        if [[ "$MODE" == "install" && "$ADDR" == "--no-takeover" ]]; then TAKEOVER=0; ADDR="${3:-}"; fi
        valid_addr "$ADDR" || { echo "[resolver:ОШИБКА[arg_shape]] нужен адрес: $0 $MODE 10.8.1.1" >&2; exit 2; }
        [[ "$PLAN" -eq 1 ]] || { need_root; take_lock; }
        do_install
        ;;
    add)
        valid_addr "$ADDR" || { echo "[resolver:ОШИБКА[arg_shape]] нужен адрес: $0 add 10.9.1.1" >&2; exit 2; }
        need_root; take_lock
        # конфига ещё нет — это первая установка (под тем же замком)
        [[ -f "$RESOLVER_CONF" ]] || { do_install; exit 0; }
        have="$(listen_addrs)"
        # shellcheck disable=SC2086 — список адресов через пробел намеренно
        has_addr "$ADDR" $have && { log "уже слушаем $ADDR"; exit 0; }
        stage_files "$have $ADDR" "$(icpt_addrs)"
        # shellcheck disable=SC2046,SC2086 — список адресов через пробел намеренно
        restart_service $(uniq_words $have "$ADDR" $(conf_addrs))
        verify "$ADDR"
        # shellcheck disable=SC2086 — список адресов через пробел намеренно (listen_addrs кончает его пробелом)
        all="$(echo $have "$ADDR")"
        log "добавлен $ADDR; слушаем: $all"
        ;;
    remove)
        valid_addr "$ADDR" || { echo "[resolver:ОШИБКА[arg_shape]] нужен адрес: $0 remove 10.8.1.1" >&2; exit 2; }
        need_root; take_lock
        [[ -f "$RESOLVER_CONF" ]] || { log "конфига нет — снимать нечего"; exit 0; }
        have="$(listen_addrs)"
        # shellcheck disable=SC2086 — список адресов через пробел намеренно
        has_addr "$ADDR" $have || { log "$ADDR и так не слушали"; exit 0; }
        keep=""
        for a in $have; do [[ "$a" == "$ADDR" ]] || keep="$keep $a"; done
        [[ -n "${keep// /}" ]] || die last_addr "$ADDR — последний адрес; снять его значит оставить пользователей без DNS"
        stage_files "$keep" "$(icpt_addrs)"
        # shellcheck disable=SC2046,SC2086 — список адресов через пробел намеренно
        restart_service $(uniq_words $keep $(conf_addrs))
        log "снят $ADDR; слушаем:$keep"
        ;;
    status)
        have="$(listen_addrs)"
        active=0; systemctl is-active --quiet "$RESOLVER_UNIT" 2>/dev/null && active=1
        printf 'ADDRS=%s\nACTIVE=%s\n' "${have% }" "$active"
        [[ -n "${have// /}" && "$active" -eq 1 ]]
        ;;
    intercept)
        shift
        TAKEOVER=0
        if [[ "${1:-}" == "--takeover" ]]; then TAKEOVER=1; shift; fi
        [[ $# -gt 0 ]] || { echo "[resolver:ОШИБКА[arg_shape]] нужен адрес перехвата: $0 intercept 10.255.53.1" >&2; exit 2; }
        for a in "$@"; do
            valid_addr "$a" || { echo "[resolver:ОШИБКА[arg_shape]] адрес перехвата не по форме: $0 intercept 10.255.53.1" >&2; exit 2; }
        done
        need_root; take_lock
        [[ -f "$RESOLVER_CONF" ]] || FIRST=1
        # программа — только когда её нет: пометка пакета на каждом прогоне (и на каждой загрузке) ждала бы
        # замка dpkg; установленным вручную пакет помечает развёртывание
        command -v dnsmasq >/dev/null 2>&1 || ensure_program
        have="$(listen_addrs)"
        stage_files "$have" "$*"
        all="$(conf_addrs)"
        # ничего не сменилось и экземпляр держит свои адреса — без перезапуска: он сбросил бы кэш имён
        # shellcheck disable=SC2086 — список адресов через пробел намеренно
        if [[ ${#STAGED_DST[@]} -eq 0 ]] && systemctl is-active --quiet "$RESOLVER_UNIT" 2>/dev/null && bound 1 $all; then
            log "резолвер уже слушает: ${all% }"
            exit 0
        fi
        # shellcheck disable=SC2086 — список адресов через пробел намеренно
        restart_service $all
        log "резолвер слушает: ${all% }"
        ;;
    unintercept)
        need_root; take_lock
        TAKEOVER=0
        have="$(listen_addrs)"
        if [[ -n "${have// /}" ]]; then
            [[ -f "$INTERCEPT_CONF" ]] || { log "адресов перехвата нет — менять нечего"; exit 0; }
            drop_file "$INTERCEPT_CONF"
            # shellcheck disable=SC2046 — список адресов через пробел намеренно
            restart_service $(conf_addrs)
            log "адреса перехвата сняты; резолвер слушает: ${have% }"
            exit 0
        fi
        # адресов пользователей нет — без перехвата экземпляру нечего слушать (без адреса он сел бы на все адреса
        # хоста): он остановлен, свои файлы и юнит сняты; файл списков службы хоста остаётся
        if [[ ! -f "$INTERCEPT_CONF" && ! -f "$RESOLVER_CONF" && ! -f "$MAIN_CONF" && ! -f "$UNIT_FILE" ]]; then
            log "резолвер не заведён — снимать нечего"; exit 0
        fi
        systemctl disable --now "$RESOLVER_UNIT" >/dev/null 2>&1 || true
        rm -f "$INTERCEPT_CONF" "$RESOLVER_CONF" "$MAIN_CONF" "$UNIT_FILE"
        systemctl daemon-reload 2>/dev/null || true
        # каталоги — только пустые: в conf.d могут лежать списки доменов службы хоста
        rmdir "$CONF_D" "$RESOLVER_DIR" 2>/dev/null || true
        log "резолверу нечего слушать — экземпляр остановлен, его файлы и юнит сняты"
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
