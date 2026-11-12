#!/bin/sh
# ─────────────────────────────────────────────────────────────────────────────
# routing-host-setup.sh — базовый обвяз ВПС под условную маршрутизацию.
# Разовая подготовка хоста под условную маршрутизацию.
#
# СТАВИТСЯ ОДИН РАЗ — и на горячую не меняется: править базовый NAT боевого
# сервера ради фичи неоправданно. Бот разворачивает обвяз одной кнопкой, а
# дальше только проверяет его наличие (routing.self_check).
#
# ЧТО ДЕЛАЕТ:
#   1) адрес для перехвата DNS. Есть резолвер бота (awg-resolver-setup.sh,
#      dnsmasq на <подсеть>.1) — перехват ведёт на него, dummy не нужен.
#      Прежняя схема (резолвера нет или его адрес ещё вшит в конфиги
#      пользователей) — dummy-интерфейс со своим адресом;
#   2) конфиг dnsmasq: при резолвере бота — только адрес перехвата, остальное
#      (апстримы, защиты) ведёт резолвер; иначе полный, слушать ТОЛЬКО на
#      своём адресе (0.0.0.0 перекрыл бы 127.0.0.53 systemd-resolved);
#   3) перехват :53 подсети пользователей на dnsmasq — чтобы выданные конфиги
#      с DNS=1.1.1.1 продолжали работать без перевыпуска ссылок; адрес резолвера
#      админа (ADMIN_DNS, из app.client_config.admin_dns, умолчание
#      10.255.53.53) — мимо перехвата; отказ DoT (tcp/853). Всё это — своя
#      таблица nftables `inet awg_bot_dns`, целиком одной операцией ядра. На
#      живом хосте её ставит и core (--dns-table): при своём старте, если её
#      нет (первый старт после обновления — без перезагрузки), и тактом сверки,
#      если её снесли, — только пока обвязка закреплена юнитом
#      awg-bot-routing.service; прежние правила iptables (DNAT, RETURN,
#      REJECT 853) снимаются после того, как таблица встала;
#   4) разрешения INPUT (:53) и FORWARD для подсети пользователей — правилами
#      iptables: это уживание с чужой политикой DROP (ufw, Docker), а отменить
#      чужой отказ можно только разрешением в ЕГО цепочке; FORWARD — с меткой
#      -m comment awg-bot, откат снимает только свои; MASQUERADE подсети и
#      исключения из него скрипт не ставит — их ведёт бот nft-таблицей
#      awg_bot_guard (см. README §6b), а правила прежней схемы снимает;
#   5) снимает чужой via-маршрут до подсети пользователей: она connected через
#      awg-интерфейс, и любой маршрут поверх уводил бы ответы в никуда.
#
# ЧЕГО НЕ ДЕЛАЕТ: не поднимает линк-туннель до шлюза (отдельный шаг, требует
# настройки на обеих сторонах).
#
# КТО ЗАПУСКАЕТ. Кнопкой «🚀 Развернуть» в разделе условной маршрутизации
# (services.routing_provision): --apply и --install-unit по просьбе бота
# запускает core одним заданием (route.provision, awgbot/core/route/provision.py)
# копией из каталога поставки; окружение бота скрипту не наследуется.
# --dns-table зовёт сам core (свой старт, такт). Руками — для разбора и отката.
#
# ЗАПУСК:
#   sudo sh routing-host-setup.sh                 # показать план, ничего не менять
#   sudo sh routing-host-setup.sh --apply         # применить
#   sudo sh routing-host-setup.sh --install-unit  # закрепить от ребута (systemd)
#   sudo sh routing-host-setup.sh --dns-table     # только таблица перехвата DNS и отказа DoT
#   sudo sh routing-host-setup.sh --rollback      # откатить всё, что поставил
#
# --dns-table — только таблица п.3: dnsmasq, dummy, разрешения и маршруты не
# трогаются. Нет юнита /etc/systemd/system/awg-bot-routing.service (обвязку не
# разворачивали или откатили) — таблица не ставится, выход 0 со строкой об этом.
# --dns-table и --rollback идут под замком /run/awg-bot-routing.lock (ждут до
# 120 с, не дождались — код 1): откат снимает юнит и только потом таблицу, и
# core не вернёт её посреди отката. AWG_ROUTING_LOCK_WAIT (целое, секунды) —
# срок ожидания замка от вызывающего: core даёт генератору таблицы меньше
# своего срока снятия программы; не число или пусто — 120 с.
#
# ФОРМА ЗНАЧЕНИЙ. Подсеть пользователей, адреса перехвата и резолвера
# администратора, вышестоящие DNS, имена интерфейсов (DNS_IF, AWG_IF, LINK_IF,
# MIGRATION_IF) и службы резолвера (DNSMASQ_SERVICE) — из настроек бота и
# окружения — проверяются до любых действий; значение не по форме не
# исправляется: отказ, код 2, ничего не меняется. Неизвестный аргумент — тоже
# код 2.
#
# Идемпотентно: повторный --apply ничего не дублирует.
# ─────────────────────────────────────────────────────────────────────────────

set -e
# Справка — до проверок формы и чтения настроек: её читают и до установки, и на
# хосте с испорченными настройками (там она нужнее всего).
case "${1:-}" in -h|--help) awk 'NR>1 && !/^#/{exit} NR>1' "$0"; exit 0 ;; esac

