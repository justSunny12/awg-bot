#!/usr/bin/env bash
#
# awg-resolver-setup.sh — резолвер пользователей на самом сервере: dnsmasq слушает
# собственный адрес интерфейса в туннеле (<подсеть>.1), пользователи получают его в
# поле DNS обоими номерами.
#
# ЗАЧЕМ. Публичный адрес в поле DNS (1.1.1.1) — это Chrome/Edge, которые молча
# уходят на DoH мимо любого перехвата :53, и условная маршрутизация у такого
# человека работает «через раз»: набор адресов наполняет только наш резолвер.
# Приватному адресу браузеру не за что подхватить DoH. Заодно запросы пользователей
# не уходят третьей стороне открытым текстом, есть кэш и защита от DNS
# rebinding и DoH-эндпоинтов — с первого дня, а не только со шлюзом.
#
# ОДИН ВЛАДЕЛЕЦ. Файл /etc/dnsmasq.d/awgbot-resolver.conf ведёт этот скрипт:
# адреса, апстримы, защиты. Обвязка условной маршрутизации (routing-host-setup)
# при наличии этого файла пишет в свой awgbot-base.conf только собственный
# адрес перехвата; списки доменов бот пишет отдельным файлом.
#
# ОДНОКРАТНЫЕ КЛЮЧИ. dnsmasq принимает bind-interfaces и cache-size один раз
# на ВСЕ файлы конфигурации (/etc/dnsmasq.conf + conf-dir), иначе «illegal
# repeated keyword» и демон не стартует. Ubuntu кладёт bind-interfaces в
# /etc/dnsmasq.d/ubuntu-fan (файл дистрибутива, без .conf — но он читается),
# а bind-dynamic с ним несовместим вовсе. Поэтому: bind-interfaces и cache-size
# пишем только если их нет в других файлах. Конфиг обвязки (awgbot-base.conf)
# при этой сверке не в счёт: однократные ключи и наши адреса из него уходят при
# усыновлении (adopt_routing_conf) — маршрутизация могла быть включена при
# публичном DNS, и routing-host-setup писал их туда; после переезда на свой
# резолвер два владельца одного ключа роняли бы dnsmasq у всех пользователей.
# Отказ проверки или рестарта возвращает и наш файл, и конфиг обвязки (копия
# до первой правки усыновления).
# Адрес интерфейса awg появляется позже старта dnsmasq — юнит перезапускается
# сам без лимита попыток, пока не поднимется. Проверка перед рестартом —
# dnsmasq --test с тем же --conf-dir, что даёт демону юнит Debian: голый --test
# /etc/dnsmasq.d не читает и повтора однократного ключа между файлами не видит.
# Список DoH-эндпоинтов (NXDOMAIN) — один у этого скрипта, у
# routing-host-setup.sh и у обвязки шлюза: правится во всех трёх разом.
#
# СОСЕД. Резолвер админа (awg-admin-dns-setup.sh) — отдельный экземпляр dnsmasq
# со своим юнитом и конфигом на 10.255.53.53: имена SMB локальных сетей шлюзов
# для устройств админа, остальное он отдаёт сюда (server=<адрес этого
# резолвера>). Этот скрипт его не трогает: server= к новому адресу подтягивает
# бот — в финале переезда (сразу после remove старого адреса) и на старте.
#
# РЕЖИМЫ:
#   install ADDR   поставить dnsmasq (если нет юнита), добавить ADDR, включить
#   add ADDR       добавить адрес к слушаемым (второй интерфейс переезда)
#   remove ADDR    снять адрес (старый интерфейс после финала переезда)
#   status         ADDRS=… ACTIVE=0|1 в stdout; код 0 — конфиг есть и демон жив
#   plan ADDR      что сделал бы install, ничего не меняя (без root)
#   dropin         только override юнита (Restart=on-failure): на старте бота
#                  его запускает core, чтобы правка доехала до хостов прежних версий.
#                  Демон НЕ трогается — override действует со следующего его
#                  запуска, а рестарт ради этого обрывает DNS у всех
#
# ОКРУЖЕНИЕ: RESOLVER_CONF, DNSMASQ_SERVICE, UPSTREAMS ("1.1.1.1 1.0.0.1"),
# DROPIN_DIR (каталог override юнита), ROUTING_BASE_CONF, DNSMASQ_MARK (отметка
# «пакет поставил awg-bot», /etc/awg-bot/dnsmasq.installed: install кладёт её,
# когда ставит пакет сам).
# Идемпотентно. Коды: 0 — сделано, 1 — ошибка, 2 — неверный вызов.

set -euo pipefail

