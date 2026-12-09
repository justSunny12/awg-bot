#!/usr/bin/env bash
#
# awg-server-init.sh — сервер AmneziaWG с нуля на чистом хосте: конфиг
# интерфейса с ключами, общий PSK, ip_forward, автозагрузка awg-quick@.
#
# Сервер создаёт установщик: параметры генерируются здесь, бот читает их
# живьём из конфига интерфейса (второго источника истины не появляется).
# Установка с сохранёнными настройками передаёт AWG_IF и AWG_QUICK_DIR из
# настроек (`awg.interface`), каталог конфигов — `AWG_CORE_AWG_DIR` в `core.env`,
# если конфиг этого интерфейса на месте:
# после переезда профилей сервер стоит не на awg0, и второй на awg0 не нужен.
# Второй интерфейс переезда профилей по просьбе бота создаёт core заданием
# iface.define (имя, префикс подсети и порт — параметрами по форме, каталог
# конфигов — его константа, срок 180 с) копией скрипта из каталога поставки.
# Файервол и NAT пользователей — не здесь: их ведёт бот в таблице awg_bot_guard
# (README §6b).
#
# РАСКЛАДКА: сервер — .1, пользователи с .2 (network.ip_host_start: 2). Так у
# приватного резолвера появляется адрес, на котором кто-то отвечает: dnsmasq
# слушает прямо на адресе интерфейса. Конфиг уже есть — адрес сервера берётся
# из него как есть, конфиг не трогается.
#
# ОБФУСКАЦИЯ — классический скалярный набор Jc/Jmin/Jmax/S1/S2/H1..H4 в
# диапазонах приложения Amnezia: его понимает любой клиент поколения 3.x.
# Диапазонные H и S3/S4 — дело переезда профилей, а не первой установки.
#
# ИДЕМПОТЕНТНО: конфиг есть — ничего не трогает, печатает его топологию.
# Адреса IPv4 в конфиге нет — подсеть и адрес сервера пустые, а не умолчание:
# подставленная подсеть ушла бы в настройки как подсеть живого сервера.
#
# Использование (root):
#   awg-server-init.sh [--plan]           # создать, если нет; печатает KEY=VALUE
#   awg-server-init.sh --read             # только прочитать готовый: конфига нет — код 1, ничего не создаёт
# Окружение: AWG_IF (awg0), AWG_QUICK_DIR (каталог awg-quick, /etc/amnezia/amneziawg),
#            SUBNET_PREFIX (10.8.1), LISTEN_PORT (случайный 20000-60000).
set -euo pipefail

AWG_IF="${AWG_IF:-awg0}"
AWG_QUICK_DIR="${AWG_QUICK_DIR:-/etc/amnezia/amneziawg}"
SUBNET_PREFIX="${SUBNET_PREFIX:-10.8.1}"
LISTEN_PORT="${LISTEN_PORT:-}"
CONF="$AWG_QUICK_DIR/$AWG_IF.conf"
PSK_FILE="$AWG_QUICK_DIR/wireguard_psk.key"
SYSCTL_FILE="/etc/sysctl.d/99-awg-bot.conf"