# ── параметры ────────────────────────────────────────────────────────────────
# Подсеть пользователей и фасадный DNS-адрес читаются ИЗ КОНФИГА БОТА, а не из
# хардкода. Юнит автоприменения зовёт этот скрипт без переменных окружения, и
# после смены подсети пользователей (переезд профилей) реассерт по ребуту обязан
# ставить правила для новой: захардкоженный дефолт вернул бы старую, а новую
# оставил бы без DNS и NAT — молча, до первого ребута незаметно.
_APP_YAML="${_APP_YAML:-/etc/awg-bot/conf/app.yaml}"
_cfg_subnet="$(awk -F'"' '/^  subnet_cidr:/{print $2; exit}' "$_APP_YAML" 2>/dev/null || true)"
CLIENT_SUBNET="${CLIENT_SUBNET:-${_cfg_subnet:-10.8.1.0/24}}"
DNS_IF="${DNS_IF:-awgdns0}"          # dummy-интерфейс под dnsmasq
DNS_ADDR="${DNS_ADDR:-10.255.53.1}"  # адрес на нём; DNAT ведёт сюда
# Фасадный резолвер — адрес, который конфиги устройств называют в поле DNS
# НАПРЯМУЮ (client_config.dns1). Публичный (1.1.1.1) обслуживается перехватом
# DNAT и фасада не требует; приватный обязан существовать на этом хосте и
# слушаться dnsmasq — иначе конфиги указывают на адрес, где никто не отвечает.
_cfg_dns1="$(awk -F'"' '/^  dns1:/{print $2; exit}' "$_APP_YAML" 2>/dev/null || true)"
CLIENT_DNS_ADDR="${CLIENT_DNS_ADDR:-$_cfg_dns1}"
CLIENT_DNS_FACADE=""
case "${CLIENT_DNS_ADDR:-}" in
    10.*) [ "$CLIENT_DNS_ADDR" != "$DNS_ADDR" ] && CLIENT_DNS_FACADE=1 ;;
esac
DNSMASQ_CONF="/etc/dnsmasq.d/awgbot-base.conf"
# Резолвер бота (awg-resolver-setup.sh): dnsmasq уже слушает <подсеть>.1 и
# ведёт апстримы/защиты. Тогда перехват :53 ведём на его адрес, dummy не
# поднимаем, а свой конфиг пишем минимальным — один владелец у каждой строки.
RESOLVER_CONF="${RESOLVER_CONF:-/etc/dnsmasq.d/awgbot-resolver.conf}"
RESOLVER_ADDR=""
if [ -f "$RESOLVER_CONF" ]; then
    RESOLVER_ADDR="$(sed -nE 's/^listen-address=([0-9.]+)$/\1/p' "$RESOLVER_CONF" | head -n1)"
fi
# Адреса dnsmasq, вшитые в конфиги пользователей (dns1/dns2 в app.yaml). Пока хоть
# один из них — адрес dummy или фасад на нём, dummy обязан жить: снять его
# значит оставить людей с мёртвым DNS до перевыпуска конфигов. Их перепишет
# только переезд профилей — он же и уронит dummy.
_cfg_dns2="$(awk -F'"' '/^  dns2:/{print $2; exit}' "$_APP_YAML" 2>/dev/null || true)"
# Резолвер админа («SMB в туннеле», install/awg-admin-dns-setup.sh): его адрес
# выводится из-под перехвата :53 (шаг 3) — иначе запросы устройств админа к
# нему DNAT уводил бы на резолвер пользователей, где записей awg.internal нет.
ADMIN_DNS="${ADMIN_DNS:-$(awk -F'"' '/^  admin_dns:/{print $2; exit}' "$_APP_YAML" 2>/dev/null || true)}"
ADMIN_DNS="${ADMIN_DNS:-10.255.53.53}"
DUMMY_REFERENCED=""
for _d in "$_cfg_dns1" "$_cfg_dns2"; do
    [ -n "$_d" ] || continue
    if [ "$_d" = "$DNS_ADDR" ]; then
        DUMMY_REFERENCED=1
    elif [ -n "$CLIENT_DNS_FACADE" ] && [ "$_d" = "$CLIENT_DNS_ADDR" ] \
            && ! grep -qx "listen-address=$_d" "$RESOLVER_CONF" 2>/dev/null; then
        DUMMY_REFERENCED=1      # фасад живёт на dummy, резолвер бота его не слушает
    fi
done
USE_DUMMY=1
if [ -n "$RESOLVER_ADDR" ] && [ -z "$DUMMY_REFERENCED" ]; then
    USE_DUMMY=""; DNS_ADDR="$RESOLVER_ADDR"; CLIENT_DNS_FACADE=""
fi
DNSMASQ_SERVICE="${DNSMASQ_SERVICE:-dnsmasq}"
UPSTREAM1="${UPSTREAM1:-1.1.1.1}"
UPSTREAM2="${UPSTREAM2:-9.9.9.9}"

