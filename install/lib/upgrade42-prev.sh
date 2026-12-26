# upgrade42-prev.sh — часть переноса с 4.2.0 (читается шагом переключения, сама не запускается): полный дубль 4.2.0 и
# взвод её возврата. Снимается со следующим минором, как и вся программа переноса.
#
# До отметки удачи на диске лежит всё, что перенос может сменить. Возвращает это одна служба, awg-u42-back (текст —
# upgrade42-back.sh): по отказу переключения и при загрузке системы. Ей не нужно ничего, кроме каталога дубля:
#
#   prev/files.tar   всё, что было, одним архивом: владельцы, режимы, расширенные права, время
#   prev/drop        пути и образцы, по строке: что ни легло туда за время попытки — убрать до распаковки
#   prev/stay        чего дубль не хранит и возврат не трогает (копии базы, кэш сборки ядра: кэш новая версия убирает
#                    ещё до удачи, прежняя докачает его; старшие копии может вытеснить копия, снятая до удачи)
#   prev/units       «юнит включён работает» — как было
#   prev/sums        sha256 всего перечисленного: испорченный дубль поверх живого не ложится
#   back.sh          сам возврат; armed — «дубль полон, переключение началось»; COMMIT — «удача»

U42_DIR="/var/lib/awg-u42"
U42_PREV="$U42_DIR/prev"
U42_BACK_UNIT="/etc/systemd/system/awg-u42-back.service"
U42_CODE="/opt/awg-bot/.u42-code"       # поставка 5.0.0 рядом с работающей 4.2.0
U42_STAY=(/var/lib/awg-bot/backups /var/lib/awg-bot/awg-src)
U42_WHY=""                              # почему не вышло — строкой для человека

u42_prev_paths() {  # u42_prev_paths РОЛЬ КАТАЛОГ_AWG ФАЙЛ_СПИСКОВ_DNSMASQ — что входит в дубль, по строке; образцы — как есть
    local u
    printf '%s\n' /opt/awg-bot /usr/local/bin/awg-bot /etc/awg-bot /var/lib/awg-bot "$2"
    if [[ "$1" == "gateway" ]]; then
        for u in routing-gw-setup awg-lan-lists awg-lan-domain awg-lan-services reserve-gw-setup; do
            printf '%s\n' "/usr/local/sbin/$u.sh"
        done
        printf '%s\n' /etc/awg-gw /var/lib/awg-gw /opt/awg-gw \
            "/etc/dnsmasq.d/awg-gw*.conf" "/etc/systemd/system/*.service.d/awg-gw.conf" \
            /etc/sysctl.d/98-awg-gw-lan.conf /etc/sysctl.d/99-awgbot-gw.conf \
            /etc/systemd/networkd.conf.d/awg-gw.conf /etc/systemd/network/99-awg-gw-unmanaged.network
    else
        for u in routing-host-setup routing-link-setup reserve-pair-setup; do
            printf '%s\n' "/usr/local/sbin/$u.sh"
        done
        printf '%s\n' "/root/gw-*.conf*" "/root/awg-gw-bundle*.sh" \
            /etc/dnsmasq.d/awgbot-base.conf /etc/dnsmasq.d/awgbot-resolver.conf /etc/dnsmasq.d/awgbot-routing.conf "$3" \
            /etc/systemd/system/dnsmasq.service.d /etc/awgbot-dns /etc/awgbot-admin-dns \
            /etc/nftables.conf /etc/nftables.d/awg-bot-guard.nft /etc/systemd/system/ssh.socket.d/awg-bot.conf \
            /etc/sysctl.d/99-awg-bot.conf
    fi
    printf '%s\n' /etc/systemd/journald@awg-guest.conf "/etc/systemd/system/awg-bot-guest*.service"
    # прежние юниты и имена юнитов 5.0.0: что из них было, вернётся, прочее — уйдёт
    for u in awg-bot awg-bot-routing awg-link awg-link@ awg-link-gw awgbot-admin-dns awg-pair awg-rsv-gw \
             awg-core awg-agent awg-bot-guard awg-gw-guard awgbot-dns awg-gw-dns; do
        printf '%s\n' "/etc/systemd/system/$u.service"
    done
    printf '%s\n' /etc/systemd/system/awg-bot.target
}

