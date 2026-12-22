# upgrade42-net.sh — часть переноса с 4.2.0 (читается шагом переключения, сама не запускается): обвязка и DNS 5.0.0 на
# место обвязки 4.2.0. Снимается со следующим минором, как и вся программа переноса.
#
# Ставят всё скрипты самой 5.0.0 — те же, что при установке; здесь — какие значения им дать и что убрать до них. Служба
# хоста и агент уже работают. Любой отказ — причина в U42_WHY и код 1: дальше возврат.

U42_DNS_D="/etc/dnsmasq.d"
U42_SOCKET_DROP="/etc/systemd/system/ssh.socket.d/awg-bot.conf"
U42_GW_UNIT="/etc/systemd/system/awg-link-gw.service"

# ── сервер ────────────────────────────────────────────────────────────────────

u42_dns_addrs() {  # адреса резолвера пользователей 4.2.0, по строке; резолвера нет — пусто
    sed -nE 's/^listen-address=(([0-9]{1,3}\.){3}[0-9]{1,3})$/\1/p' "$U42_DNS_D/awgbot-resolver.conf" 2>/dev/null || true
}

u42_resolver() {  # файлы общего dnsmasq — прочь, адреса резолвера — своему экземпляру
    local lists one first=1
    local -a addrs=()
    mapfile -t addrs < <(u42_dns_addrs)
    lists="$(u42_host LISTS)"
    U42_WHY="файлы прежнего резолвера не убраны"
    rm -f "$U42_DNS_D/awgbot-base.conf" "$U42_DNS_D/awgbot-resolver.conf" ${lists:+"$lists"} \
        /etc/systemd/system/dnsmasq.service.d/ipset.conf /etc/systemd/system/dnsmasq.service.d/awgbot-resolver.conf || return 1
    rmdir /etc/systemd/system/dnsmasq.service.d 2>/dev/null || true
    systemctl daemon-reload || return 1
    # саму службу не перезапускать: до замены отвечает она; с адреса её снимет скрипт резолвера
    for one in ${addrs[@]+"${addrs[@]}"}; do
        U42_WHY="резолвер пользователей не встал на $one"
        if [[ "$first" -eq 1 ]]; then bash "$INSTALL_DIR/install/awg-resolver-setup.sh" install "$one" || return 1
        else bash "$INSTALL_DIR/install/awg-resolver-setup.sh" add "$one" || return 1; fi
        first=0
    done
    U42_WHY=""
}

u42_route() {  # обвязка РФ-доступа: была — поставить свою и закрепить; не было — ничего
    local file="$CORE_CONF/routing.env" name value script="$INSTALL_DIR/install/routing-host-setup.sh"
    local -a say=()
    [[ -f /etc/systemd/system/awg-bot-routing.service ]] || return 0
    # файл — данные, а не код: только свои имена и только слова по форме
    for name in CLIENT_SUBNET CLIENT_DNS_ADDR CLIENT_DNS2_ADDR ADMIN_DNS AWG_IF; do
        value="$(sed -n "s/^$name=//p" "$file")" || value=""
        # второй адрес DNS служба хоста называет, только когда он задан
        if [[ "$name" == "CLIENT_DNS2_ADDR" && -z "$value" ]]; then continue; fi
        U42_WHY="служба хоста не назвала $name для обвязки"
        [[ "$value" =~ ^[A-Za-z0-9][A-Za-z0-9_./-]*$ ]] || return 1
        say+=("$name=$value")
    done
    U42_WHY="обвязка РФ-доступа не встала"
    env "${say[@]}" DNS_TAKEOVER=1 sh "$script" --apply || return 1
    # без второго шага прежний юнит после перезагрузки отказал бы: своих значений у скрипта больше нет
    U42_WHY="юнит обвязки РФ-доступа не записан"
    env "${say[@]}" sh "$script" --install-unit || return 1
    U42_WHY=""
}

u42_socket_port() {  # порт из файла сокета входа, каким его пишет 4.2.0; файла нет или текст иной — пусто
    local text
    text="$(cat "$U42_SOCKET_DROP" 2>/dev/null)" || return 0
    if [[ "$text" =~ ^\[Socket\]$'\n'ListenStream=$'\n'(BindIPv6Only=[a-z0-9-]+$'\n')?ListenStream=([0-9]{1,5})$ ]]; then
        printf '%s\n' "${BASH_REMATCH[2]}"
    fi
}