# Форма значений — до любых действий. Они читаются из настроек установки и из
# окружения, а идут в текст правил nftables, в аргументы iptables и ip, в
# конфиг dnsmasq и в шаблоны sed: строка с пробелом, «;», «}», «|» или кавычкой
# стала бы там командой, и исполнилась бы она с правами этого скрипта. Скрипт
# запускает привилегированная часть, а настройки пишет бот — значит, значение
# не по форме не исправляется и не экранируется, а отвергается.
# Значение — ровно одна строка: перевод строки внутри разбил бы его на записи, и
# каждая по отдельности могла бы пройти проверку.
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
is_ifname() {   # имя интерфейса: с буквы или цифры, до 15 знаков
    printf '%s\n' "$1" | awk 'NR > 1 || length($0) < 1 || length($0) > 15 || $0 !~ /^[A-Za-z0-9][A-Za-z0-9_.-]*$/ { bad = 1 } END { exit (bad || NR != 1) }'
}
is_unit() {     # имя службы systemd без суффикса
    printf '%s\n' "$1" | awk 'NR > 1 || length($0) < 1 || length($0) > 64 || $0 !~ /^[A-Za-z0-9][A-Za-z0-9_.@-]*$/ { bad = 1 } END { exit (bad || NR != 1) }'
}
bad_value() { echo "routing-host-setup.sh: $1 не по форме — ничего не меняю" >&2; exit 2; }
is_net4 "$CLIENT_SUBNET"      || bad_value "подсеть пользователей (network.subnet_cidr / CLIENT_SUBNET)"
is_ip4 "$DNS_ADDR"            || bad_value "адрес перехвата DNS (DNS_ADDR / адрес резолвера)"
is_ip4 "$ADMIN_DNS"           || bad_value "адрес резолвера администратора (client_config.admin_dns / ADMIN_DNS)"
is_ip4 "$UPSTREAM1"           || bad_value "вышестоящий DNS (UPSTREAM1)"
is_ip4 "$UPSTREAM2"           || bad_value "вышестоящий DNS (UPSTREAM2)"
is_ifname "$DNS_IF"           || bad_value "имя интерфейса перехвата (DNS_IF)"
is_unit "$DNSMASQ_SERVICE"    || bad_value "имя службы резолвера (DNSMASQ_SERVICE)"
# Адрес DNS из конфигов устройств идёт в команды, только когда он — фасад на
# этом хосте (10.*): тогда это обязан быть адрес IPv4. Прочие значения (публичный
# адрес, два адреса через запятую, IPv6) скрипт лишь сравнивает со своими — их
# форму он не судит, иначе обвязка отказывала бы на законных настройках.
[ -z "$CLIENT_DNS_FACADE" ] || is_ip4 "$CLIENT_DNS_ADDR" || bad_value "адрес DNS из конфигов устройств (client_config.dns1)"
MODE="plan"
case "${1:-}" in
    --apply)        MODE="apply" ;;
    --rollback)     MODE="rollback" ;;
    --install-unit) MODE="unit" ;;
    --dns-table)    MODE="dns" ;;
    ""|--plan)      MODE="plan" ;;
    -h|--help)      awk 'NR>1 && !/^#/{exit} NR>1' "$0"; exit 0 ;;
    *) echo "неизвестный аргумент: $1" >&2; exit 2 ;;
esac

[ "$(id -u)" = "0" ] || { echo "нужен root"; exit 1; }

say()  { printf '%s\n' "$*"; }
step() { printf '\n── %s\n' "$*"; }
# run ПРОГРАММА АРГУМЕНТ… — команда по аргументам, а не строкой: значение с
# пробелом, «;» или `$(…)` доходит до программы одним аргументом как есть, и
# оболочка его не разбирает (скрипт работает от root). Печать — та же строка
# `  $ …`, что видит человек.
run()  {
    if [ "$MODE" = "apply" ] || [ "$MODE" = "rollback" ]; then
        printf '  $ %s\n' "$*"
        "$@"
    else
        printf '  would: %s\n' "$*"
    fi
}
# run_quiet ПРОГРАММА АРГУМЕНТ… — то же для шагов, чей отказ не роняет скрипт:
# ошибки программы молчат, код проглатывается (снятие того, чего может не быть,
# рестарт службы, которой может не быть). Печать называет это хвостом
# `2>/dev/null || true` — так человек видит, что отказ здесь допустим.
run_quiet() {
    if [ "$MODE" = "apply" ] || [ "$MODE" = "rollback" ]; then
        printf '  $ %s 2>/dev/null || true\n' "$*"
        "$@" 2>/dev/null || true
    else
        printf '  would: %s 2>/dev/null || true\n' "$*"
    fi
}

# Юнит обязан ссылаться на ПОСТОЯННЫЙ путь, поэтому скрипт сначала ставит себя
# рядом с прочими локальными админскими командами и только потом пишет ExecStart.
#
# Прежде туда уходил `readlink -f "$0"` — каталог, ОТКУДА запустили. Поставка
# распаковывается во временный, а systemd-tmpfiles вычищает его через десять
# дней. Автозапуск умирал молча: интерфейс уже стоял, RemainAfterExit держал
# юнит «активным», и обнаруживалось это только при первой перезагрузке — уже в
# виде отказа без связи с каким-либо действием.
install_self() {
    _src="$(readlink -f "$0")"
    _dst="/usr/local/sbin/$(basename "$_src")"
    if [ "$_src" != "$_dst" ]; then
        mkdir -p /usr/local/sbin
        install -m 0755 "$_src" "$_dst" || return 1
        printf '  $ install -m 0755 %s %s\n' "$_src" "$_dst" >&2
    fi
    printf '%s' "$_dst"          # только путь в stdout — его подхватит SELF
}
# правило ставим, только если его ещё нет: иначе повторный запуск размножит их
ensure_rule() {   # $1 = таблица, $2... = спецификация правила
    _t="$1"; shift
    if iptables -t "$_t" -C "$@" 2>/dev/null; then
        say "  уже есть: iptables -t $_t $*"
    else
        run iptables -t "$_t" -I "$@"
    fi
}
drop_rule() {
    _t="$1"; shift
    while iptables -t "$_t" -C "$@" 2>/dev/null; do
        run iptables -t "$_t" -D "$@"
        # в плане run ничего не снимает — без выхода цикл крутился бы вечно
        if [ "$MODE" = "plan" ]; then break; fi
    done
}
# правило — строго первым в цепочке, на любом исходном состоянии: снять все
# копии и вставить заново на верх. ensure_rule тут мало — правило, которое уже
# есть, -C находит и не трогает, где бы оно ни стояло
top_rule() {      # $1 = таблица, $2... = спецификация правила
    _t="$1"; shift
    drop_rule "$_t" "$@"
    run iptables -t "$_t" -I "$@"
}

