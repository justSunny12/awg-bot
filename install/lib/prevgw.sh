# install/lib/prevgw.sh — часть awg-bot.sh: шлюз при возврате на прежнюю версию —
# порт SSH и список SSH-доступа в вернувшемся каталоге обвязки, перевыставление
# обвязки, порт 53 и факт привязки своего резолвера VPN-транзита.
#
# Не запускается сам: awg-bot.sh читает его при разборе вслед за prevetc.sh; зовут
# его возврат файлов настроек хоста (prev_host_put, prev_host_apply, ph_dns_back в
# prevetc.sh) и возврат базы (ph_gw_fw_note в rollback.sh).

ph_gw_ssh_port() {  # после замены файлов: порт SSH в вернувшемся firewall.env шлюза — по факту; не узнан — предупреждение
    # Порт сменили после обновления: в файле на момент снимка он прежний, и обвязка встала бы
    # по нему — вход с сервера по линку закрыт, а при фильтре снаружи настоящий порт открыт
    # всем — до первой сверки прежней версии. Свой файл правится, sshd_config — нет: порт его.
    # Только вернувшийся из снимка каталог: нетронутый — нынешний, его ведёт нынешняя версия
    is_gateway_role || return 0
    ph_changed awg-gw || return 0
    local f="$GW_ETC_DIR/firewall.env" want ports fact all="" p tmp
    # нет файла или строки порта — нечего сверять: файл не заводится
    [[ -f "$f" && ! -L "$f" ]] || return 0
    grep -q '^SSH_PORT=' "$f" || return 0
    # порт — так, как его возьмёт скрипт обвязки (routing-gw-setup.sh, fw_env): последняя
    # строка ключа без обрамляющих кавычек; не число до 5 цифр — 22
    want="$(sed -n 's/^SSH_PORT=//p' "$f" | tail -n 1 | sed -e 's/^"\(.*\)"$/\1/' -e "s/^'\\(.*\\)'\$/\\1/")" || want=""
    [[ "$want" =~ ^[0-9]{1,5}$ ]] || want=22
    if ! ports="$(sshd_ports_fact)"; then
        # sshd не запущен вовсе (под OMV выключенная служба SSH — штатный вид): сверять не с чем,
        # и входа, который закрыл бы прежний порт, нет — строка журнала, не предупреждение
        if ! systemctl is-active --quiet ssh.service 2>/dev/null && ! systemctl is-active --quiet ssh.socket 2>/dev/null; then
            log "sshd не запущен — порт SSH в настройках шлюза не сверялся"
            return 0
        fi
        warn "порт sshd по факту не узнан — в возвращённых настройках файервола шлюза остался порт $want: если sshd слушает другой, до первой сверки прежней версией вход по линку закрыт, а фильтр SSH снаружи, если включён, стоит не на том порту ($f)"
        return 0
    fi
    # без конвейеров в grep -q: под pipefail ранний выход роняет писателя
    if grep -qx "$want" <<< "$ports"; then return 0; fi
    # Портов несколько — пишется наименьший, а строка называет все, как на сервере (prev_data_sshd_port)
    fact="${ports%%$'\n'*}"
    while IFS= read -r p; do
        if [[ -n "$p" ]]; then all="${all:+$all, }$p"; fi
    done <<< "$ports"
    # Меняются только строки ключа (у повторов скрипт берёт последнюю — переписаны все), прочие
    # байт в байт; копия рядом заводится cp -p — режим и владелец файла остаются, замена — одним mv
    tmp="$(dirname "$f")/.firewall.env.port-fact"
    if cp -p "$f" "$tmp" 2>/dev/null && sed "s/^SSH_PORT=.*/SSH_PORT=\"$fact\"/" "$f" > "$tmp" && mv -f "$tmp" "$f"; then
        # не «сменили после обновления»: файл мог разойтись с sshd и до снимка
        if [[ "$all" == "$fact" ]]; then
            warn "sshd слушает порт $fact, в снимке был $want — в возвращённые настройки файервола шлюза записан $fact"
        else
            warn "sshd слушает порты $all, в снимке был $want — в возвращённые настройки файервола шлюза записан наименьший, $fact"
        fi
    else
        rm -f "$tmp"
        if [[ "$all" == "$fact" ]]; then
            warn "sshd слушает порт $fact, а в возвращённых настройках файервола шлюза — $want, и записать новый не удалось: исправь SSH_PORT в $f, иначе до первой сверки прежней версией вход по линку закрыт, а фильтр SSH снаружи, если включён, стоит не на том порту"
        else
            warn "sshd слушает порты $all, а в возвращённых настройках файервола шлюза — $want, и записать порт $fact не удалось: исправь SSH_PORT в $f, иначе до первой сверки прежней версией вход по линку закрыт, а фильтр SSH снаружи, если включён, стоит не на том порту"
        fi
    fi
    return 0
}

ph_gw_fw_note() {  # до снятия обвязки и замены файлов: список SSH-доступа шлюза (firewall.env) вернётся другим → PH_GW_FW=1
    # Скрипт обвязки, снимая обвязку шлюза, подключённого после снимка, уносит файл в .bak: сравнение после
    # этого сказало бы о потере там, где её нет, и промолчало бы там, где она есть
    local entry key dir rest
    PH_GW_FW=0
    entry="$(ph_entry awg-gw)" || return 0
    grep -q '^HOST=awg-gw ' "$PREV_DATA/meta" 2>/dev/null || return 0
    read -r key dir rest <<< "$entry"
    if ! ph_gw_fw_same "$dir/firewall.env" "$PREV_DATA/host/awg-gw/firewall.env"; then PH_GW_FW=1; fi
    return 0
}

