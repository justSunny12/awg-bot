# upgrade42-old.sh — часть переноса с 4.2.0 (читается шагом переключения, сама не запускается): что 4.2.0 оставила в ядре
# и на диске сверх своих файлов. Снимается со следующим минором, как и вся программа переноса.
#
# Своим считается только правило ровно той формы, какой его ставит 4.2.0, и только с её подсетью, линком или адресом
# устройства — их называет сборка (stage/host, `awgbot/upgrade42/rules/host.py`). Прочее — чужое и остаётся.

U42_SHUT_S=60                           # с — сколько ждать блокировок 5.0.0, прежде чем снимать прежние
U42_PROBES="169.254.88."                # /24 зондов кворума

u42_host() {  # u42_host ИМЯ — значения из stage/host, по строке
    sed -n "s/^$1=//p" "$U42_DIR/stage/host"
}

_u42_ipt() { iptables -w 5 "$@"; }

# ── правила iptables ──────────────────────────────────────────────────────────

_u42_own_rule() {  # _u42_own_rule ТАБЛИЦА ПРАВИЛО — 0: правило (строка `iptables -S`) ставила 4.2.0
    local rule="$2" one p ip='([0-9]{1,3}\.){3}[0-9]{1,3}'
    while IFS= read -r one; do
        case "$1:$rule" in
            "mangle:-A PREROUTING -s $one -j AWGBOT_RT") return 0 ;;
            "filter:-A FORWARD -s $one -p tcp -m tcp --dport 853 -j REJECT --reject-with tcp-reset") return 0 ;;
            "nat:-A POSTROUTING -s $one -j MASQUERADE") return 0 ;;
        esac
        for p in udp tcp; do
            [[ "$1:$rule" =~ ^"nat:-A PREROUTING -s $one -d "$ip"/32 -p $p -m $p --dport 53 -j RETURN"$ ]] && return 0
            [[ "$1:$rule" =~ ^"nat:-A PREROUTING -s $one -p $p -m $p --dport 53 -j DNAT --to-destination "$ip":53"$ ]] && return 0
        done
    done < <(u42_host SUBNET)
    while IFS= read -r one; do
        [[ "$1:$rule" != "mangle:-A FORWARD -o $one -p tcp -m tcp --tcp-flags SYN,RST SYN -j TCPMSS --clamp-mss-to-pmtu" ]] || return 0
    done < <(u42_host LINK)
    if [[ "$1:$rule" =~ ^"filter:-A FORWARD -s "($ip)"/32 -j DROP"$ ]]; then
        grep -qxF "ADDR=${BASH_REMATCH[1]}" "$U42_DIR/stage/host" && return 0
    fi
    return 1
}