# Перехват DNS и отказ DoT — своя таблица nftables, целиком одной операцией ядра:
# либо новая, либо прежняя, без окна и без зависимости от порядка чужих правил.
#   dns_intercept — запросы :53 из подсети пользователей уходят на резолвер
#     (конфиги с публичным DNS работают без перевыпуска); адрес резолвера
#     админа — мимо: его записей у резолвера пользователей нет. Приоритет —
#     dstnat: адреса в туннеле локальных сетей (awg_lan_map, dstnat - 10)
#     подменяются раньше;
#   dot_reject — DoT (tcp/853): отказ сбросом, а не молчанием — клиент сразу
#     откатывается на :53, а не ждёт срока на каждом запросе. Отказ в своей
#     таблице окончателен, какие бы разрешения ни стояли в чужих.
# Прежде это были правила iptables (DNAT и RETURN в nat PREROUTING, REJECT в
# filter FORWARD) — они снимаются, как только таблица встала: после, не до.
DNS_TABLE="inet awg_bot_dns"
dns_table_text() {
    cat <<EOF
add table $DNS_TABLE
delete table $DNS_TABLE
table $DNS_TABLE {
    chain dns_intercept {
        type nat hook prerouting priority dstnat; policy accept;
        ip saddr $CLIENT_SUBNET ip daddr $ADMIN_DNS return
        ip saddr $CLIENT_SUBNET meta l4proto { tcp, udp } th dport 53 dnat ip to $DNS_ADDR:53
    }
    chain dot_reject {
        type filter hook forward priority filter - 5; policy accept;
        ip saddr $CLIENT_SUBNET tcp dport 853 reject with tcp reset
    }
}
EOF
}
# Прежний перехват :53 правилами iptables — прочь, на ЛЮБОЙ адрес: адрес резолвера
# с тех пор мог смениться (dummy → резолвер бота), и правило на прежний уводило бы
# запросы туда, где никто не слушает. Чужие правила (другая подсеть, другой порт)
# не трогаются.
drop_old_intercept() {
    for _p in udp tcp; do
        drop_rule nat PREROUTING -s "$CLIENT_SUBNET" -d "$ADMIN_DNS" -p "$_p" --dport 53 -j RETURN
        for _to in $(iptables -t nat -S PREROUTING 2>/dev/null \
                     | awk -v net="$CLIENT_SUBNET" -v proto="$_p" '
                           # подсеть сравнивается полем, а не подставляется в шаблон: значение — не программа
                           $1 == "-A" && $2 == "PREROUTING" && $3 == "-s" && $4 == net && $5 == "-p" && $6 == proto \
                               && / --dport 53 -j DNAT --to-destination [0-9.]+:53$/ { last = NF; print $last }' | sort -u); do
            drop_rule nat PREROUTING -s "$CLIENT_SUBNET" -p "$_p" --dport 53 -j DNAT --to-destination "$_to"
        done
    done
}
dns_table_apply() {
    if [ "$MODE" != "apply" ]; then
        say "  would: nft -f - (таблица $DNS_TABLE: перехват :53 на $DNS_ADDR, мимо $ADMIN_DNS; отказ DoT)"
        return 0
    fi
    printf '  $ nft -f - (таблица %s)\n' "$DNS_TABLE"
    dns_table_text | nft -f - || { echo "nft отверг таблицу $DNS_TABLE — перехват DNS не поставлен" >&2; return 1; }
    # прежние правила iptables — после таблицы. Перехват снимается на ЛЮБОЙ адрес:
    # адрес резолвера с тех пор мог смениться (dummy → резолвер бота), и правило
    # на прежний уводило бы запросы туда, где никто не слушает
    drop_old_intercept
    drop_rule filter FORWARD -s "$CLIENT_SUBNET" -p tcp --dport 853 -j REJECT --reject-with tcp-reset
}

# Имя awg-интерфейса нужно, чтобы отличить connected-маршрут от чужого.
# `|| true` у чтений app.yaml: без него set -e уносил весь скрипт, когда
# конфига бота на машине нет вовсе, — и первым это ловил `--help`, прочитанный
# ДО установки: справка молча не печаталась, код возврата 2.
AWG_IF="${AWG_IF:-$(awk -F'"' '/^  interface:/{print $2}' /etc/awg-bot/conf/app.yaml 2>/dev/null || true)}"
AWG_IF="${AWG_IF:-awg0}"
is_ifname "$AWG_IF" || bad_value "имя интерфейса AWG (awg.interface / AWG_IF)"
# Линк до шлюза и интерфейс переезда — чтобы НЕ маскарадить трафик в них (ниже).
LINK_IF="${LINK_IF:-$(awk -F'"' '/^  gw_interface:/{print $2}' /etc/awg-bot/conf/app.yaml 2>/dev/null || true)}"
MIGRATION_IF="${MIGRATION_IF:-$(awk -F'"' '/^  migration_interface:/{print $2}' /etc/awg-bot/conf/app.yaml 2>/dev/null || true)}"
[ -z "$LINK_IF" ] || is_ifname "$LINK_IF" || bad_value "имя линка шлюза (routing.gw_interface / LINK_IF)"
[ -z "$MIGRATION_IF" ] || is_ifname "$MIGRATION_IF" || bad_value "имя интерфейса переезда (awg.migration_interface / MIGRATION_IF)"
say "Параметры:"
say "  подсеть пользователей: $CLIENT_SUBNET"
say "  awg-интерфейс        : $AWG_IF"
say "  dnsmasq              : $DNS_ADDR на $DNS_IF"
say "  апстримы DNS         : $UPSTREAM1, $UPSTREAM2"
[ "$MODE" = "plan" ] && { say ""; say "(режим показа: ничего не меняется, добавь --apply)"; }

# ─────────────────────────────────────────────────────────────────────────────
if [ "$MODE" = "unit" ]; then
    SELF="$(install_self)"
    UNIT=/etc/systemd/system/awg-bot-routing.service
    UNIT_DEPS="After=network-online.target
Wants=network-online.target"
    step "Юнит автоприменения → $UNIT"
    say "  Правила iptables, адрес на dummy и sysctl эфемерны и ребут не переживают."
    say "  Вместо дублирования их в netfilter-persistent юнит просто зовёт ЭТОТ же"
    say "  скрипт: он идемпотентен, и источник истины остаётся один."
    cat > "$UNIT" <<UNITEOF
[Unit]
Description=awg-bot: обвяз условной маршрутизации (хост)
$UNIT_DEPS

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/bin/sh -c '$SELF --apply'
# при долгом старте хоста даём повторить
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
UNITEOF
    systemctl daemon-reload
    systemctl enable awg-bot-routing.service
    say ""
    say "Готово. Проверить: systemctl status awg-bot-routing"
    exit 0
fi

# Откат обвязки и постановка таблицы перехвата — под одним замком: без него core
# мог увидеть юнит обвязки за мгновение до его снятия и поставить таблицу уже
# после отката — на адрес, где резолвера больше нет.
ROUTING_LOCK="/run/awg-bot-routing.lock"
ROUTING_UNIT="/etc/systemd/system/awg-bot-routing.service"
if [ "$MODE" = "dns" ] || [ "$MODE" = "rollback" ]; then
    if command -v flock >/dev/null 2>&1; then
        exec 9>"$ROUTING_LOCK"
        # AWG_ROUTING_LOCK_WAIT — срок ожидания от вызывающего (core даёт генератору меньше двух минут)
        case "${AWG_ROUTING_LOCK_WAIT:-}" in ''|*[!0-9]*) _lock_wait=120 ;; *) _lock_wait="${AWG_ROUTING_LOCK_WAIT:-120}" ;; esac
        flock -w "$_lock_wait" 9 || { echo "routing-host-setup.sh: замок обвязки занят" >&2; exit 1; }
    fi
