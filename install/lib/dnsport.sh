# dnsport.sh — часть install/awg-resolver-setup.sh: порт 53 адресов своего экземпляра (кто его держит, снос
# системной службы dnsmasq и её возврат, перезапуск своего юнита и ожидание факта привязки). Читается скриптом
# резолвера при разборе (`. <каталог скрипта>/lib/dnsport.sh`); переменные и помощники (PLAN, TAKEOVER, SYS_*,
# RESOLVER_UNIT, MAIN_CONF, SYS_UNIT, log, die, warn, would, run, undo, drop_backups) — его.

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
# Единственный снос — системная служба dnsmasq, когда держит порт только она, она не DNS самого
# хоста и прогону снос разрешён (TAKEOVER=1): выключается и убирается из автозагрузки, строка ВНИМАНИЕ
# говорит об этом администратору.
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
    # снос разрешён только прогону по действию администратора, чей исход доходит до него строкой: загрузка, откат и
    # обновление службу не выключают — о лежащем адресе скажет монитор
    if [[ "$TAKEOVER" -eq 0 ]]; then
        [[ "$PLAN" -eq 1 ]] && return 0
        undo 0
        die dnsmasq_system "порт 53 на $addr держит системная служба dnsmasq — этот прогон её не выключает (выключит развёртывание обвязки или установка резолвера из бота); прежний конфиг возвращён"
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

# bound РАЗ ADDR… — 0: каждый адрес слушает главный процесс своего юнита. Юнит Type=simple «активен» сразу
# после запуска, а отказ привязки адреса приходит позже: судим по факту, опросом до РАЗ взглядов через 0,2 с
# (15 — ~3 с после рестарта; 1 — взгляд, держит ли уже работающий экземпляр свои адреса).
bound() {
    local i a mine listing miss n="$1"
    shift
    for ((i = 0; i < n; i++)); do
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
    if [[ "$PLAN" -eq 0 ]] && ! bound 15 "$@"; then
        undo 1
        die dnsmasq_down "резолвер не занял адреса $* — journalctl -u ${RESOLVER_UNIT} -o short-iso -e; прежний конфиг возвращён$SYS_BACK"
    fi
    # о сносе — только при удаче своего: при отказе служба уже возвращена
    if [[ "$SYS_OFF" -eq 1 ]]; then
        warn dnsmasq_disabled "системная служба dnsmasq держала порт 53 на $SYS_ADDR — выключена и убрана из автозагрузки (systemctl disable --now $SYS_UNIT); DNS пользователям отвечает свой экземпляр $RESOLVER_UNIT"
        SYS_OFF=0                 # снос состоялся: выходу больше нечего возвращать
    fi
    drop_backups
    return 0
}
