#!/bin/sh
# ─────────────────────────────────────────────────────────────────────────────
# routing-link-setup.sh — линк-туннель ВПС ↔ шлюз под условную маршрутизацию.
# Запускается НА ВПС.
#
# ЗАЧЕМ ОТДЕЛЬНЫЙ ТУННЕЛЬ. У шлюза уже есть туннель к интерфейсу AWG
# ВПС — им пользуется прежняя ручная схема на шлюзе. Трогать его нельзя: перенос
# сломал бы работающее ради ещё не запущенного. Поэтому поднимаем ВТОРОЙ туннель,
# только под фичу. Откат — погасить интерфейс, прежняя схема не заметит.
#
# ПОЧЕМУ Table = off. У пира шлюза AllowedIPs = 0.0.0.0/0 — иначе нельзя слать
# туда произвольные адреса назначения. Увидев такое, awg-quick пропишет маршрут
# ПО УМОЛЧАНИЮ, и весь трафик ВПС уйдёт в туннель до шлюза вместе с этой
# SSH-сессией. Маршрутами занимается таблица бота, поэтому Table = off.
#
# ЧТО ДЕЛАЕТ:
#   1) генерирует ключи обеих сторон и собственную обфускацию Jc…H4 (отличную
#      от профилей пользователей — одинаковая связала бы их в один отпечаток);
#      I1 — наоборот, тот же, что у устройств, и только шлюзовой стороне, при
#      смене ключей (LINK_I1 в --rekey-stage, ниже);
#   2) поднимает интерфейс на ВПС и включает автозапуск;
#   3) проверяет, что трафик в линк выведен из-под маскарада (иначе шлюз увидел
#      бы адрес ВПС вместо адреса устройства): исключение держит таблица
#      nftables awg_bot_guard бота, скрипт его не ставит — только сообщает;
#   4) пишет конфиг шлюзовой стороны ($GW_CONF_OUT, 0600). Шлюз
#      подключается командой из бота сервера AWG (токен строит бот из этого
#      конфига, режим --join-stage ниже);
#   5) обфускация линка — S2 переизбирается, пока S1 + 56 = S2 (длины init и
#      response совпали бы, рукопожатие не разбиралось).
#
# ОКРУЖЕНИЕ: LINK_IF (awglink; у второго слота — awglink2; остаются только
# [A-Za-z0-9_.-], не длиннее 15 символов), LINK_PORT (443),
# LINK_CIDR — /30 линка, из него выводятся LINK_VPS_ADDR и LINK_GW_ADDR,
# ENDPOINT_HOST (бот передаёт network.self_host, если задан, иначе
# network.server_host, в --apply, --join-stage и --rekey-stage: адрес
# ВПС сменился или на интерфейсе приватный адрес за 1:1 NAT — строка Endpoint
# конфига шлюзовой стороны правится при сборке, как порт), PEER_LAN_NETS (подсети других шлюзов — их
# префиксы в туннеле, /16 на слот, только слоту с VPN-транзитом — в AllowedIPs
# пира ВПС), LINK_I1 (только --rekey-stage: строка I1 интерфейса AWG
# сервера, её даёт бот), JOIN_ID (только --join-stage: id подключения, 16 hex,
# без него — отказ; идёт в штамп) и JOIN_PREV (--join-stage: 1 — замена
# устройства, прежние конфиги в .join-prev), AWG_CONF_DIR, GW_CONF_OUT,
# CLIENT_SUBNET — подсеть пользователей в AllowedIPs шлюзовой стороны (без неё
# режимы, которые пишут шлюзовую сторону, отказывают: код 3), LINK_KEEPALIVE —
# PersistentKeepalive линка (с 4.0.0 — у обеих сторон, и в $CONF стороны ВПС)
# в ритме пиров устройств, «25-35» или одиночное число; пусто или непонятное
# значение — «25-35». Значения даёт core окружением, своих источников у
# скрипта нет.
# GW_CONF_OUT (/root/gw-<линк>.conf) — источник и для документа конфигурации,
# который сервер шлёт агенту шлюза по каналу конфигурации (агент сервера,
# awgbot/agent/slots/cfg/desired.py): агент читает его сам и делает те же поправки Endpoint, AllowedIPs и
# PersistentKeepalive, что и здесь, — этот скрипт для документа не зовётся
# (зовётся только для смены ключей линка, режимы --rekey-* ниже).
#
# ЗАПУСК:
#   sudo sh routing-link-setup.sh              # показать план
#   sudo sh routing-link-setup.sh --apply      # поднять
#   sudo sh routing-link-setup.sh --rekey      # новые ключи линка (смена/снятие шлюза)
#   sudo sh routing-link-setup.sh --rollback   # снять
# КТО ЗАПУСКАЕТ. Режимы, которые зовёт бот (ниже: --adopt, --reassert, --rekey,
# --rekey-*, --join-*, --rollback), запускает по его просьбе core (link.slot_run,
# awgbot/core/link/slot.py) копией из каталога поставки: режим — из закрытого
# перечня, окружение — только ключи этого скрипта и только по форме значения
# (окружение бота не наследуется), AWG_CONF_DIR называет core; срок — 110 с вместе с
# ожиданием замка линка (два прогона по одному линку разом не идут). --apply
# при развёртывании — заданием core route.provision. Юнит awg-link@<if> и
# человек запускают копию в /usr/local/sbin сами.
# Два режима зовёт юнит awg-link@<if>, руками они не нужны:
#   --reassert   довести обвязку и переподнять линк после загрузки (ExecStart)
#   --down       опустить линк (ExecStop; через скрипт, а не путём к awg-quick)
# Один режим зовут восстановление бэкапа и старт бота:
#   --adopt      линк с конфигом и без юнита (бэкап на пустом сервере): шаблон
#                юнита, enable --now экземпляра; шаблон прежнего вида — переписать
# Один режим зовёт вторая половина обновления сервера (install/lib/updpost.sh):
#   --unit       шаблон юнита, отличный от поставки, переписать и перечитать юниты; линки
#                не перезапускаются. Итог — «unit: rewritten|current|none»
# Четыре режима зовёт основной бот при смене ключей линка тем же устройством
# по каналу конфигурации («🔑 Ключи линка», agent/slots/rekey/),
# руками они не нужны. Меняются ключи обеих сторон, PSK и обфускация; порт
# (живой ListenPort из $CONF) и адреса /30 — те же; хост Endpoint — из
# ENDPOINT_HOST (network.self_host или network.server_host), без него — из
# $GW_CONF_OUT.
# Окружение — как у --apply (AllowedIPs шлюзовой стороны собираются заново).
# Шлюз из $GW_CONF_OUT.next сверяет только Address и берёт ключи, PSK и
# обфускацию; Endpoint, AllowedIPs и keepalive при переключении остаются из
# стоящего у него конфига (их ведёт документ конфигурации).
# Итог — последней строкой «rekey: staged|committed|reverted|dropped»:
#   --rekey-stage   новые конфиги в $CONF.next и $GW_CONF_OUT.next, живые не тронуты;
#                   LINK_I1 (бот: строка I1 интерфейса AWG сервера как
#                   есть) — строкой I1 только в шлюзовую сторону: сигнатурный пакет
#                   шлёт инициатор рукопожатия; сторона ВПС I1 не получает никогда,
#                   прочие режимы (--apply, --rekey) — тоже без I1
#   --rekey-commit  живые → .prev, .next → живые, awg-quick down/up линка;
#                   не поднялся — .prev назад, код 1
#   --rekey-revert  .next снять; был коммит — .prev назад и переподнять линк
#   --rekey-drop    убрать .next и .prev (переход зафиксирован или снят)
# Три режима зовёт агент сервера при подключении шлюза командой (awgbot/agent/slots/join):
#   --join-stage    линк слота на ключах токена: новые ключи и обфускация Jc…H4,
#                   без PSK и без I1 (их ставит смена ключей после кода), в
#                   конфиге стороны ВПС — штамп «# awg-bot: сопряжение <JOIN_ID>»
#                   (по нему файервол держит карантин); JOIN_PREV=1 (замена
#                   устройства) — сначала живые конфиги обеих сторон в .join-prev
#                   (если их там ещё нет); линк поднимается сразу. Итог — «join: staged»
#   --join-revert   .join-prev на место и линк на прежних ключах (замена отменена,
#                   срок вышел, код не подтверждён) — «join: reverted»; нечего — «join: nothing»
#   --join-drop     убрать .join-prev (верный код) — «join: dropped»
# ФОРМА ЗНАЧЕНИЙ. LINK_IF, LINK_PORT (1–65535), LINK_CIDR, адреса сторон в /30,
# CLIENT_SUBNET, ENDPOINT_HOST (имя или
# адрес IPv4), ROUTING_TABLE (число) и пути конфигов и шаблона юнита
# (абсолютные, без «..» и знаков оболочки) проверяются до любых действий:
# значение не по форме не исправляется — отказ, код 3, ничего не меняется.
# ─────────────────────────────────────────────────────────────────────────────