fi

if [ "$MODE" = "dns" ]; then
    # только таблица перехвата: зовёт core на живом хосте (после обновления или
    # если таблицу снесли) — dnsmasq и прочая обвязка не трогаются. Таблице
    # положено стоять только там, где обвязка закреплена своим юнитом: его
    # ставит развёртывание и снимает откат (проверка — уже под замком)
    if [ ! -f "$ROUTING_UNIT" ]; then
        say "обвязка маршрутизации не закреплена ($ROUTING_UNIT нет) — таблица перехвата не ставится"
        exit 0
    fi
    MODE="apply"
    step "Перехват DNS пользователей и отказ DoT (таблица nftables)"
    dns_table_apply || exit 1
    exit 0
fi

if [ "$MODE" = "rollback" ]; then
    step "Откат"
    drop_old_intercept
    drop_rule filter INPUT -s "$CLIENT_SUBNET" -d "$DNS_ADDR" -p udp --dport 53 -j ACCEPT
    drop_rule filter INPUT -s "$CLIENT_SUBNET" -d "$DNS_ADDR" -p tcp --dport 53 -j ACCEPT
    if [ -n "$CLIENT_DNS_FACADE" ]; then
        drop_rule filter INPUT -s "$CLIENT_SUBNET" -d "$CLIENT_DNS_ADDR" -p udp --dport 53 -j ACCEPT
        drop_rule filter INPUT -s "$CLIENT_SUBNET" -d "$CLIENT_DNS_ADDR" -p tcp --dport 53 -j ACCEPT
    fi
    drop_rule filter FORWARD -s "$CLIENT_SUBNET" -p tcp --dport 853 \
              -j REJECT --reject-with tcp-reset
    drop_rule nat POSTROUTING -s "$CLIENT_SUBNET" -j MASQUERADE
    # только свои, с меткой: те же разрешения без неё ставит и AmneziaWG
    drop_rule filter FORWARD -s "$CLIENT_SUBNET" -m comment --comment awg-bot -j ACCEPT
    drop_rule filter FORWARD -d "$CLIENT_SUBNET" -m comment --comment awg-bot -j ACCEPT
    run rm -rf "/etc/systemd/system/${DNSMASQ_SERVICE}.service.d/ipset.conf"
    if [ -n "$DUMMY_REFERENCED" ]; then
        # Адрес dummy вшит в конфиги пользователей: dnsmasq на нём и сам интерфейс
        # остаются — иначе у людей мёртвый DNS до перевыпуска. Уронит их
        # переезд профилей, когда перепишет dns1/dns2.
        say "  $DNS_ADDR указан в dns1/dns2 app.yaml — $DNS_IF и конфиг dnsmasq"
        say "  оставлены: снять их значит оставить пользователей без DNS. Снимет переезд."
    else
        run rm -f "$DNSMASQ_CONF"
    fi
    run systemctl daemon-reload
    run_quiet systemctl restart "$DNSMASQ_SERVICE"
    if [ -z "$DUMMY_REFERENCED" ]; then
        run_quiet ip link del "$DNS_IF"
    fi
    run_quiet systemctl disable --now awg-bot-routing.service
    run rm -f /etc/systemd/system/awg-bot-routing.service
    run systemctl daemon-reload
    # таблица перехвата — после юнита: пока юнит стоит, core считает, что таблице
    # положено быть, и вернул бы её посреди отката
    # $DNS_TABLE без кавычек намеренно: константа из двух слов — семейство и имя таблицы
    # shellcheck disable=SC2086
    run_quiet nft delete table $DNS_TABLE
    say ""
    say "Готово. Обвяз снят (линк-туннель не трогался)."
    exit 0