_u42_units() {  # _u42_units РОЛЬ — юниты, чьё состояние запоминается: у шаблонов — стоящие экземпляры
    local f
    printf '%s\n' awg-bot.service awg-bot-routing.service awg-link.service awg-link-gw.service awgbot-admin-dns.service \
        awg-pair.service awg-rsv-gw.service dnsmasq.service
    # на шлюзе общей службой nftables и входом по SSH владеет хозяин устройства: их состояния перенос не меняет
    [[ "$1" == "gateway" ]] || printf '%s\n' nftables.service ssh.socket
    { systemctl list-units --all --plain --no-legend --no-pager 'awg-link@*' 'awg-quick@*' 'awg-bot-guest*' 2>/dev/null \
          | awk '{ print $1 }' || true
      for f in /etc/systemd/system/*.wants/awg-link@*.service /etc/systemd/system/*.wants/awg-quick@*.service; do
          if [[ -L "$f" ]]; then printf '%s\n' "${f##*/}"; fi
      done; } | sort -u
}

_u42_state() {  # _u42_state ЮНИТ… → «юнит включён работает»; чего systemd не знает — пропуск
    local u on act
    for u in "$@"; do
        on="$(systemctl is-enabled "$u" 2>/dev/null)" || true
        act="$(systemctl is-active "$u" 2>/dev/null)" || true
        [[ -n "$on" && "$on" != "not-found" ]] || [[ "$act" == "active" ]] || continue
        printf '%s %s %s\n' "$u" "${on:--}" "${act:--}"
    done
}

_u42_back_unit() {  # _u42_back_unit РОЛЬ — текст юнита возврата: по отказу переключения и при загрузке — раньше сети и всего, чьи файлы он меняет
    cat <<UNIT
[Unit]
Description=AmneziaWG bot: return to 4.2.0 after an unfinished upgrade
DefaultDependencies=no
ConditionPathExists=$U42_DIR/armed
RequiresMountsFor=$U42_DIR /opt/awg-bot /etc/awg-bot /usr/local/bin /root
Wants=network-pre.target
After=local-fs.target awg-u42-switch.service
Before=systemd-sysctl.service network-pre.target network.target shutdown.target
Before=nftables.service ssh.socket dnsmasq.service awgbot-dns.service awgbot-admin-dns.service awg-gw-dns.service
Before=awg-bot-guard.service awg-gw-guard.service awg-core.service awg-agent.service awg-bot.service
Before=awg-bot-routing.service awg-link-gw.service
Conflicts=shutdown.target awg-u42-switch.service

[Service]
Type=oneshot
ExecStart=/bin/bash $U42_DIR/back.sh $1
TimeoutStartSec=900

[Install]
WantedBy=sysinit.target
UNIT
}