set -e
# Справка — до проверок формы и чтения настроек: её читают и до установки, и на
# хосте с испорченными настройками (там она нужнее всего).
case "${1:-}" in -h|--help) awk 'NR>1 && !/^#/{exit} NR>1' "$0"; exit 0 ;; esac

# Форма значений — до любых действий. Они приходят из окружения (бот) и из
# настроек установки, а идут в строки команд, в конфиги AWG обеих сторон и в
# арифметику: строка с пробелом, «;», кавычкой или переводом строки стала бы
# там командой или лишней строкой конфига (PostUp исполняет awg-quick). Значение
# не по форме не исправляется, а отвергается. Значение — ровно одна строка.
is_ip4() {      # адрес IPv4: четыре числа 0–255
    printf '%s\n' "$1" | awk -F. '
        NR > 1 || NF != 4 { bad = 1 }
        { for (i = 1; i <= 4; i++) if ($i !~ /^[0-9]+$/ || length($i) > 3 || $i + 0 > 255) bad = 1 }
        END { exit (bad || NR != 1) }'
}
is_net4() {     # подсеть IPv4: адрес/длина 0–32
    case "$1" in */*) ;; *) return 1 ;; esac
    is_ip4 "${1%/*}" || return 1
    printf '%s\n' "${1#*/}" | awk 'NR > 1 || $0 !~ /^[0-9]+$/ || length($0) > 2 || $0 + 0 > 32 { bad = 1 } END { exit (bad || NR != 1) }'
}
is_num() {      # $1 — целое без знака не больше $2
    printf '%s\n' "$1" | awk -v max="$2" 'NR > 1 || $0 !~ /^[0-9]+$/ || length($0) > 10 || $0 + 0 > max + 0 { bad = 1 } END { exit (bad || NR != 1) }'
}
is_host() {     # имя или адрес IPv4 сервера: буквы, цифры, точка, дефис
    printf '%s\n' "$1" | awk 'NR > 1 || length($0) < 1 || length($0) > 253 || $0 !~ /^[A-Za-z0-9][A-Za-z0-9.-]*$/ { bad = 1 } END { exit (bad || NR != 1) }'
}
is_path() {     # абсолютный путь без «..» и без знаков, значимых для оболочки
    printf '%s\n' "$1" | awk 'NR > 1 || $0 !~ /^\/[A-Za-z0-9\/._+@-]*$/ || $0 ~ /(^|\/)\.\.(\/|$)/ { bad = 1 } END { exit (bad || NR != 1) }'
}
bad_value() { echo "routing-link-setup.sh: ОШИБКА[arg_shape]: $1 не по форме — ничего не меняю" >&2; exit 3; }