# --read — чтение установщиком уже найденного конфига: исчезни он между проверкой и запуском, ветка
# создания завела бы сервер там, где его только читали
PLAN=0; READ=0
case "${1:-}" in --plan) PLAN=1 ;; --read) READ=1 ;; esac
[[ "${1:-}" == "-h" || "${1:-}" == "--help" ]] && { awk 'NR>1 && !/^#/{exit} NR>1' "$0"; exit 0; }
die() { local code="$1"; shift; printf '[awg-server:ОШИБКА[%s]] %s\n' "$code" "$*" >&2; exit 1; }
say() { printf '[awg-server] %s\n' "$*" >&2; }
[[ "$PLAN" -eq 1 || "$READ" -eq 1 || "${EUID:-$(id -u)}" -eq 0 ]] || die not_root "нужен root"
[[ "$SUBNET_PREFIX" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || die arg_shape "SUBNET_PREFIX вида X.Y.Z, получено '$SUBNET_PREFIX'"

SERVER_HOST_OCTET="1"      # адрес сервера в подсети; у прежней раскладки .0

emit() {  # KEY=VALUE для установщика — на stdout, всё прочее на stderr; подсеть не узнать — пустые подсеть и адрес
    local cidr="" srv=""
    if [[ -n "$SUBNET_PREFIX" ]]; then cidr="$SUBNET_PREFIX.0/24"; srv="$SUBNET_PREFIX.$SERVER_HOST_OCTET"; fi
    printf 'AWG_IF=%s\nCONF=%s\nLISTEN_PORT=%s\nSUBNET_PREFIX=%s\nSUBNET_CIDR=%s\nSERVER_ADDR=%s\nCREATED=%s\n' \
        "$AWG_IF" "$CONF" "$1" "$SUBNET_PREFIX" "$cidr" "$srv" "$2"
}

if [[ -f "$CONF" ]]; then
    # первая строка — не конвейером в head: под pipefail head роняет писателя SIGPIPE, когда строк больше
    port="$(sed -nE 's/^ListenPort *= *([0-9]+).*/\1/p' "$CONF")"; port="${port%%$'\n'*}"
    # адреса всех строк Address, в строке — через запятую (как util/probenet.iface_addrs);
    # первый не из блока пиров-зондов кворума резерва (169.254.88.0/24 — не подсеть пользователей)
    addrs="$(sed -nE 's/^[[:space:]]*Address[[:space:]]*=[[:space:]]*//p' "$CONF" | sed 's/#.*//' | tr ',' '\n' \
             | sed -nE 's/^[[:space:]]*([0-9]+\.[0-9]+\.[0-9]+\.[0-9]+)(\/[0-9]+)?[[:space:]]*$/\1/p')"
    addr="$(printf '%s\n' "$addrs" | { grep -v '^169\.254\.88\.' || true; } | { grep . || true; })"; addr="${addr%%$'\n'*}"
    [[ -n "$addr" ]] || { addr="$(printf '%s\n' "$addrs" | { grep . || true; })"; addr="${addr%%$'\n'*}"; }
    if [[ -n "$addr" ]]; then
        SUBNET_PREFIX="${addr%.*}"
        # Адрес сервера берём КАК ЕСТЬ: у прежней раскладки он .0, и объявить
        # его .1 значило бы отдать первому устройству адрес самого сервера.
        SERVER_HOST_OCTET="${addr##*.}"
    else
        # адреса IPv4 нет (только IPv6 или строки Address нет вовсе): умолчание или --subnet
        # выдали бы чужую подсеть за подсеть этого сервера — пусто, подсеть спросят или оставят настройки
        SUBNET_PREFIX=""
    fi
    say "сервер уже есть: $CONF (порт ${port:-?}, адрес ${addr:-?}) — не трогаю"
    emit "${port:-}" 0
    exit 0
fi
[[ "$READ" -eq 0 ]] || die no_conf "конфига $CONF нет — читать нечего, сервер не создаю"

for t in awg awg-quick; do
    command -v "$t" >/dev/null 2>&1 && continue
    [[ "$PLAN" -eq 1 ]] && { say "would: $t ещё нет — его ставит установка"; continue; }
    die tool_missing "$t не найден"
done
if ! modprobe amneziawg 2>/dev/null; then
    [[ "$PLAN" -eq 1 ]] || die module "модуль amneziawg не грузится"
fi

rnd() {  # rnd MIN MAX — из /dev/urandom: shuf есть не везде, а $RANDOM даёт
         # только 15 бит, тогда как H1..H4 берутся из всего диапазона uint32
    local span=$(( $2 - $1 + 1 )) n
    n="$(od -An -N4 -tu4 < /dev/urandom | tr -d ' \n')"
    printf '%s' "$(( $1 + n % span ))"
}
[[ -n "$LISTEN_PORT" ]] || LISTEN_PORT="$(rnd 20000 60000)"
[[ "$LISTEN_PORT" =~ ^[0-9]+$ ]] || die arg_shape "LISTEN_PORT — число"

# ── обфускация: диапазоны приложения Amnezia ─────────────────────────────────
JC="$(rnd 3 10)"; JMIN=50; JMAX=1000
S1="$(rnd 15 150)"
S2="$(rnd 15 150)"
# S1 + 56 == S2 ломает разбор рукопожатия: длина init-пакета совпадает с
# response — переизбираем S2, пока не разойдутся
while [[ $((S1 + 56)) -eq "$S2" ]]; do S2="$(rnd 15 150)"; done
# H1..H4 — четыре РАЗНЫХ значения; повтор означает два типа пакетов с одним
# заголовком, и приёмник их не различит
H=""                                  # четыре значения через пробел
while [[ "$(wc -w <<<"$H")" -lt 4 ]]; do
    v="$(rnd 5 2147483647)"
    dup=0
    for x in $H; do [[ "$x" == "$v" ]] && dup=1; done
    if [[ "$dup" -eq 0 ]]; then H="$H $v"; fi
done
read -r H1 H2 H3 H4 <<<"$H"

if [[ "$PLAN" -eq 1 ]]; then
    say "would: создать $CONF (порт $LISTEN_PORT, адрес ${SUBNET_PREFIX}.1/24, Jc=$JC S1=$S1 S2=$S2), $PSK_FILE, $SYSCTL_FILE, enable awg-quick@$AWG_IF"
    emit "$LISTEN_PORT" 0
    exit 0
fi

umask 077
mkdir -p "$AWG_QUICK_DIR"; chmod 700 "$AWG_QUICK_DIR"
priv="$(awg genkey)"
[[ -f "$PSK_FILE" ]] || awg genpsk > "$PSK_FILE"
chmod 600 "$PSK_FILE"

tmp="$CONF.new"
cat > "$tmp" <<CONF_EOF
[Interface]
Address = ${SUBNET_PREFIX}.1/24
ListenPort = $LISTEN_PORT
PrivateKey = $priv
Jc = $JC
Jmin = $JMIN
Jmax = $JMAX
S1 = $S1
S2 = $S2
H1 = $H1
H2 = $H2
H3 = $H3
H4 = $H4
CONF_EOF
chmod 600 "$tmp"; mv -f "$tmp" "$CONF"
say "создан $CONF: порт $LISTEN_PORT, адрес ${SUBNET_PREFIX}.1/24, пользователи с .2"

# ip_forward — сейчас и после перезагрузки, отдельным файлом (rollback его снимает)
printf 'net.ipv4.ip_forward = 1\n' > "$SYSCTL_FILE"; chmod 644 "$SYSCTL_FILE"
sysctl -q -w net.ipv4.ip_forward=1

# автозагрузка: в host-режиме интерфейс поднимает awg-quick@, и его надо включить
systemctl enable --now "awg-quick@$AWG_IF" >/dev/null 2>&1 \
    || { awg-quick down "$AWG_IF" >/dev/null 2>&1 || true; rm -f "$CONF"; die iface_down_removed "awg-quick@$AWG_IF не поднялся — конфиг убран, смотри journalctl -u awg-quick@$AWG_IF -o short-iso"; }
say "awg-quick@$AWG_IF включён и поднят"
emit "$LISTEN_PORT" 1