# u42_prev_make РОЛЬ КАТАЛОГ_AWG ФАЙЛ_СПИСКОВ_DNSMASQ НОВОЕ_ОКРУЖЕНИЕ — дубль и взвод возврата; 4.2.0 уже остановлена.
# 1 — не вышло, причина в U42_WHY: переключать нельзя, отметки armed нет
u42_prev_make() {
    local part="$U42_DIR/prev.part" lib p line
    local -a have=() units=() skip=()
    lib="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    if [[ -e "$U42_DIR/armed" || -e "$U42_DIR/COMMIT" ]]; then
        U42_WHY="прошлая попытка переноса не убрана ($U42_DIR)"; return 1
    fi
    # возврат стирает эти пути перед распаковкой: каталогу самой системы и чужому файлу здесь не место
    prev_data_dir_ok "$2" || { U42_WHY="каталог конфигов AWG в настройках 4.2.0 не по форме: $2"; return 1; }
    [[ -z "$3" || "$3" =~ ^/etc/dnsmasq\.d/[A-Za-z0-9_-][A-Za-z0-9._-]*\.conf$ ]] \
        || { U42_WHY="файл списков dnsmasq в настройках 4.2.0 не в /etc/dnsmasq.d: $3"; return 1; }
    U42_WHY="не записан каталог дубля $part"
    rm -rf "$U42_PREV" "$part" || return 1
    ( umask 077; mkdir -p "$part" ) || return 1
    { u42_prev_paths "$1" "$2" "$3"; printf '%s\n' /var/lib/awg-core /var/lib/awg-bot-ui; } > "$part/drop" || return 1
    printf '%s\n' "${U42_STAY[@]}" > "$part/stay" || return 1
    while IFS= read -r line; do
        while IFS= read -r p; do
            if [[ -e "$p" || -L "$p" ]]; then have+=("${p#/}"); fi
        done < <(compgen -G "$line" || true)
    done < <(u42_prev_paths "$1" "$2" "$3" | sort -u)
    # код 4.2.0 здесь есть всегда, это проверил допуск; пустой перечень — значит, система не читается
    [[ "${#have[@]}" -gt 0 ]] || { U42_WHY="не нашлось ни одного файла 4.2.0"; return 1; }
    # не в дубле: копии базы и кэш сборки (U42_STAY) и сам перенос — новое окружение и код рядом
    for p in "${U42_STAY[@]}" "$4" "$U42_CODE"; do skip+=("--exclude=${p#/}"); done
    U42_WHY="дубль 4.2.0 не записан: нет места или файл не читается"
    ( umask 077
      printf '%s\0' "${have[@]}" | tar --create --file "$part/files.tar" --format=posix --numeric-owner --acls --xattrs \
          --xattrs-include='*' --anchored --no-wildcards "${skip[@]}" -C / --null --files-from=- ) || return 1
    U42_WHY="дубль 4.2.0 не сошёлся с диском"
    tar --diff --file "$part/files.tar" --numeric-owner --acls --xattrs --xattrs-include='*' -C / >&2 || return 1
    U42_WHY="не записано состояние юнитов 4.2.0"
    mapfile -t units < <(_u42_units "$1")
    _u42_state "${units[@]}" > "$part/units" || return 1
    grep -q '^awg-bot\.service enabled ' "$part/units" || return 1
    U42_WHY="служба возврата не поставлена"
    ( cd "$part" && sha256sum files.tar drop stay units > sums ) || return 1
    install -m 0600 "$lib/upgrade42-back.sh" "$U42_DIR/back.sh" || return 1
    mv "$part" "$U42_PREV" || return 1
    { _u42_back_unit "$1" > "$U42_BACK_UNIT" && chmod 0644 "$U42_BACK_UNIT" && systemctl daemon-reload; } || return 1
    systemctl enable awg-u42-back.service >/dev/null 2>&1 || return 1
    # дубль — на диске раньше отметки: с нею загрузка системы начнёт с возврата
    sync || return 1
    : > "$U42_DIR/armed" || return 1
    sync || { rm -f "$U42_DIR/armed"; return 1; }
    U42_WHY=""
}

u42_prev_drop() {  # снять взвод и убрать дубль: удача или отказ до первой замены; 1 — что-то осталось (в дубле секреты)
    systemctl disable awg-u42-back.service >/dev/null 2>&1 || true
    rm -f "$U42_DIR/armed" || return 1
    rm -rf "$U42_PREV" "$U42_DIR/prev.part" "$U42_DIR/back.sh" "$U42_DIR/why" "$U42_BACK_UNIT" || return 1
    systemctl daemon-reload || true
}