LINK_IF="$(printf '%s' "${LINK_IF:-awglink}" | tr -cd 'A-Za-z0-9_.-' | cut -c1-15)"
case "$LINK_IF" in ""|[!A-Za-z0-9]*) bad_value "имя интерфейса линка (LINK_IF)" ;; esac
# 443 ПО УМОЛЧАНИЮ, а не характерный для туннелей порт: UDP на 443 неотличим от
# QUIC и теряется в общем потоке, тогда как 51830 сам себя объявляет VPN. Порт —
# первое, что видит DPI, и менять его дороже, чем выбрать сразу. Занят чем-то
# другим — переопредели: LINK_PORT=... routing-link-setup.sh --apply
LINK_PORT="${LINK_PORT:-443}"
is_num "$LINK_PORT" 65535 && [ "$LINK_PORT" != "0" ] || bad_value "порт линка (LINK_PORT)"
# /30 линка: адреса сторон выводятся из него (первый — ВПС, второй — шлюз),
# чтобы второй слот задавался одной переменной.
LINK_CIDR="${LINK_CIDR:-10.99.99.0/30}"
is_net4 "$LINK_CIDR" || bad_value "подсеть линка (LINK_CIDR)"       # до арифметики ниже
_cidr_base="${LINK_CIDR%/*}"
_cidr_last="${_cidr_base##*.}"
_cidr_head="${_cidr_base%.*}"
LINK_VPS_ADDR="${LINK_VPS_ADDR:-$_cidr_head.$(( _cidr_last + 1 ))}"
LINK_GW_ADDR="${LINK_GW_ADDR:-$_cidr_head.$(( _cidr_last + 2 ))}"
# Подсеть пользователей — от core окружением: идёт только в AllowedIPs шлюзовой
# стороны; её наличие и форма проверяются после разбора режима.
CLIENT_SUBNET="${CLIENT_SUBNET:-}"
is_ip4 "$LINK_VPS_ADDR"  || bad_value "адрес сервера в линке (LINK_VPS_ADDR)"
is_ip4 "$LINK_GW_ADDR"   || bad_value "адрес шлюза в линке (LINK_GW_ADDR)"
[ -z "${ENDPOINT_HOST:-}" ] || is_host "$ENDPOINT_HOST" || bad_value "внешний адрес сервера (ENDPOINT_HOST)"
[ -z "${ROUTING_TABLE:-}" ] || is_num "${ROUTING_TABLE:-}" 4294967295 || bad_value "номер таблицы маршрутов (ROUTING_TABLE)"
# PersistentKeepalive линка — в том же ритме, что у пиров устройств (значение
# даёт core). Прибитые 25 секунд — метроном ванильного
# WireGuard: на простаивающем туннеле он виден без всякой расшифровки, а линк
# простаивает ровно тогда, когда за ним никто не ходит. Диапазон разбирают
# тулзы AmneziaWG 3.x (u16_range_from_string) — их поставка и ставит обеим
# сторонам. Одиночное число тут законно: его ставят ради пользователей
# дореформенного поколения, и линк тогда честно повторяет их ритм.
LINK_KEEPALIVE="${LINK_KEEPALIVE:-25-35}"
case "$LINK_KEEPALIVE" in
    ''|*[!0-9-]*|-*|*-|*-*-*) LINK_KEEPALIVE="25-35" ;;
esac
AWG_CONF_DIR="${AWG_CONF_DIR:-/etc/amnezia/amneziawg}"
CONF="$AWG_CONF_DIR/$LINK_IF.conf"
GW_CONF_OUT="${GW_CONF_OUT:-/root/gw-$LINK_IF.conf}"
# Подсети за другими шлюзами: в AllowedIPs
# пира ВПС в конфиге шлюза — тогда awg-quick сам ставит маршруты в них через
# линк. Приходит от бота при сборке; пусто — как раньше.
PEER_LAN_NETS="$(printf '%s' "${PEER_LAN_NETS:-}" | tr -cd '0-9./ ' | tr ' ' '\n' \
    | grep -E '^[0-9]{1,3}(\.[0-9]{1,3}){3}/[0-9]{1,2}$' | paste -sd' ' - 2>/dev/null || true)"
gw_allowed_ips() {             # подсеть пользователей, /30 линка, чужие подсети — через запятую
    _a="$CLIENT_SUBNET, $LINK_CIDR"
    for _n in $PEER_LAN_NETS; do _a="$_a, $_n"; done
    printf '%s' "$_a"
}
# Юнит — ШАБЛОН по интерфейсу (awg-link@awglink, awg-link@awglink2): линков
# может быть несколько, по одному на слот шлюза.
UNIT_TEMPLATE="${UNIT_TEMPLATE:-/etc/systemd/system/awg-link@.service}"
UNIT_INSTANCE="awg-link@$LINK_IF.service"
# Юнит агента сервера — то же имя, что AGENT_UNIT_PATH в awg-bot.sh.
AGENT_UNIT="awg-agent.service"
for _p in "$AWG_CONF_DIR" "$GW_CONF_OUT" "$UNIT_TEMPLATE"; do
    is_path "$_p" || bad_value "путь ($_p)"
done

# Версия КОНТРАКТА ЛИНКА: формат конфига шлюза плюс набор обфускации, который
# обе стороны обязаны понимать одинаково. Бампается, когда меняется генерация
# конфига здесь, — тогда шлюзы переходят на него сменой ключей линка.
#
# Сверять её автоматически некому и не нужно: несовпадающие H1..H4/S1..S4/I1..I5
# ломают хендшейк, линк не встаёт, и бот сообщает об этом сам своим тиком
# живости. Штамп нужен человеку — чтобы на шлюзе было видно, чем его ставили.
LINK_CONTRACT="1"