RESOLVER_CONF="${RESOLVER_CONF:-/etc/dnsmasq.d/awgbot-resolver.conf}"
DNSMASQ_SERVICE="${DNSMASQ_SERVICE:-dnsmasq}"
UPSTREAMS="${UPSTREAMS:-1.1.1.1 1.0.0.1}"
DROPIN_DIR="${DROPIN_DIR:-/etc/systemd/system/${DNSMASQ_SERVICE}.service.d}"
DROPIN="$DROPIN_DIR/awgbot-resolver.conf"
# Прежний конфиг обвязки: однократные ключи и наши адреса из него уходят при
# усыновлении, остальное (адрес перехвата) не трогаем.
ROUTING_BASE_CONF="${ROUTING_BASE_CONF:-/etc/dnsmasq.d/awgbot-base.conf}"
DNSMASQ_MAIN_CONF="${DNSMASQ_MAIN_CONF:-/etc/dnsmasq.conf}"
DNSMASQ_CONF_DIR="${DNSMASQ_CONF_DIR:-/etc/dnsmasq.d}"
# Отметка «пакет dnsmasq поставил awg-bot»: по ней `awg-bot uninstall` выключает
# службу, у которой без наших настроек остаются умолчания (порт 53 на всех
# адресах или падение на каждой загрузке). Чужой dnsmasq отметки не получает.
DNSMASQ_MARK="${DNSMASQ_MARK:-/etc/awg-bot/dnsmasq.installed}"

MODE="${1:-}"; ADDR="${2:-}"
log()  { printf '[resolver] %s\n' "$*"; }
die()  { local code="$1"; shift; printf '[resolver:ОШИБКА[%s]] %s\n' "$code" "$*" >&2; exit 1; }
PLAN=0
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