fi

# 1) адрес перехвата: резолвер бота или dummy-интерфейс прежней схемы
if [ -z "$USE_DUMMY" ]; then
    step "1. Перехват DNS ведёт на резолвер бота ($DNS_ADDR), dummy не нужен"
else
step "1. Интерфейс $DNS_IF ($DNS_ADDR)"
if ip link show "$DNS_IF" >/dev/null 2>&1; then
    say "  уже есть"
else
    run ip link add "$DNS_IF" type dummy
fi
if ip addr show "$DNS_IF" 2>/dev/null | grep -q "$DNS_ADDR"; then
    say "  адрес уже назначен"
else
    run ip addr add "$DNS_ADDR/32" dev "$DNS_IF"
fi
if [ -n "$CLIENT_DNS_FACADE" ]; then
    # Без этого адреса dnsmasq с bind-interfaces не забиндится и не стартует —
    # DNS умрёт у ВСЕХ пользователей, включая ходящих через DNAT.
    if ip addr show "$DNS_IF" 2>/dev/null | grep -q "$CLIENT_DNS_ADDR"; then
        say "  фасадный адрес уже назначен"
    else
        run ip addr add "$CLIENT_DNS_ADDR/32" dev "$DNS_IF"
    fi
fi
run ip link set "$DNS_IF" up
fi

# 2) конфиг dnsmasq
step "2. Конфиг dnsmasq → $DNSMASQ_CONF"
if [ -n "$RESOLVER_ADDR" ]; then
    # Апстримы, защиты и однократные ключи (bind-interfaces, cache-size) ведёт
    # резолвер бота. Наше — только адрес перехвата, и то лишь если он не
    # совпадает с адресом резолвера.
    say "  резолвер бота ведёт апстримы и защиты; здесь — только адрес перехвата"
    if [ "$MODE" = "apply" ]; then
        {
            echo "# Сгенерировано routing-host-setup.sh. Апстримы и защиты — в"
            echo "# awgbot-resolver.conf (резолвер бота); списки доменов бот пишет"
            echo "# отдельным файлом (conf/app.yaml → routing.dnsmasq_conf)."
            [ -n "$USE_DUMMY" ] && echo "listen-address=$DNS_ADDR"
            # фасад — только если его не слушает сам резолвер: один адрес в одном файле
            if [ -n "$CLIENT_DNS_FACADE" ] && ! grep -qx "listen-address=$CLIENT_DNS_ADDR" "$RESOLVER_CONF"; then
                echo "listen-address=$CLIENT_DNS_ADDR"
            fi
            true    # статус группы — не последнего теста (set -e)
        } > "$DNSMASQ_CONF"
        printf '  записан\n'
    else
        printf '  would: записать %s (только адрес перехвата)\n' "$DNSMASQ_CONF"
    fi
else
say "  listen-address только на $DNS_ADDR: 0.0.0.0 перекрыл бы 127.0.0.53"
say "  systemd-resolved и сломал бы резолвинг самого сервера"
say "  stop-dns-rebind ОБЯЗАТЕЛЕН: без него пользователь добавит домен,"
say "  указывающий на приватный адрес, и уедет в чужую сеть через туннель"
if [ "$MODE" = "apply" ]; then
    cat > "$DNSMASQ_CONF" <<CONF
# Сгенерировано routing-host-setup.sh. Базовая часть; списки доменов бот пишет
# отдельным файлом (см. conf/app.yaml → routing.dnsmasq_conf).
bind-interfaces
listen-address=$DNS_ADDR$( [ -n "$CLIENT_DNS_FACADE" ] && printf '\nlisten-address=%s' "$CLIENT_DNS_ADDR" )
no-resolv
server=$UPSTREAM1
server=$UPSTREAM2
# защита от DNS rebinding: ответ с приватным адресом отбрасывается. Личные
# списки позволяют пользователю добавить свой домен, поэтому это не паранойя.
stop-dns-rebind
# канареечный домен Firefox: NXDOMAIN отключает у него DoH, иначе он резолвит
# мимо нас и наборы не наполняются
address=/use-application-dns.net/
# То же для остальных. Chrome и Edge делают auto-upgrade: увидев в настройках
# известный публичный резолвер (а мы выдаём пользователям ровно такой, 1.1.1.1),
# молча уходят на его DoH-эндпоинт мимо перехвата :53. Ловить это по адресам
# бесполезно — эндпоинт живёт на CDN, а не на анкасте резолвера. Зато имя
# эндпоинта клиент обязан отрезолвить обычным DNS, то есть у нас: NXDOMAIN здесь
# и обрывает попытку в самом начале.
#
# Без этого перехвата фича просто не работает у ушедшего в DoH: набор наполняет
# ТОЛЬКО наш резолвер, и клиент, спрашивающий мимо нас, не добавит в него ничего.
# Отказ при этом заметен (российские сервисы ругаются на адрес), но объясним он
# лишь отсюда — со стороны это «у всех работает, а у меня нет».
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
cache-size=10000
CONF
    printf '  записан\n'