MODE="plan"
REKEY=0
JOIN=0
CONF_WAS=""                     # прежний конфиг стороны сервера, снятый сменой ключей или сопряжением
JOIN_ID="$(printf '%s' "${JOIN_ID:-}" | tr -cd '0-9a-f' | cut -c1-16)"
case "${1:-}" in
    --apply)    MODE="apply" ;;
    # Новые ключи линка при живом линке: смена или снятие шлюза. Прежняя
    # машина теряет линк по построению — ей ничего не нужно сообщать.
    --rekey)    MODE="apply"; REKEY=1 ;;
    --reassert) MODE="reassert" ;;
    # Линк, конфиг которого уже лежит (восстановление бэкапа на пустом сервере
    # разложило его файлы), а юнита нет: поставить шаблон, включить экземпляр
    # и поднять — тем же --reassert. Ключи и файлы не трогает. Идемпотентно.
    --adopt)    MODE="adopt" ;;
    # ExecStop юнита: опустить линк. Через скрипт, а не абсолютным путём к
    # awg-quick — тулзы ставятся туда, куда собрал make, и захардкоженный
    # /usr/bin однажды не сошёлся: ExecStop падал, интерфейс оставался жить.
    --down)     MODE="down" ;;
    # Обновление сервера: шаблон юнита, поставленный прежней версией, сам не
    # меняется — порядок остановки с агентом доходит до стоящих серверов только так.
    --unit)     MODE="unit" ;;
    --rollback) MODE="rollback" ;;
    # Смена ключей линка каналом (бот на ВПС ведёт переход, шлюз подтверждает):
    # stage — новые ключи и обфускация в .next обеих сторон, живые не тронуты;
    # commit — живые → .prev, .next → живые, линк переподнят; revert — .prev
    # назад (или просто снять .next, если коммита не было); drop — убрать .prev
    # и .next после фиксации.
    --rekey-stage)  MODE="rekey-stage" ;;
    --rekey-commit) MODE="rekey-commit" ;;
    --rekey-revert) MODE="rekey-revert" ;;
    --rekey-drop)   MODE="rekey-drop" ;;
    --join-stage)   MODE="apply"; JOIN=1 ;;
    --join-revert)  MODE="join-revert" ;;
    --join-drop)    MODE="join-drop" ;;
    ""|--plan)  MODE="plan" ;;
    -h|--help)  awk 'NR>1 && !/^#/{exit} NR>1' "$0"; exit 0 ;;
    *) echo "ОШИБКА[usage]: неизвестный аргумент: $1" >&2; exit 2 ;;
esac
# Подсеть пользователей нужна только режимам, которые пишут шлюзовую сторону
# (AllowedIPs): юнит (--reassert, --down), откат и приём конфига зовут скрипт без неё.
[ -z "$CLIENT_SUBNET" ] || is_net4 "$CLIENT_SUBNET" || bad_value "подсеть пользователей (CLIENT_SUBNET)"
case "$MODE" in apply|rekey-stage)
    [ -n "$CLIENT_SUBNET" ] || {
        echo "routing-link-setup.sh: ОШИБКА[arg_missing]: нет значения: подсеть пользователей (CLIENT_SUBNET) — ничего не меняю" \
             "(значение даёт служба хоста; руками — из /etc/awg-bot/core/routing.env)" >&2
        exit 3; } ;;
esac

[ "$(id -u)" = "0" ] || { echo "ОШИБКА[not_root]: нужен root"; exit 1; }

say()  { printf '%s\n' "$*"; }
step() { printf '\n── %s\n' "$*"; }
# Команда — программой и аргументами, а не строкой: значение из окружения или
# настроек доходит до программы одним аргументом и оболочкой второй раз не
# разбирается (строка через `sh -c` сделала бы командой любой «;» или `$(…)`,
# пропущенный проверкой формы). Печатается та же строка, что исполняется.
run()  {
    if [ "$MODE" = "plan" ]; then printf '  would: %s\n' "$*"
    else printf '  $ %s\n' "$*"; "$@"; fi
}
# То же для команды, чей отказ не мешает (юнита или интерфейса уже нет): её
# stderr уходит в /dev/null, код проглатывается — ровно как в строке, которая
# печатается.
run_quiet() {
    if [ "$MODE" = "plan" ]; then printf '  would: %s 2>/dev/null || true\n' "$*"
    else printf '  $ %s 2>/dev/null || true\n' "$*"; "$@" 2>/dev/null || true; fi
}

# Юнит обязан ссылаться на ПОСТОЯННЫЙ путь, поэтому скрипт сначала ставит себя
# рядом с прочими локальными админскими командами и только потом пишет ExecStart.
#
# Прежде туда уходил `readlink -f "$0"` — каталог, ОТКУДА запустили. Поставка
# распаковывается во временный, а systemd-tmpfiles вычищает его через десять
# дней. Автозапуск умирал молча: интерфейс уже стоял, RemainAfterExit держал
# юнит «активным», и обнаруживалось это только при первой перезагрузке — уже в
# виде отказа без связи с каким-либо действием.
self_path() {    # постоянный путь скрипта — тот, что ставит install_self и называет юнит
    printf '/usr/local/sbin/%s' "$(basename "$(readlink -f "$0")")"
}
install_self() {
    _src="$(readlink -f "$0")"
    _dst="$(self_path)"
    if [ "$_src" != "$_dst" ]; then
        mkdir -p /usr/local/sbin
        install -m 0755 "$_src" "$_dst" || return 1
        printf '  $ install -m 0755 %s %s\n' "$_src" "$_dst" >&2
    fi
    printf '%s' "$_dst"          # только путь в stdout — его подхватит SELF
}

# Шаблон юнита: один файл на все линки, экземпляр — по имени интерфейса.
# Реассерт зовёт этот же скрипт с LINK_IF из имени экземпляра. $SELF —
# постоянный путь скрипта (install_self), выставляется до вызова.
unit_text() {
    cat <<UNITEOF
[Unit]
Description=awg-bot: линк-туннель до шлюза условной маршрутизации (%i)
After=network-online.target
Wants=network-online.target
# Остановка идёт в порядке, обратном запуску: агент сервера гасится раньше линков
# и закрывает сессии каналов со шлюзами, пока линки стоят. Без порядка при
# перезагрузке сервера линк снимался первым, конец сессии уходил в снятый
# интерфейс, и шлюз держал мёртвую сессию до keepalive ядра — десятки минут.
Before=$AGENT_UNIT

[Service]
Type=oneshot
RemainAfterExit=yes
Environment=LINK_IF=%i
# --reassert, а не только awg-quick: после загрузки линк сверяется с конфигом
# (порт) и переподнимается, если ядро с ним разошлось.
ExecStart=$SELF --reassert
ExecStop=$SELF --down
# Предел запуска обязателен: агент ждёт конца запуска линков (Before= выше), и
# oneshot без предела, зависший на awg-quick, держал бы агента и бота вечно.
# Обычный --reassert — awg-quick up или down/up и чтение таблицы nft, секунды;
# две минуты покрывают и загрузку модуля ядра на медленном диске.
TimeoutStartSec=2min

[Install]
WantedBy=multi-user.target
UNITEOF
}
write_unit_template() {
    unit_text > "$UNIT_TEMPLATE"
}
# Шаблон — наш файл целиком: нынешний только тот, что отрисовала бы unit_text,
# любая другая строка (прежний выпуск, правка руками) — переписывается. Иначе
# следующая правка шаблона до стоящих серверов не дошла бы. Свои строки
# администратор кладёт в drop-in (awg-link@.service.d/), их файл не трогается.
unit_current() {
    SELF="$(self_path)"
    unit_text | cmp -s - "$UNIT_TEMPLATE"
}