ph_gw_fw_same() {  # ph_gw_fw_same A B — 0: обоих нет или оба есть и равны побайтно без строк порта SSH и резолва имён
    # Ни порт, ни резолв имён — не список адресов: порт за sshd ведёт агент (при возврате его пишет
    # ph_gw_ssh_port), резолв агент переписывает сам. Их смена иначе сказала бы «адреса потеряны»
    # там, где ни один не ушёл
    local drop='^(SSH_PORT|SSH_ALLOW_RESOLVED)='
    if [[ ! -e "$1" && ! -e "$2" ]]; then return 0; fi
    [[ -f "$1" && -f "$2" ]] || return 1
    cmp -s <(grep -Ev "$drop" "$1" || true) <(grep -Ev "$drop" "$2" || true)
}

ph_gw_reapply() {  # обвязка шлюза, чьи каталог или юнит вернулись другими, — перезапуск, если по снимку она работала
    local u="$PH_GW_UNIT" r=0
    grep -qxF -e "UNIT=$u 0 1" -e "UNIT=$u 1 1" "$PREV_DATA/meta" 2>/dev/null || return 0
    # её уже запустил возврат конфига линка (iface_units_settle) — второй прогон ничего не добавит
    case "${IFACE_STARTED:- }" in *" $u "*) return 0 ;; esac
    # перезапуск поднятый линк не снимает: конфиг линка ведёт iface_fixed_halt; из запуска службы хоста — в очередь
    iface_unit_run restart "$u" || r=$?
    if [[ "$r" -eq 0 ]]; then
        log "обвязка шлюза перевыставлена: её настройки вернулись из снимка"
    elif [[ "$r" -eq 1 ]]; then
        warn "обвязка шлюза не перевыставлена после возврата её настроек — systemctl restart $u, причина — journalctl -u ${u%.service} -e -o short-iso"
    fi
    return 0
}

# Порт 53 своего резолвера VPN-транзита — по правилу скрипта обвязки (routing-gw-setup.sh, port53_busy и
# dns_bound): свой экземпляр (MainPID его юнита) не в счёт, все pid строки ss — в счёт (дети dnsmasq
# наследуют сокеты), %интерфейс снимается, [::] без IPv4 и системный резолвер на 127.0.0.53/54 не мешают.
# Вывод ss — в переменную, не конвейером: awk, вышедший раньше, ронял бы ss по SIGPIPE.
ph_gw_dns_addrs() {  # адреса из listen-address= вернувшегося conf.d резолвера шлюза, по строке
    { sed -n 's/^listen-address=//p' "$GW_ETC_DIR"/dns/conf.d/*.conf 2>/dev/null || true; } | tr ',' '\n' | sed '/^$/d' | LC_ALL=C sort -u
}

ph_gw_dns_pid() {  # MainPID своего резолвера шлюза или пусто (не запущен, не узнать)
    local p
    p="$(systemctl show -p MainPID --value "$PH_GW_DNS_UNIT" 2>/dev/null || true)"
    if [[ "$p" =~ ^[1-9][0-9]*$ ]]; then printf '%s' "$p"; fi
    return 0
}

ph_gw_dns_foreign() {  # ph_gw_dns_foreign АДРЕСА — «адрес имя» чужого слушателя :53; пусто — свободно
    # из нескольких называется ближний к локальной сети: адрес экземпляра, все адреса, затем 127.0.0.1
    local mine listing
    mine="$(ph_gw_dns_pid)"
    listing="$(ss -Hlnup 'sport = :53' 2>/dev/null || true)"
    [[ -n "$listing" ]] || return 0
    # адреса — через пробел: перевод строки в -v иные awk не принимают
    awk -v addrs="${1//$'\n'/ }" -v mine="$mine" '
        BEGIN { n = split(addrs, a, " "); for (i = 1; i <= n; i++) rank[a[i]] = (a[i] == "127.0.0.1") ? 3 : 1
                rank["0.0.0.0"] = 2; rank["*"] = 2 }
        { loc = $4; sub(/:53$/, "", loc); sub(/%.*/, "", loc)
          if (!(loc in rank)) next
          if (mine != "" && index($0, "pid=" mine ",")) next
          name = "?"; if (match($0, /\(\("[^"]*"/)) name = substr($0, RSTART + 3, RLENGTH - 4)
          r = rank[loc]; if (loc == "*") loc = "0.0.0.0"
          if (best == "" || r < best) { best = r; hit = loc " " name } }
        END { if (hit != "") print hit }' <<<"$listing"
}

ph_gw_dns_bound() {  # ph_gw_dns_bound АДРЕСА — 0: каждый адрес держит MainPID своего юнита (ждёт до ~3 с, как скрипт обвязки)
    local i a mine listing miss
    for ((i = 0; i < 15; i++)); do
        mine="$(ph_gw_dns_pid)"
        if [[ -n "$mine" ]]; then
            listing="$(ss -Hlnup 'sport = :53' 2>/dev/null || true)"
            miss=0
            while IFS= read -r a; do
                [[ -n "$a" ]] || continue
                awk -v a="$a" -v pid="pid=$mine," '{ loc = $4; sub(/:53$/, "", loc); sub(/%.*/, "", loc) }
                    loc == a && index($0, pid) { found = 1 } END { exit !found }' <<<"$listing" || { miss=1; break; }
            done <<<"$1"
            if [[ "$miss" -eq 0 ]]; then return 0; fi
        fi
        sleep 0.2
    done
    return 1
}