else
    printf '  would: записать %s\n' "$DNSMASQ_CONF"
fi
fi

# Пакет dnsmasq-base даёт только бинарь (его тянут libvirt/lxd/NetworkManager),
# systemd-юнита в нём нет. Проверяем ПОСЛЕ записи конфига намеренно: полный
# пакет при установке сразу стартует сервис, и если конфига ещё нет — займёт
# :53 на всех адресах и перебьёт systemd-resolved. С уже лежащим конфигом
# (bind-interfaces + listen-address) он поднимется только на нашем адресе.
if ! systemctl list-unit-files 2>/dev/null | grep -q "^${DNSMASQ_SERVICE}\.service"; then
    say ""
    say "СТОП: юнита ${DNSMASQ_SERVICE}.service нет — установлен только dnsmasq-base."
    say ""
    say "Конфиг и интерфейс уже на месте, поэтому ставить пакет теперь безопасно:"
    say "    apt install -y dnsmasq"
    say "и запустить этот скрипт ещё раз — он доделает шаги 3-6 (идемпотентен)."
    say ""
    # Код 1, а не 0: дальше идут DNAT, FORWARD, DoT и sysctl, без которых
    # обвязка нерабочая. Нулём вызывающий (бот, юнит) читал это как успех и
    # рапортовал «✅ обвязка развёрнута» при неразвёрнутой обвязке.
    say "Выхожу с ошибкой: без юнита dnsmasq обвязка неполная."
    exit 1
fi
# CAP_NET_ADMIN: без него директивы ipset= выполняются ВХОЛОСТУЮ. Демон
# стартует от root и сбрасывает привилегии до пользователя dnsmasq; capability
# для записи в наборы при этом теряется. Ошибки нет ни одной — dnsmasq исправно
# резолвит, наборы просто остаются пустыми, маркировать нечего, и трафик молча
# идёт мимо шлюза. Диагностируется только сравнением «резолв есть, набор пуст».
step "2a. CAP_NET_ADMIN для dnsmasq"
say "  Возвращаем ровно одну привилегию, а не запускаем демон от root."
if [ "$MODE" = "apply" ]; then
    mkdir -p /etc/systemd/system/${DNSMASQ_SERVICE}.service.d
    cat > /etc/systemd/system/${DNSMASQ_SERVICE}.service.d/ipset.conf <<'CAPEOF'
# Поставлено routing-host-setup.sh. Без CAP_NET_ADMIN dnsmasq не может писать в
# ipset, и условная маршрутизация не работает БЕЗ сообщений об ошибке.
[Service]
AmbientCapabilities=CAP_NET_ADMIN
CAPEOF
    printf '  записан override\n'
else
    printf '  would: записать override с AmbientCapabilities=CAP_NET_ADMIN\n'
fi
run systemctl daemon-reload
run systemctl enable --now "$DNSMASQ_SERVICE"
run systemctl restart "$DNSMASQ_SERVICE"

# 3) перехват :53 — чтобы выданные конфиги с DNS=1.1.1.1 работали без перевыпуска —
# и отказ DoT: таблица nftables (dns_table_apply выше)
step "3. Перехват DNS пользователей на dnsmasq и отказ DoT (tcp/853)"
say "  NXDOMAIN'ом DoT не закрыть: Android Private DNS ходит на явно заданный"
say "  адрес, имя резолвит заранее и нашего отказа не увидит."
dns_table_apply || exit 1

# 3a) Перехват ведёт на ЛОКАЛЬНЫЙ адрес — значит пакет попадает в INPUT
# Разрешение — правилом iptables: при чужой политике DROP отменить её можно
# только в её же цепочке, своя таблица тут бессильна.
# Это не тонкость, а отдельный отказ. После DNAT назначение становится нашим
# собственным адресом, и пакет идёт в INPUT, а не в FORWARD. При политике DROP
# (ufw и подобные) он там и умирает: пользователь подключается, ходит по голым
# адресам — телеграм работает, — а всё, что требует резолва, мертво.
step "3a. Пропустить DNS пользователей в INPUT"
ensure_rule filter INPUT -s "$CLIENT_SUBNET" -d "$DNS_ADDR" -p udp --dport 53 -j ACCEPT
ensure_rule filter INPUT -s "$CLIENT_SUBNET" -d "$DNS_ADDR" -p tcp --dport 53 -j ACCEPT
if [ -n "$CLIENT_DNS_FACADE" ]; then
    say "  фасад $CLIENT_DNS_ADDR: конфиги называют его напрямую, DNAT не участвует"
    ensure_rule filter INPUT -s "$CLIENT_SUBNET" -d "$CLIENT_DNS_ADDR" -p udp --dport 53 -j ACCEPT
    ensure_rule filter INPUT -s "$CLIENT_SUBNET" -d "$CLIENT_DNS_ADDR" -p tcp --dport 53 -j ACCEPT
fi