# Исключение линка из маскарада держит таблица nftables awg_bot_guard: бот
# собирает её из линков в каталоге конфигов и ставит через core при каждой
# сверке, файл загрузки таблицы переживает перезагрузку. Скрипт исключение не
# ставит — иначе было бы две точки правды; здесь только проверка словами: нет
# исключения — шлюз увидит адрес ВПС вместо адреса пользователя, его собственный
# маскарад по подсети пользователей не сработает, и трафик молча перестанет
# ходить. Сразу после --apply исключения ещё нет: его ставит сверка бота после
# скрипта, и это не отказ.
nat_exempt_check() {
    if nft list table inet awg_bot_guard 2>/dev/null | grep -Eq "oifname != .*\"$LINK_IF\".*masquerade"; then
        say "  исключение из маскарада есть (таблица awg_bot_guard)"
    else
        say "  исключение из маскарада поставит сверка бота (таблица awg_bot_guard)"
    fi
    return 0
}

# ── ключи, обфускация и конфиги обеих сторон: общее для --apply и перехода ────
rnd() {   # $1=min $2=max
    _r="$(od -An -N4 -tu4 /dev/urandom | tr -d ' ')"
    echo $(( _r % ($2 - $1 + 1) + $1 ))
}
# H1..H4 берём из НЕПЕРЕСЕКАЮЩИХСЯ полос: одинаковые или пересекающиеся
# значения ломают распознавание типов пакетов, а близкие к штатным 1..4 сводят
# смысл обфускации на нет.
#
# ДИАПАЗОНЫ, а не одиночные числа (умеет amneziawg v3+). Одно фиксированное
# значение на тип пакета — это стабильная сигнатура: DPI достаточно заметить,
# что первые четыре байта у потока всегда одни и те же. С диапазоном заголовок
# выбирается заново для каждого пакета, и такой признак пропадает.
h_range() {   # $1=нижняя граница полосы, $2=верхняя
    _lo=$(rnd "$1" $(( $2 - 200000 )))
    printf '%s-%s' "$_lo" "$(( _lo + $(rnd 50000 150000) ))"
}
gen_keys() {   # новые ключи обеих сторон, PSK и обфускация — в переменные
    VPS_PRIV="$(awg genkey)"
    VPS_PUB="$(printf '%s' "$VPS_PRIV" | awg pubkey)"
    GW_PRIV="$(awg genkey)"
    GW_PUB="$(printf '%s' "$GW_PRIV" | awg pubkey)"
    PSK="$(awg genpsk)"
    JC=$(rnd 3 10);    JMIN=$(rnd 8 15);   JMAX=$(rnd 40 70)
    S1=$(rnd 15 150);  S2=$(rnd 15 150);   S3=$(rnd 15 150);  S4=$(rnd 15 150)
    # S1 + 56 == S2 ломает разбор рукопожатия (длина init совпадает с response) —
    # переизбираем S2, как делает awg-server-init.sh; иначе ~0,4 % линков не встают
    while [ $((S1 + 56)) -eq "$S2" ]; do S2=$(rnd 15 150); done
    H1=$(h_range 5 500000000)
    H2=$(h_range 500000001 1000000000)
    H3=$(h_range 1000000001 1500000000)
    H4=$(h_range 1500000001 2000000000)
}
write_vps_conf() {   # $1 = куда: конфиг стороны ВПС, 0600
    cat > "$1" <<CONFEOF
# Линк ВПС ↔ шлюз для условной маршрутизации. Сгенерировано routing-link-setup.sh.
# Маршрутами занимается бот (таблица $(printf '%s' "${ROUTING_TABLE:-100}")), поэтому Table = off.
[Interface]
Address = $LINK_VPS_ADDR/30
ListenPort = $LINK_PORT
PrivateKey = $VPS_PRIV
Table = off
Jc = $JC
Jmin = $JMIN
Jmax = $JMAX
S1 = $S1
S2 = $S2
S3 = $S3
S4 = $S4
H1 = $H1
H2 = $H2
H3 = $H3
H4 = $H4

[Peer]
PublicKey = $GW_PUB
PresharedKey = $PSK
AllowedIPs = 0.0.0.0/0
PersistentKeepalive = $LINK_KEEPALIVE
CONFEOF
    chmod 600 "$1"
    join_conf "$1" stamp
}
join_conf() {   # $1 = конфиг, $2 = stamp|plain: на ключах токена — без PSK; стороне ВПС — штамп сопряжения
    [ "$JOIN" = "1" ] || return 0
    _stamp=""
    [ "${2:-}" = "stamp" ] && _stamp="# awg-bot: сопряжение $JOIN_ID"
    STAMP="$_stamp" awk 'NR == 1 && ENVIRON["STAMP"] != "" { print ENVIRON["STAMP"] } !/^PresharedKey = / { print }' \
        "$1" > "$1.join" && cat "$1.join" > "$1" && rm -f "$1.join"
    chmod 600 "$1"
}
write_gw_conf() {   # $1 = куда, $2 = Endpoint (хост:порт): конфиг стороны шлюза, 0600
    # Без комментариев: файл до человека не доходит — его читает core (link.slot_side) и везёт на шлюз
    # сопряжение, а в конфиге линка core допускает из комментариев только штамп. AllowedIPs узкие
    # намеренно: 0.0.0.0/0 увёл бы весь трафик шлюза в туннель, нужны только подсеть пользователей
    # (обратный трафик) и сам линк.
    cat > "$1" <<GWEOF
[Interface]
Address = $LINK_GW_ADDR/30
PrivateKey = $GW_PRIV
Jc = $JC
Jmin = $JMIN
Jmax = $JMAX
S1 = $S1
S2 = $S2
S3 = $S3
S4 = $S4
H1 = $H1
H2 = $H2
H3 = $H3
H4 = $H4

[Peer]
PublicKey = $VPS_PUB
PresharedKey = $PSK
Endpoint = $2
AllowedIPs = $(gw_allowed_ips)
PersistentKeepalive = $LINK_KEEPALIVE
GWEOF
    chmod 600 "$1"
    gw_conf_i1 "$1"
    join_conf "$1" plain
}
gw_conf_i1() {   # $1 = конфиг стороны шлюза: строка I1 после H4 — только в --rekey-stage и только с LINK_I1
    [ "$MODE" = "rekey-stage" ] || return 0
    _i1="$(printf '%s' "${LINK_I1:-}" | tr -d '\r\n')"
    [ -n "$_i1" ] || return 0
    LINK_I1_LINE="I1 = $_i1" awk '{ print } /^H4 = / && !done { print ENVIRON["LINK_I1_LINE"]; done = 1 }' "$1" > "$1.i1"
    cat "$1.i1" > "$1" && rm -f "$1.i1"
    chmod 600 "$1"
}
link_restart() {   # переподнять линк ВПС на том, что лежит в $CONF; 0 — поднялся
    ip link show "$LINK_IF" >/dev/null 2>&1 && { awg-quick down "$LINK_IF" >/dev/null 2>&1 || true; }
    awg-quick up "$LINK_IF"
}