set_elsewhere() {  # set_elsewhere REGEX — ключ уже задан в ДРУГОМ файле dnsmasq?
    # Наш файл и конфиг обвязки не в счёт: их мы переписываем сами.
    local f
    for f in "$DNSMASQ_MAIN_CONF" "$DNSMASQ_CONF_DIR"/*; do
        [[ -f "$f" ]] || continue
        [[ "$f" == "$RESOLVER_CONF" || "$f" == "$ROUTING_BASE_CONF" ]] && continue
        grep -qE "$1" "$f" && return 0
    done
    return 1
}

has_addr() {  # has_addr ADDR LIST…
    local want="$1"; shift
    local a; for a in "$@"; do [[ "$a" == "$want" ]] && return 0; done
    return 1
}

write_conf() {  # write_conf ADDR… — переписать конфиг с этим списком адресов
    local a tmp
    [[ $# -gt 0 ]] || die no_addrs "нечего слушать: список адресов пуст"
    tmp="$(mktemp)"
    {
        echo "# Сгенерировано awg-resolver-setup.sh — резолвер пользователей awg-bot."
        echo "# Руками не править: файл переписывается при переезде профилей."
        # без bind-interfaces dnsmasq сел бы на 0.0.0.0 и перекрыл 127.0.0.53
        # systemd-resolved; ключ однократный — пишем, только если его нет в
        # других файлах (Ubuntu: /etc/dnsmasq.d/ubuntu-fan)
        set_elsewhere '^bind-interfaces$' || echo "bind-interfaces"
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
        set_elsewhere '^cache-size=' || echo "cache-size=10000"
    } > "$tmp"
    if [[ "$PLAN" -eq 1 ]]; then
        printf '  would: записать %s (listen: %s)\n' "$RESOLVER_CONF" "$*"; rm -f "$tmp"
    else
        mkdir -p "$(dirname "$RESOLVER_CONF")"
        # прежний файл — в сторону: не поднялся демон — вернём его, а не оставим
        # пользователей без DNS с нашим же битым конфигом
        PREV_CONF=""
        if [[ -f "$RESOLVER_CONF" ]]; then
            PREV_CONF="$(mktemp)"; cp "$RESOLVER_CONF" "$PREV_CONF"
        fi
        install -m 0644 "$tmp" "$RESOLVER_CONF"; rm -f "$tmp"
    fi
}

rollback_conf() {  # вернуть прежний конфиг (или снять новый) и поднять демон
    if [[ -n "${PREV_CONF:-}" && -f "$PREV_CONF" ]]; then
        cp "$PREV_CONF" "$RESOLVER_CONF"; rm -f "$PREV_CONF"
        log "конфиг резолвера возвращён к прежнему"
    else
        rm -f "$RESOLVER_CONF"
        log "новый конфиг резолвера снят"
    fi
    # конфиг обвязки — тоже: усыновление сняло из него bind-interfaces и наши
    # адреса, и прежняя схема без них поднимала dnsmasq на 0.0.0.0
    if [[ -n "${PREV_BASE:-}" && -f "$PREV_BASE" ]]; then
        cp "$PREV_BASE" "$ROUTING_BASE_CONF"; rm -f "$PREV_BASE"
        log "конфиг обвязки $ROUTING_BASE_CONF возвращён к прежнему"
    fi
    systemctl restart "$DNSMASQ_SERVICE" 2>/dev/null || true
}

base_backup() {   # копия конфига обвязки до первой правки усыновления (для отката)
    [[ "$PLAN" -eq 0 && -z "${PREV_BASE:-}" ]] || return 0
    PREV_BASE="$(mktemp)"; cp "$ROUTING_BASE_CONF" "$PREV_BASE"
}

base_drop() {  # base_drop ВЫРАЖЕНИЕ — строки конфига обвязки прочь (sed -i ВЫРАЖЕНИЕ)
    if [[ "$PLAN" -eq 1 ]]; then would "sed -i '$1' '$ROUTING_BASE_CONF'"; else sed -i "$1" "$ROUTING_BASE_CONF"; fi
}

adopt_routing_conf() {  # adopt_routing_conf ADDR… — конфиг обвязки под наш режим
    # Однократные ключи (bind-interfaces, cache-size) из файла обвязки уходят:
    # их место решает set_elsewhere при записи нашего; адреса, которые слушаем
    # мы, из её файла тоже уходят — один адрес в одном файле. Путь живой и
    # сейчас: маршрутизация, включённая при публичном DNS, кладёт эти ключи в
    # awgbot-base.conf, а переезд на свой резолвер зовёт install/add.
    [[ -f "$ROUTING_BASE_CONF" ]] || return 0
    local a changed=""
    if grep -q '^bind-interfaces$' "$ROUTING_BASE_CONF"; then
        base_backup; base_drop '/^bind-interfaces$/d'; changed=1
    fi
    if grep -q '^cache-size=' "$ROUTING_BASE_CONF"; then
        base_backup; base_drop '/^cache-size=/d'; changed=1
    fi
    for a in "$@"; do
        if grep -qx "listen-address=$a" "$ROUTING_BASE_CONF"; then
            base_backup; base_drop "/^listen-address=${a//./\\.}$/d"; changed=1
        fi
    done
    [[ -n "$changed" ]] && log "конфиг обвязки $ROUTING_BASE_CONF приведён под резолвер бота"
    return 0
}

ensure_package() {
    # без конвейера в grep -q: под pipefail grep, вышедший на первом совпадении, роняет systemctl
    # SIGPIPE (список юнитов длинный) — и «пакет стоит» читалось бы как «нет»
    if grep -q "^${DNSMASQ_SERVICE}\.service" <<<"$(systemctl list-unit-files 2>/dev/null || true)"; then
        return 0
    fi
    # Конфиг уже лежит — полный пакет при установке стартует сервис, и с нашим
    # listen-address он поднимется только на наших адресах, не перебив
    # systemd-resolved на 127.0.0.53. Замок dpkg ждём: на свежем хосте его первые
    # минуты держат плановые обновления системы, и без ожидания установка падала сразу.
    log "ставлю пакет dnsmasq…"
    if [[ "$PLAN" -eq 1 ]]; then
        would "DEBIAN_FRONTEND=noninteractive apt-get install -y -q -o DPkg::Lock::Timeout=120 dnsmasq >/dev/null"
    else
        DEBIAN_FRONTEND=noninteractive apt-get install -y -q -o DPkg::Lock::Timeout=120 dnsmasq >/dev/null \
            || die pkg_install "пакет dnsmasq не установился — apt-get install -y dnsmasq и повтори"
    fi
    # отметка не легла — не повод ронять резолвер: снятие тогда спросит человека
    if [[ "$PLAN" -eq 1 ]]; then
        would "mkdir -p '$(dirname "$DNSMASQ_MARK")' && touch '$DNSMASQ_MARK'"
    else
        { mkdir -p "$(dirname "$DNSMASQ_MARK")" && touch "$DNSMASQ_MARK"; } || true
    fi
}

# Drop-in пишется при КАЖДОМ запуске с правами root, а не только при install:
# правка самого drop-in'а (например, снятие лимита попыток) иначе не доезжает
# до хостов, поставленных раньше, — обновление бота его не трогает.
# Переписываем только при расхождении: лишняя запись на флеш ни к чему.
write_dropin() {
    if [[ "$PLAN" -eq 1 ]]; then printf '  would: записать %s\n' "$DROPIN"; return 0; fi
    mkdir -p "$DROPIN_DIR"
    local tmp; tmp="$(mktemp)"
    cat > "$tmp" <<'EOF'
# Поставлено awg-resolver-setup.sh. Резолвер пользователей — единственный DNS у
# всех, кто получил конфиг с приватным адресом: упал — люди без DNS. Поэтому
# поднимаем сам и не ждём ручного вмешательства. Без лимита попыток: адрес
# интерфейса awg появляется позже старта dnsmasq, и с bind-interfaces первые
# запуски после ребута честно падают, пока awg-quick не поднял интерфейс.
[Unit]
StartLimitIntervalSec=0
[Service]
Restart=on-failure
RestartSec=5
EOF
    if cmp -s "$tmp" "$DROPIN"; then rm -f "$tmp"; return 0; fi
    mv "$tmp" "$DROPIN"; chmod 0644 "$DROPIN"
    log "обновлён $DROPIN"
    return 10                     # «изменился» — вызывающий решает, нужен ли daemon-reload
}

restart_service() {
    # Синтаксис — ДО рестарта: dnsmasq падает на любом повторе однократного
    # ключа между файлами, а упавший демон = все пользователи без DNS.
    # с conf-dir, как запускает юнит Debian: голый --test не читает
    # /etc/dnsmasq.d, и повтор однократного ключа между файлами проходил
    # проверку, а рестарт падал — DNS у пользователей лежал до отката
    if [[ "$PLAN" -eq 0 ]] && command -v dnsmasq >/dev/null 2>&1 \
            && ! out="$(dnsmasq --test --conf-dir="$DNSMASQ_CONF_DIR",.dpkg-dist,.dpkg-old,.dpkg-new 2>&1)"; then
        log "конфиг dnsmasq не прошёл проверку: $out"
        rollback_conf
        die dnsmasq_test "конфиг резолвера отклонён dnsmasq — см. выше; прежний возвращён"
    fi
    run systemctl daemon-reload
    if [[ "$PLAN" -eq 1 ]]; then
        would "systemctl enable --now ${DNSMASQ_SERVICE} >/dev/null 2>&1 || true"
    else
        systemctl enable --now "$DNSMASQ_SERVICE" >/dev/null 2>&1 || true
    fi
    if ! run systemctl restart "$DNSMASQ_SERVICE"; then
        rollback_conf
        die dnsmasq_down "dnsmasq не перезапустился — journalctl -u ${DNSMASQ_SERVICE} -o short-iso -e; прежний конфиг возвращён"
    fi
    if [[ "$PLAN" -eq 0 ]] && ! systemctl is-active --quiet "$DNSMASQ_SERVICE"; then
        rollback_conf
        die dnsmasq_down "dnsmasq не активен после запуска — journalctl -u ${DNSMASQ_SERVICE} -o short-iso -e; прежний конфиг возвращён"
    fi
    [[ -n "${PREV_CONF:-}" ]] && rm -f "$PREV_CONF"
    [[ -n "${PREV_BASE:-}" ]] && rm -f "$PREV_BASE"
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
        write_conf $have
        adopt_routing_conf $have
        ensure_package
        write_dropin || true          # daemon-reload сделает restart_service
        restart_service
        verify "$ADDR"
        log "резолвер слушает: ${have# }"
        ;;
    add)
        valid_addr "$ADDR" || { echo "[resolver:ОШИБКА[arg_shape]] нужен адрес: $0 add 10.9.1.1" >&2; exit 2; }
        [[ "${EUID:-$(id -u)}" -eq 0 ]] || die not_root "нужен root"
        [[ -f "$RESOLVER_CONF" ]] || exec "$0" install "$ADDR"
        have="$(listen_addrs)"
        has_addr "$ADDR" $have && { log "уже слушаем $ADDR"; exit 0; }
        write_conf $have "$ADDR"
        adopt_routing_conf "$ADDR"
        write_dropin || true          # daemon-reload сделает restart_service
        restart_service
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
        write_conf $keep
        restart_service
        log "снят $ADDR; слушаем:$keep"
        ;;
    dropin)
        # Только drop-in: зовёт бот на старте, чтобы правка доехала до хостов,
        # поставленных прежними версиями (install их не переустанавливает).
        # Демон не трогаем: override действует со следующего его запуска, а
        # рестарт резолвера ради этого — обрыв DNS у всех на ровном месте.
        [[ "${EUID:-$(id -u)}" -eq 0 ]] || die not_root "нужен root"
        [[ -f "$RESOLVER_CONF" ]] || { log "резолвера нет — drop-in не нужен"; exit 0; }
        write_dropin || { run systemctl daemon-reload; }
        ;;
    status)
        have="$(listen_addrs)"
        active=0; systemctl is-active --quiet "$DNSMASQ_SERVICE" 2>/dev/null && active=1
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