# 4) выход наружу для немаскараженного трафика включённых устройств
step "4. MASQUERADE и FORWARD для $CLIENT_SUBNET"
# NAT пользователей ведёт БОТ — одной nft-таблицей awg_bot_guard (ставит core),
# которая существует и при выключенном файерволе (форма NAT-only); исключения
# из маскарада для интерфейсов AWG и линков — в ней же. Своих правил скрипт не
# ставит: «единственная точка» обязана быть единственной. Таблицы ещё нет
# (служба не запускалась) — её поставит сверка бота при старте.
guard_masquerades() {
    nft -j list table inet awg_bot_guard 2>/dev/null | grep -q '"masquerade"'
}
if guard_masquerades; then
    say "  MASQUERADE ведёт бот (таблица awg_bot_guard)"
else
    say "  MASQUERADE поставит бот таблицей awg_bot_guard при запуске службы — свои правила не ставлю"
fi
# Правила прежней схемы (до таблицы бота): маскарад подсети и исключения из него.
# Маскарад стоял ВЫШЕ исключения для линка: пользователи уходили к шлюзу с адресом
# ВПС, и файервол шлюза не узнавал устройства администратора (на ВПС 30.09.2026:
# 139 226 пакетов на нём при нуле на исключении). Снимаем всё своё.
drop_rule nat POSTROUTING -s "$CLIENT_SUBNET" -j MASQUERADE
drop_rule nat POSTROUTING -s "$CLIENT_SUBNET" -o "$AWG_IF" -j ACCEPT
[ -n "$LINK_IF" ] && drop_rule nat POSTROUTING -s "$CLIENT_SUBNET" -o "$LINK_IF" -j ACCEPT
[ -n "$MIGRATION_IF" ] && drop_rule nat POSTROUTING -s "$CLIENT_SUBNET" -o "$MIGRATION_IF" -j ACCEPT
# Разрешения FORWARD — с меткой: такие же правила часто ставит сам AmneziaWG
# (PostUp конфига интерфейса), и откат снимает только свои. Правила прежних
# версий без метки остаются как есть — отличить их от чужих нечем
ensure_rule filter FORWARD -s "$CLIENT_SUBNET" -m comment --comment awg-bot -j ACCEPT
ensure_rule filter FORWARD -d "$CLIENT_SUBNET" -m comment --comment awg-bot -j ACCEPT

# 5) чужой маршрут до подсети пользователей — прочь
step "5. Маршрут $CLIENT_SUBNET — снимаем чужой"
say "  $AWG_IF поднят на этом же хосте: подсеть connected через интерфейс."
say "  Прописать сюда via-маршрут значило бы увести трафик в никуда."
# Мало НЕ ставить свой: чужой via-маршрут перекрывает connected. Наружу всё
# уходит, а ответы пользователям отправляются в мёртвую сеть — и это выглядит как
# «подключается, но интернета нет» при полностью зелёной диагностике.
_stale="$(ip route show "$CLIENT_SUBNET" 2>/dev/null | grep -v " dev $AWG_IF" || true)"
if [ -n "$_stale" ]; then
    say "  НАЙДЕН лишний маршрут мимо $AWG_IF:"
    say "    $_stale"
    run_quiet ip route del "$CLIENT_SUBNET"
else
    say "  лишних маршрутов нет"
fi

# 6) параметры ядра
step "6. sysctl"
say "  ip_forward — иначе хост не пропустит трафик пользователей вовсе"
say "  rp_filter=strict отбросил бы пакеты с 10.8.1.x, пришедшие с awg-интерфейса,"
say "  если обратный маршрут покажется ядру несимметричным"
if [ "$(cat /proc/sys/net/ipv4/ip_forward 2>/dev/null)" != "1" ]; then
    run sysctl -w net.ipv4.ip_forward=1
else
    say "  ip_forward: уже 1"
fi
for _p in all default; do
    _cur="$(cat "/proc/sys/net/ipv4/conf/$_p/rp_filter" 2>/dev/null || echo 0)"
    if [ "$_cur" = "1" ]; then
        run sysctl -w "net.ipv4.conf.$_p.rp_filter=2"
    else
        say "  rp_filter.$_p: $_cur (strict не включён)"
    fi
done

step "Проверка"
say "  ip route get 10.8.1.1"
say "  nft list table inet awg_bot_guard | grep masquerade   # NAT пользователей — таблица бота"
say "  dig +short @$DNS_ADDR example.com"
say ""
say "  ГЛАВНАЯ проверка — наполняется ли набор назначений (иначе маркировать нечего):"
say "    nft list table inet awg_bot_route | grep -c 'set vpn_'   # наборы транзита"
say "    dig +short @$DNS_ADDR gosuslugi.ru >/dev/null"
say "    nft list set inet awg_bot_route vpn_base | grep -c '[0-9]\\.'"
say "  Домен обязан быть ИЗ РОССИЙСКОГО списка: набор перечисляет то, чему нужен"
say "  российский адрес, и gosuslugi.ru после резолва там БУДЕТ. Проверять по"
say "  заграничному домену бессмысленно — его в наборе нет и быть не должно."
say "  Ноль при живом резолве = dnsmasq не пишет в набор (см. шаг 2a)."
say ""
say "Разрешения iptables и адрес на $DNS_IF эфемерны — их возвращает после"
say "перезагрузки юнит awg-bot-routing.service (--install-unit). NAT пользователей"
say "грузится с таблицей awg_bot_guard из /etc/nftables.d, таблицы транзита и"
say "перехвата DNS возвращает core при старте и тактом."
say ""
say "Дальше: линк-туннель до шлюза + routing.gw_interface в conf/app.yaml."
say "Пока ключ пуст, бот фичу не поднимает."