# ── смена ключей линка: режимы перехода ──────────────────────────────────────
# Порт, адреса /30 и Endpoint — те же: меняются ключи обеих сторон, PSK и
# обфускация. Строка «rekey: …» последней — итог для бота.
if [ "$MODE" = "rekey-stage" ]; then
    [ -f "$CONF" ] && [ -f "$GW_CONF_OUT" ] || { say "ОШИБКА[no_conf]: линк $LINK_IF не настроен — менять нечего"; exit 1; }
    umask 077
    _port="$(awk '/^ListenPort/{print $3; exit}' "$CONF")"
    # хост — из настроек бота (ENDPOINT_HOST), как у --apply и документа:
    # /root/gw-*.conf после «✏️ Домен» помнит прежний
    if [ -n "${ENDPOINT_HOST:-}" ] && [ -n "$_port" ]; then
        _ep="$ENDPOINT_HOST:$_port"
    else
        _ep="$(awk '/^Endpoint/{print $3; exit}' "$GW_CONF_OUT")"
    fi
    [ -n "$_ep" ] && [ -n "$_port" ] || { say "ОШИБКА[conf_incomplete]: в конфигах линка нет Endpoint или ListenPort"; exit 1; }
    LINK_PORT="$_port"
    # смена начинается, когда прежняя закончена: оставшийся .prev — от неё, и возврат этой смены до переключения
    # поставил бы ключи позапрошлой поверх живых
    rm -f "$CONF.prev" "$GW_CONF_OUT.prev"
    gen_keys
    write_vps_conf "$CONF.next"
    write_gw_conf "$GW_CONF_OUT.next" "$_ep"
    say "rekey: staged"
    exit 0
fi
if [ "$MODE" = "rekey-commit" ]; then
    [ -f "$CONF.next" ] && [ -f "$GW_CONF_OUT.next" ] || { say "ОШИБКА[no_next]: новых ключей ($CONF.next) нет — сначала --rekey-stage"; exit 1; }
    umask 077
    cp -p "$CONF" "$CONF.prev"
    cp -p "$GW_CONF_OUT" "$GW_CONF_OUT.prev"
    install -m 600 "$CONF.next" "$CONF"
    install -m 600 "$GW_CONF_OUT.next" "$GW_CONF_OUT"
    rm -f "$CONF.next" "$GW_CONF_OUT.next"
    if ! link_restart; then
        # новые ключи не подняли интерфейс — прежние назад, интерфейс на них
        install -m 600 "$CONF.prev" "$CONF"; install -m 600 "$GW_CONF_OUT.prev" "$GW_CONF_OUT"
        rm -f "$CONF.prev" "$GW_CONF_OUT.prev"
        link_restart || true
        say "ОШИБКА[link_down_reverted]: линк на новых ключах не поднялся — прежние ключи на месте"
        exit 1
    fi
    say "rekey: committed"
    exit 0
fi
if [ "$MODE" = "rekey-revert" ]; then
    umask 077
    rm -f "$CONF.next" "$GW_CONF_OUT.next"
    if [ -f "$CONF.prev" ]; then
        install -m 600 "$CONF.prev" "$CONF"
        [ -f "$GW_CONF_OUT.prev" ] && install -m 600 "$GW_CONF_OUT.prev" "$GW_CONF_OUT"
        rm -f "$CONF.prev" "$GW_CONF_OUT.prev"
        link_restart || { say "ОШИБКА[link_down_prev]: линк на прежних ключах не поднялся"; exit 1; }
    fi
    say "rekey: reverted"
    exit 0
fi
if [ "$MODE" = "rekey-drop" ]; then
    rm -f "$CONF.next" "$GW_CONF_OUT.next" "$CONF.prev" "$GW_CONF_OUT.prev"
    say "rekey: dropped"
    exit 0
fi

# ── сопряжение: возврат прежнего устройства и уборка ─────────────────────────
if [ "$MODE" = "join-revert" ]; then
    umask 077
    [ -f "$CONF.join-prev" ] || { say "join: nothing"; exit 0; }
    install -m 600 "$CONF.join-prev" "$CONF"
    [ -f "$GW_CONF_OUT.join-prev" ] && install -m 600 "$GW_CONF_OUT.join-prev" "$GW_CONF_OUT"
    # отложенное — прочь только после подъёма: повтор возврата иначе ответил бы «нечего» при лежащем линке
    link_restart || { say "ОШИБКА[link_down_prev]: линк на прежних ключах не поднялся"; exit 1; }
    rm -f "$CONF.join-prev" "$GW_CONF_OUT.join-prev"
    say "join: reverted"
    exit 0