u42_socket() {  # сокет входа: порт тот же, но оба семейства явно; открытые сессии не рвутся
    local port
    port="$(u42_socket_port)"
    [[ -n "$port" ]] || return 0
    U42_WHY="сокет входа по SSH не переписан"
    printf '[Socket]\nListenStream=\nBindIPv6Only=ipv6-only\nListenStream=0.0.0.0:%s\nListenStream=[::]:%s\n' "$port" "$port" \
        > "$U42_SOCKET_DROP" || return 1
    systemctl daemon-reload || return 1
    if systemctl is-active --quiet ssh.socket; then systemctl restart ssh.socket || return 1; fi
    U42_WHY="порт $port для входа по SSH не слушается"
    ss -H -ltn "sport = :$port" | awk '$4 ~ /^(0\.0\.0\.0|\*):/ { ok = 1 } END { exit !ok }' || return 1
    U42_WHY=""
}

u42_asks() {  # u42_asks АДРЕС [ИМЯ] — 0: резолвер ответил (awgbot/upgrade42/ask.py)
    ( cd "$INSTALL_DIR" && ./venv/bin/python -B -m awgbot.upgrade42.ask "$@" )
}

u42_dns_check() {  # резолвер пользователей отвечает — условие удачи; внешнее имя и резолвер администратора — строкой отчёта
    local one last="" admin
    while IFS= read -r one; do
        U42_WHY="резолвер пользователей не отвечает на $one"
        u42_asks "$one" || return 1
        last="$one"
    done < "$U42_DIR/dns"
    U42_WHY=""
    if [[ -n "$last" ]] && ! u42_asks "$last" example.com; then
        u42_note "резолвер пользователей отвечает, но внешних имён не находит — проверьте доступ сервера к 1.1.1.1 и 1.0.0.1"
    fi
    [[ -f /etc/awgbot-admin-dns/dnsmasq.conf ]] || return 0
    admin="$(sed -nE 's/^listen-address=(([0-9]{1,3}\.){3}[0-9]{1,3})$/\1/p' /etc/awgbot-admin-dns/dnsmasq.conf)"
    if [[ -z "$admin" ]] || ! u42_asks "$admin"; then
        u42_note "резолвер администратора не отвечает — имена SMB не откроются: journalctl -u awgbot-admin-dns -e"
    fi
}

# ── шлюз ──────────────────────────────────────────────────────────────────────

_u42_gw_env() {  # _u42_gw_env ИМЯ — значение строки Environment= юнита обвязки 4.2.0
    sed -nE "s/^Environment=\"?$1=([^\"]*)\"?\$/\1/p" "$U42_GW_UNIT" | awk 'NR == 1'
}

u42_gw_dns_off() {  # файлы шлюза в общем dnsmasq — прочь; службу выключить, если так решила сборка
    U42_WHY="файлы прежнего DNS шлюза не убраны"
    rm -f "$U42_DNS_D"/awg-gw*.conf /etc/systemd/system/dnsmasq.service.d/awg-gw.conf || return 1
    rmdir /etc/systemd/system/dnsmasq.service.d 2>/dev/null || true
    systemctl daemon-reload || return 1
    if [[ "$(u42_host DNS_OFF)" == "1" ]] && systemctl cat dnsmasq.service >/dev/null 2>&1; then
        U42_WHY="служба dnsmasq не выключена"
        systemctl disable --now dnsmasq.service || return 1
    fi
    U42_WHY="метка прежнего DNS шлюза не убрана"
    rm -f /etc/awg-gw/dnsmasq.installed || return 1
    U42_WHY=""
}

u42_gateway() {  # u42_gateway КАТАЛОГ_AWG — обвязка 5.0.0 со значениями юнита 4.2.0: ключи, линк и аплинк те же
    local name link
    local -a say=()
    link="$(u42_host LINK)"
    U42_WHY="юнит обвязки 4.2.0 не прочитан"
    [[ -n "$link" && -f "$U42_GW_UNIT" ]] || return 1
    for name in CLIENT_SUBNET LINK_IF ADMIN_IPS GATEWAY_PUBKEY GATEWAY_PREV_PUBKEY LAN_MODE LAN_SUBNETS RESOLVER \
                PEER_LAN_NETS LINK_CHANNEL_PORT; do
        say+=("$name=$(_u42_gw_env "$name")")
    done
    # firewall.env скрипт читает сам: он там же, где был
    U42_WHY="обвязка шлюза не встала"
    env "${say[@]}" HOST_CONF_DIR="$1" sh "$INSTALL_DIR/install/routing-gw-setup.sh" --apply "$1/$link.conf" || return 1
    U42_WHY="обвязка шлюза встала не целиком"
    systemctl is-enabled --quiet awg-link-gw.service && systemctl is-enabled --quiet awg-gw-guard.service || return 1
    if [[ "$(_u42_gw_env LAN_MODE)" == "1" ]]; then systemctl is-active --quiet awg-gw-dns.service || return 1; fi
    U42_WHY=""
}