_u42_own_rules() {  # → «таблица правило» по строке: всё своё, что стоит сейчас; 1 — iptables не ответил
    local at t said rule
    for at in "mangle PREROUTING" "mangle FORWARD" "nat PREROUTING" "nat POSTROUTING" "filter FORWARD"; do
        t="${at% *}"
        said="$(_u42_ipt -t "$t" -S "${at#* }")" || return 1
        while IFS= read -r rule; do
            if _u42_own_rule "$t" "$rule"; then printf '%s %s\n' "$t" "$rule"; fi
        done <<< "$said"
    done
}

_u42_shut_wait() {  # закрытые 4.2.0 адреса закрыты и в 5.0.0: сними прежнее правило раньше — заблокированный вышел бы в сеть
    local rules="$1" ip n=0
    while IFS= read -r ip; do
        grep -qxF "filter -A FORWARD -s $ip/32 -j DROP" <<< "$rules" || continue
        while ! nft get element inet awg_bot_drop blocked4 "{ $ip }" >/dev/null 2>&1; do
            if (( n >= U42_SHUT_S )); then U42_WHY="новая версия не закрыла заблокированный адрес $ip"; return 1; fi
            sleep 1; n=$((n + 1))
        done
    done < <(u42_host BLOCKED)
}

u42_rules_drop() {  # старые правила сервера — когда новые уже стоят; 1 — причина в U42_WHY
    local rules line t set
    local -a words
    U42_WHY="правила iptables не читаются"
    rules="$(_u42_own_rules)" || return 1
    _u42_shut_wait "$rules" || return 1
    while IFS= read -r line; do
        [[ -n "$line" ]] || continue
        t="${line%% *}"
        read -ra words <<< "${line#* -A }"              # кавычек и пробелов внутри слов у своих правил нет
        U42_WHY="прежнее правило не снято: $line"
        _u42_ipt -t "$t" -D "${words[@]}" || return 1
    done <<< "$rules"
    if _u42_ipt -t mangle -S AWGBOT_RT >/dev/null 2>&1; then
        U42_WHY="прежняя цепочка AWGBOT_RT не снята"
        _u42_ipt -t mangle -F AWGBOT_RT && _u42_ipt -t mangle -X AWGBOT_RT || return 1
    fi
    if command -v ipset >/dev/null 2>&1; then
        while IFS= read -r set; do
            [[ "$set" =~ ^(vpn_u|rt_src_u)[0-9]+(_tmp)?$|^awgbot_rt_probe$ ]] || continue
            U42_WHY="прежний набор $set не снят"
            ipset destroy "$set" || return 1
        done < <(ipset list -n 2>/dev/null)
    fi
    U42_WHY="прежние правила вернулись после снятия"
    rules="$(_u42_own_rules)" && [[ -z "$rules" ]] || return 1
    U42_WHY=""
}

u42_rfp_drop() {  # счётчики пары из учёта: правила обычно уже сняла 5.0.0, переписав цепочку; 1 — остались
    local text try
    for try in 1 2 3; do
        text="$(nft -a list table inet awg_bot_acct 2>/dev/null)" || return 0         # таблицы нет — нет и счётчиков
        text="$(awk '
            $1 == "chain" { chain = $2 }
            / counter name "?rfp_/ { for (i = 1; i < NF; i++) if ($i == "handle") print "delete rule inet awg_bot_acct", chain, "handle", $(i + 1) }
            $1 == "counter" && $2 ~ /^rfp_/ { own[++n] = $2 }
            END { for (i = 1; i <= n; i++) print "delete counter inet awg_bot_acct", own[i] }' <<< "$text")"
        [[ -n "$text" ]] || return 0
        # одной операцией; служба хоста могла переписать цепочку между чтением и этим — тогда прочитать заново
        if nft -f - <<< "$text" 2>/dev/null; then return 0; fi
        [[ "$try" -eq 3 ]] || sleep 1
    done
    return 1
}

# ── остатки резерва ───────────────────────────────────────────────────────────

_u42_probes_out() {  # _u42_probes_out ФАЙЛ — конфиг awg-quick без зондов: их адресов и пиров, у которых все AllowedIPs — зонды
    awk -v net="$U42_PROBES" '
        function flush(   i) {
            if (!(peer && seen && !other)) for (i = 1; i <= n; i++) print held[i]
            n = 0; peer = seen = other = 0
        }
        function trim(s) { gsub(/^[ \t]+|[ \t]+$/, "", s); return s }
        /^[ \t]*\[/ { flush(); peer = (tolower($0) ~ /^[ \t]*\[peer\]/) }
        {
            line = $0; eq = index(line, "="); name = eq ? tolower(trim(substr(line, 1, eq - 1))) : ""
            if (name == "allowedips" || name == "address") {
                k = split(substr(line, eq + 1), part, ","); keep = ""; cut = 0
                for (i = 1; i <= k; i++) {
                    one = trim(part[i])
                    if (index(one, net) == 1) { seen = 1; cut = 1 }
                    else if (one != "") { other = 1; keep = keep (keep == "" ? "" : ", ") one }
                }
                if (name == "address" && cut) { if (keep == "") next; line = substr(line, 1, eq) " " keep }
            }
            held[++n] = line
        }
        END { flush() }' "$1"
}

u42_probes_drop() {  # u42_probes_drop КАТАЛОГ_AWG ИНТЕРФЕЙС… — зонды из файла и живьём, без перезапуска; 1 — причина в U42_WHY
    local dir="$1" name conf new addr
    shift
    if [[ "$(u42_host SUBNET)" == *"$U42_PROBES"* ]]; then return 0; fi         # своя подсеть там же: не различить
    U42_WHY="адрес зонда стоит у устройства"
    [[ $'\n'"$(u42_host ADDR)" != *$'\n'"$U42_PROBES"* ]] || return 1
    for name in "$@"; do
        conf="$dir/$name.conf"; new="$dir/.$name.conf.u42"
        grep -qF "$U42_PROBES" "$conf" || continue
        U42_WHY="зонды не убраны из $conf"
        # копия несёт владельца и режим: в файле ключ
        cp -p "$conf" "$new" && _u42_probes_out "$conf" > "$new" && mv -f "$new" "$conf" || { rm -f "$new"; return 1; }
        U42_WHY="зонды не сняты с $name"
        awg syncconf "$name" <(awg-quick strip "$conf") || return 1
        while IFS= read -r addr; do
            ip addr del "$addr" dev "$name" || return 1
        done < <(ip -4 -o addr show dev "$name" | awk -v net="$U42_PROBES" 'index($4, net) == 1 { print $4 }')
    done
    U42_WHY=""
}

_u42_was() {  # _u42_was СКРИПТ СЛОВО — скрипт установленной 4.2.0; судить не по коду выхода: о неполном сносе он не говорит
    bash "$INSTALL_DIR/install/$1" "$2" >&2 || true
}

u42_reserve_drop() {  # u42_reserve_drop РОЛЬ КАТАЛОГ_AWG — остатки резерва 4.2.0 её же скриптами; 1 — причина в U42_WHY
    local dir="$2" t line table src left="" one
    _u42_was quorum-probe-setup.sh --wipe
    if [[ "$1" == "gateway" ]]; then
        QUO_CONF_DIR=/var/lib/awg-gw/quorum _u42_was quorum-probe-setup.sh --wipe
        _u42_was reserve-gw-setup.sh --remove
        rm -f /etc/systemd/system/awg-rsv-gw.service /etc/awg-gw/awgrsv.conf
    else
        _u42_was reserve-zone-setup.sh --teardown
        _u42_was reserve-zone-setup.sh --wipe
        _u42_was reserve-pair-setup.sh --rollback
        rm -f "$dir"/awgpair.conf "$dir"/awgpair.conf.next "$dir"/awgpair.conf.prev /etc/systemd/system/awg-pair.service
        # правило 151 ставила пара: адрес источника один, таблица — в самом правиле; иной вид — чужое
        while IFS= read -r line; do
            [[ "$line" =~ ^151:[[:space:]]+from\ (([0-9]{1,3}\.){3}[0-9]{1,3})\ iif\ awgpair(\ \[detached\])?\ lookup\ ([A-Za-z0-9_]+)$ ]] \
                || continue
            src="${BASH_REMATCH[1]}"; table="${BASH_REMATCH[4]}"
            U42_WHY="правило маршрутизации пары не снято"
            ip -4 rule del pref 151 from "$src" iif awgpair lookup "$table" || return 1
        done < <(ip -4 rule show pref 151 2>/dev/null | sed 's/[[:space:]]*$//')
    fi
    for one in /etc/systemd/system/awg-bot-guest*.service; do
        if [[ -e "$one" ]]; then systemctl disable --now "${one##*/}" >&2 || true; rm -f "$one"; fi
    done
    rm -f /etc/systemd/journald@awg-guest.conf
    rm -rf /var/lib/awg-bot-guest /run/awg-bot-guest /run/awg-bot/rsv
    for t in awg_guest awg_quo awg_rsv_guard; do nft delete table inet "$t" 2>/dev/null || true; done
    systemctl daemon-reload || true
    # пространства имён скрипты 4.2.0 не снимают: их убирал только uninstall
    for one in awg-guest awg-quo; do if [[ -e "/run/netns/$one" ]]; then ip netns del "$one" 2>/dev/null || true; fi; done
    for one in awgpair awgrsv; do if ip link show "$one" >/dev/null 2>&1; then left="$left $one"; fi; done
    for one in awg-guest awg-quo; do if [[ -e "/run/netns/$one" ]]; then left="$left $one"; fi; done
    for t in awg_guest awg_quo awg_rsv_guard; do if nft list table inet "$t" >/dev/null 2>&1; then left="$left $t"; fi; done
    U42_WHY="остатки резерва не убраны:$left"
    [[ -z "$left" ]] || return 1
    U42_WHY=""
}