fi
if [ "$MODE" = "join-drop" ]; then
    rm -f "$CONF.join-prev" "$GW_CONF_OUT.join-prev"
    say "join: dropped"
    exit 0
fi

if [ "$MODE" = "down" ]; then
    ip link show "$LINK_IF" >/dev/null 2>&1 && run awg-quick down "$LINK_IF"
    exit 0
fi

if [ "$MODE" = "adopt" ]; then
    [ -f "$CONF" ] || { say "ОШИБКА[no_conf]: конфига линка $CONF нет — принимать нечего"; exit 1; }
    SELF="$(install_self)" || { say "ОШИБКА[self_install]: скрипт линка не встал в /usr/local/sbin"; exit 1; }
    if [ ! -f "$UNIT_TEMPLATE" ] || ! unit_current; then
        write_unit_template
        run systemctl daemon-reload
    fi
    run systemctl enable --now "$UNIT_INSTANCE"
    nat_exempt_check
    exit 0
fi

if [ "$MODE" = "unit" ]; then
    [ -f "$UNIT_TEMPLATE" ] || { say "unit: none"; exit 0; }
    unit_current && { say "unit: current"; exit 0; }
    SELF="$(install_self)" || { say "ОШИБКА[self_install]: скрипт линка не встал в /usr/local/sbin"; exit 1; }
    write_unit_template
    # Экземпляры не перезапускаются: порядок остановки действует с перечитывания,
    # а перезапуск линка рвал бы трафик шлюзов ради строки, которой ещё не время.
    run systemctl daemon-reload
    say "unit: rewritten"
    exit 0
fi

if [ "$MODE" = "reassert" ]; then
    [ -f "$CONF" ] || { say "линк не настроен ($CONF нет) — нечего поднимать"; exit 0; }
    if ip link show "$LINK_IF" >/dev/null 2>&1; then
        # Поднятый линк переподнимаем только если ядро разошлось с конфигом:
        # порт сменили руками в conf — перезапуск юнита обязан это применить,
        # а не молча оставить старый.
        _want="$(awk '/^ListenPort/{print $3; exit}' "$CONF" 2>/dev/null)"
        _live="$(awg show "$LINK_IF" listen-port 2>/dev/null)"
        if [ -n "$_want" ] && [ -n "$_live" ] && [ "$_want" != "$_live" ]; then
            say "  порт линка в конфиге $_want, в ядре $_live — переподнимаю"
            run awg-quick down "$LINK_IF"
            run awg-quick up "$LINK_IF"
        fi
    else
        run awg-quick up "$LINK_IF"
    fi
    nat_exempt_check
    exit 0
fi

# ── откат ────────────────────────────────────────────────────────────────────
if [ "$MODE" = "rollback" ]; then
    step "Снятие линка $LINK_IF"
    run_quiet systemctl disable --now "$UNIT_INSTANCE"
    run_quiet awg-quick down "$LINK_IF"
    # с линком — и прежние ключи замены (.join-prev) и перехода (.next/.prev):
    # снятому слоту ключи прежнего устройства ни к чему
    run rm -f "$CONF" "$GW_CONF_OUT" "$CONF.join-prev" "$GW_CONF_OUT.join-prev" \
        "$CONF.next" "$CONF.prev" "$GW_CONF_OUT.next" "$GW_CONF_OUT.prev"
    # шаблон юнита общий на все линки: снимаем, только если экземпляров не осталось
    if ! ls /etc/systemd/system/multi-user.target.wants/awg-link@*.service >/dev/null 2>&1; then
        run rm -f "$UNIT_TEMPLATE"
    fi
    run systemctl daemon-reload
    say ""
    say "Готово. Туннель шлюза и обвязка хоста не тронуты."
    exit 0
fi

# ── предполётные проверки ────────────────────────────────────────────────────
# Диапазонные H1..H4 понимают только утилиты v3+. Со старыми конфиг не
# разберётся, и линк не поднимется — проверяем ДО генерации, а не после.
if awg --version 2>/dev/null | grep -q 'v1\.'; then
    say "ОШИБКА[awg_gen1]: amneziawg-tools первого поколения ($(awg --version 2>/dev/null))."
    say "  Нужны v3+: диапазонные H1..H4 и совместимость с модулем ядра."
    say "  Собери из github.com/amnezia-vpn/amneziawg-tools и повтори."
    exit 1
fi
for t in awg awg-quick; do
    command -v "$t" >/dev/null 2>&1 || {
        say "ОШИБКА[tool_missing]: $t не найден. Собери amneziawg-tools из исходников."
        exit 1; }
done
# Порядок проверок важен: свой же поднятый линк держит порт, и проверка порта
# первой сообщала бы «порт занят» вместо «уже настроено» — диагноз, уводящий в
# сторону ровно после успешного запуска.
if [ "$JOIN" = "1" ]; then
    [ -n "$JOIN_ID" ] || { say "ОШИБКА[arg_missing]: нет JOIN_ID — сопряжение без id не ставлю"; exit 1; }
    step "0. Линк слота на ключах токена"
    umask 077
    if [ "${JOIN_PREV:-0}" != "1" ]; then
        # новый слот: отложенное прежним владельцем номера не его — отмена вернула бы ключи снятого шлюза
        rm -f "$CONF.join-prev" "$GW_CONF_OUT.join-prev"
    elif [ -f "$CONF" ] && ! grep -q '^# awg-bot: сопряжение ' "$CONF"; then
        # замена устройства: прежние ключи — на случай отмены. Штамп — линк уже на ключах токена прежней команды:
        # настоящие отложены ею; штампа нет — настоящие сейчас живые, а отложенное раньше устарело
        rm -f "$GW_CONF_OUT.join-prev"
        cp -p "$CONF" "$CONF.join-prev"
        [ -f "$GW_CONF_OUT" ] && cp -p "$GW_CONF_OUT" "$GW_CONF_OUT.join-prev"
    fi
    if [ -f "$CONF" ]; then
        _jport="$(awk '/^ListenPort/{print $3; exit}' "$CONF")"
        [ -n "$_jport" ] && LINK_PORT="$_jport"
        CONF_WAS="$(cat "$CONF")"
        run_quiet awg-quick down "$LINK_IF"
        run rm -f "$CONF"
    fi
fi
if [ "$REKEY" = "1" ] && [ -f "$CONF" ]; then
    step "0. Смена ключей линка"
    say "  прежний конфиг линка снимается, ключи генерируются заново"
    CONF_WAS="$(cat "$CONF")"
    run_quiet awg-quick down "$LINK_IF"
    # отложенное заменой и переходом — ключи шлюза, которого у линка больше нет (как при --rollback)
    run rm -f "$CONF" "$CONF.join-prev" "$GW_CONF_OUT.join-prev" \
        "$CONF.next" "$CONF.prev" "$GW_CONF_OUT.next" "$GW_CONF_OUT.prev"
fi
if [ -f "$CONF" ] && [ "$MODE" = "apply" ]; then
    say ""
    say "Линк уже настроен: $CONF существует."
    if ip link show "$LINK_IF" >/dev/null 2>&1; then
        say "Интерфейс $LINK_IF поднят — делать нечего."
        say "Состояние:  awg show $LINK_IF"
        say "Конфиг для шлюза: $GW_CONF_OUT"
    else
        say "Интерфейс $LINK_IF НЕ поднят. Поднять из существующего конфига:"
        say "    awg-quick up $LINK_IF"
    fi
    say ""
    say "Пересоздать с нуля: сначала $0 --rollback — сменятся ключи, и шлюз"
    say "придётся перенастроить заново."
    exit 0
fi
if ss -lnup 2>/dev/null | grep -q ":$LINK_PORT "; then
    say "ОШИБКА[port_taken]: порт $LINK_PORT занят кем-то другим (конфига $CONF нет)."
    say "Кто держит:  ss -lnup | grep :$LINK_PORT"
    say "Взять другой:  LINK_PORT=51834 $0 --apply"
    exit 1
fi

ENDPOINT_HOST="${ENDPOINT_HOST:-$(ip -4 addr show scope global 2>/dev/null \
    | awk '/inet /{print $2}' | cut -d/ -f1 | head -1)}"
[ -n "$ENDPOINT_HOST" ] || { say "ОШИБКА[no_endpoint]: не определён внешний адрес. Задай ENDPOINT_HOST=..."; exit 1; }

say "Параметры:"
say "  интерфейс         : $LINK_IF ($LINK_VPS_ADDR ↔ $LINK_GW_ADDR)"
say "  порт              : $LINK_PORT"
say "  эндпоинт для шлюза: $ENDPOINT_HOST:$LINK_PORT"
say "  конфиг сервера AWG: $CONF"
say "  конфиг для шлюза  : $GW_CONF_OUT"
if [ "$MODE" = "plan" ]; then
    say ""
    say "(режим показа: ключи не генерируются, ничего не меняется — добавь --apply)"
    say ""
    say "Будет сделано:"
    say "  1. awg genkey ×2 + genpsk, случайная обфускация"
    say "  2. записать $CONF (Table = off!) и поднять awg-quick up $LINK_IF"
    say "  3. проверить исключение $CLIENT_SUBNET → $LINK_IF из маскарада (таблица awg_bot_guard бота)"
    say "  4. юнит $UNIT_INSTANCE + enable"
    say "  5. записать конфигурацию шлюза в $GW_CONF_OUT"
    exit 0
fi

# ── 1. ключи и обфускация ────────────────────────────────────────────────────
step "1. Ключи и обфускация"
umask 077
gen_keys
say "  ключи сгенерированы, обфускация своя (не совпадает с профилями пользователей)"

# ── 2. конфиг и подъём ───────────────────────────────────────────────────────
step "2. Конфиг $CONF и подъём интерфейса"
say "  Table = off — иначе AllowedIPs=0.0.0.0/0 у пира увёл бы весь трафик сервера AWG"
say "  в шлюз вместе с этой SSH-сессией"
mkdir -p "$AWG_CONF_DIR"
write_vps_conf "$CONF"
if ! run awg-quick up "$LINK_IF"; then
    # Сторона сервера без поднятого линка и без стороны шлюза (её ключ был только в памяти) —
    # половина линка: повтор --apply принял бы её за настроенный линк. Конфиг — к прежнему:
    # не было — снят, был (смена ключей, сопряжение) — вернулся вместе с линком на нём.
    run_quiet awg-quick down "$LINK_IF"
    if [ -n "$CONF_WAS" ]; then
        printf '%s\n' "$CONF_WAS" > "$CONF"
        chmod 600 "$CONF"
        run_quiet awg-quick up "$LINK_IF"
    else
        run rm -f "$CONF"
    fi
    say "ОШИБКА[link_down_reverted]: линк $LINK_IF не поднялся — конфиг стороны сервера AWG возвращён к прежнему"
    exit 1
fi

# ── 3. линк вне маскарада ────────────────────────────────────────────────────
step "3. Исключение линка из маскарада"
say "  Таблица бота маскарадит всю $CLIENT_SUBNET, кроме линков. Без исключения шлюз"
say "  увидел бы адрес сервера AWG вместо адреса пользователя — и различать пользователей стало бы нечем."
nat_exempt_check

# ── 4. автозапуск ────────────────────────────────────────────────────────────
step "4. Автозапуск"
SELF="$(install_self)"
write_unit_template
run systemctl daemon-reload
run systemctl enable "$UNIT_INSTANCE"

# ── 5. конфиг для шлюза ────────────────────────────────────────────────────
step "5. Конфиг для шлюза → $GW_CONF_OUT"
write_gw_conf "$GW_CONF_OUT" "$ENDPOINT_HOST:$LINK_PORT"
say "  записан (права 600 — внутри приватный ключ и psk)"

step "Проверка"
say "  awg show $LINK_IF"
say "  ip -br addr show $LINK_IF"

if [ "$JOIN" = "1" ]; then
    say "join: staged"
    exit 0
fi
say ""
say "Линк обвязки маршрутизации: $LINK_IF"
