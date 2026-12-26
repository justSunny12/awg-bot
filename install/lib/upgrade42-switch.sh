# upgrade42-switch.sh — часть переноса с 4.2.0 (читается глаголом __u42 awg-bot.sh, сама не запускается): переключение.
# Снимается со следующим минором, как и вся программа переноса.
#
# Терминал (u42_go) согласие получил и только показывает ход. Само переключение — временная служба awg-u42-switch:
# обрыв SSH её не останавливает, а незаконченное доводит её же конец (_u42_post), чем бы он ни был вызван: отказом,
# сроком, убитым процессом или `systemctl stop`. Половины две: первая идёт из .u42-code и кончается, когда код 5.0.0 лёг
# на место; вторая — уже оттуда, тем же процессом.
#
# До отметки armed отказ ничего не менял: 4.2.0 просто запускается снова. После неё возвращает дубль awg-u42-back. После
# COMMIT возврата нет: бот 5.0.0 начал говорить с людьми, и дальше — только предупреждения. Уборка после него снимает
# armed и дубль последними: пока они лежат, она не кончена, и её повторяют конец службы, терминал и новый запуск
# установщика.
#
# Шаги идут под set -e, без `||` вокруг: под ним отказ внутри общих функций awg-bot.sh прошёл бы молча. Причину
# называет ловушка выхода: U42_WHY шага, а нет её — его имя.

# shellcheck source=install/lib/upgrade42.sh
. "$(dirname "${BASH_SOURCE[0]}")/upgrade42.sh"
# shellcheck source=install/lib/upgrade42-old.sh
. "$(dirname "${BASH_SOURCE[0]}")/upgrade42-old.sh"
# shellcheck source=install/lib/upgrade42-net.sh
. "$(dirname "${BASH_SOURCE[0]}")/upgrade42-net.sh"

U42_LIMIT_S=1800                        # с — срок всего переключения
U42_UP_S=120                            # с — сколько ждать агента и таблиц 5.0.0
U42_BACK_S=60                           # с — сколько терминал ждёт прежнего бота после возврата
U42_STEP=""                             # что идёт сейчас

# ── терминал ──────────────────────────────────────────────────────────────────

u42_go() {  # u42_go [АРХИВ] — всё от допуска до итога; зовёт установщик
    local log_pid="" n=0 since
    u42_prepare
    rm -f "${U42_DIR:?}/release.tgz" "${U42_DIR:?}/release.tgz.sig" "${U42_DIR:?}/why" "${U42_DIR:?}/notes" "${U42_DIR:?}/report.txt"
    if [[ -n "${1:-}" && -f "$1" ]]; then
        cp "$1" "$U42_DIR/release.tgz"
        if [[ -f "$1.sig" ]]; then cp "$1.sig" "$U42_DIR/release.tgz.sig"; fi
    fi
    since="$(date '+%F %T')"
    # отказавшая служба прошлой попытки остаётся в systemd и не дала бы завести новую с тем же именем
    systemctl reset-failed awg-u42-switch.service 2>/dev/null || true
    systemd-run --quiet --unit=awg-u42-switch --property=OnFailure=awg-u42-back.service \
        --property=RuntimeMaxSec="$U42_LIMIT_S" \
        --property=ExecStopPost="$(_u42_post)" \
        /bin/bash "$U42_CODE/awg-bot.sh" __u42 switch "$U42_ROLE" "$U42_AWG" "$U42_ENV" \
        || { u42_undo; die "переключение не запустилось (systemd-run) — прежняя версия не изменена"; }
    log "переключаю; терминал можно закрыть — ход: journalctl -fu awg-u42-switch"
    journalctl -fu awg-u42-switch -o cat --since "$since" 2>/dev/null &
    log_pid=$!
    while [[ "$(systemctl is-active awg-u42-switch.service 2>/dev/null)" =~ ^(active|activating|deactivating)$ ]]; do sleep 1; done
    sleep 1
    kill "$log_pid" 2>/dev/null || true
    if [[ -e "$U42_DIR/COMMIT" ]]; then
        if _u42_unclean; then _u42_after; fi         # не довёл и конец службы
        _u42_done
        return 0
    fi
    while [[ -e "$U42_DIR/armed" ]] || ! systemctl is-active --quiet awg-bot.service; do
        # пока возврат идёт, срок не считается: распаковка на медленном диске — минуты, а свой срок у его службы есть
        if [[ "$(systemctl is-active awg-u42-back.service 2>/dev/null)" != "activating" ]]; then
            if (( n >= U42_BACK_S )); then
                die "перенос не удался: $(_u42_why). Прежняя версия ещё не работает, её дубль — $U42_PREV; повторить возврат: sudo systemctl start awg-u42-back"
            fi
            n=$((n + 1))
        fi
        sleep 1
    done
    u42_undo
    die "перенос не удался: $(_u42_why). Работает прежняя v4.2.0"
}

_u42_post() {  # чем кончается служба при любом исходе: OnFailure= не видит чистой остановки — stop, SIGTERM, SIGHUP, SIGINT
    # до взвода возвращать нечего, но прежний бот уже стоит — поднять его; лишний запуск возврата отсекут условия его юнита
    printf "/bin/sh -c '%s'" "if [ -e $U42_DIR/COMMIT ]; then exec /bin/bash $INSTALL_DIR/awg-bot.sh __u42 after $U42_ROLE;\
 elif [ -e $U42_DIR/armed ]; then systemctl --no-block start awg-u42-back.service;\
 else systemctl --no-block start awg-bot.service; fi"
}

_u42_why() {  # причина отказа: до взвода её оставляет переключение, после — отчёт возврата
    local said=""
    if [[ -s "$U42_DIR/why" ]]; then said="$(cat "$U42_DIR/why")"
    elif [[ -f "$U42_DIR/report.txt" ]]; then said="$(sed -n '1s/^Перенос не удался: //p' "$U42_DIR/report.txt")"; fi
    said="${said%.}"
    printf '%s' "${said:-переключение прервано}"
}

# ── служба ────────────────────────────────────────────────────────────────────

_u42_left() {  # выход посреди переключения: причина — файлом, его прочтёт возврат
    local rc="$1"
    [[ "$rc" -ne 0 ]] || return 0
    [[ -s "$U42_DIR/why" ]] || printf '%s\n' "${U42_WHY:-шаг «$U42_STEP» не отработал (код $rc)}" > "$U42_DIR/why"
    cat "$U42_DIR/why" >&2
}

_u42_guarded() {  # любой отказ в этом процессе — с причиной; die общих частей — тоже
    die() { U42_WHY="$*"; exit 1; }
    trap '_u42_left "$?"' EXIT
}

_u42_do() {  # _u42_do СЛОВА ФУНКЦИЯ… — шаг; отказ — выход процесса
    U42_STEP="$1"; U42_WHY=""
    log "$1…"
    "${@:2}"
}

u42_switch() {  # u42_switch РОЛЬ КАТАЛОГ_AWG ОКРУЖЕНИЕ — первая половина
    U42_ROLE="$1"; U42_AWG="$2"; U42_ENV="$3"
    _u42_guarded
    _u42_do "останавливаю прежнюю версию" _u42_stop
    _u42_do "проверяю ещё раз, можно ли переносить" _u42_again
    _u42_do "сохраняю прежнюю версию целиком" _u42_twin
    _u42_do "собираю базу и настройки начисто" _u42_rebuild
    _u42_do "закрываю канал шлюзов на время переключения" _u42_gate
    _u42_do "убираю остатки резерва" _u42_leftovers
    _u42_do "кладу код новой версии" _u42_code_in
    exec /bin/bash "$INSTALL_DIR/awg-bot.sh" __u42 finish "$U42_ROLE" "$U42_AWG" "$U42_ENV"
}

u42_finish() {  # u42_finish РОЛЬ КАТАЛОГ_AWG ОКРУЖЕНИЕ — вторая половина
    U42_ROLE="$1"; U42_AWG="$2"; U42_ENV="$3"
    _u42_guarded
    _u42_do "кладу базу и настройки" _u42_files_in
    _u42_do "ставлю юниты" _u42_units_in
    _u42_do "запускаю службу хоста и агента" _u42_up
    if [[ "$U42_ROLE" == "gateway" ]]; then
        _u42_do "перевожу DNS шлюза" u42_gw_dns_off
        _u42_do "ставлю обвязку шлюза" u42_gateway "$U42_AWG"
    else
        _u42_do "ставлю резолвер пользователей" u42_resolver
        _u42_do "ставлю обвязку РФ-доступа" u42_route
        _u42_do "переписываю сокет входа" u42_socket
        _u42_do "снимаю прежние правила" u42_rules_drop
    fi
    _u42_do "проверяю" _u42_check
    _u42_do "отмечаю удачу" _u42_commit
    trap - EXIT
    _u42_after
}

_u42_stop() {
    systemctl stop awg-bot.service || return 1
    ! systemctl is-active --quiet awg-bot.service || return 1
}

_u42_again() {  # между вопросом и остановкой бот работал
    u42_facts || return 1
    u42_program "$U42_ENV/bin/python" "$U42_CODE" inspect --facts "$U42_DIR/facts" --built "$U42_ENV" || return 1
}

_u42_twin() {  # дубль и взвод возврата
    local lists=""
    u42_dns_addrs > "$U42_DIR/dns"
    if [[ "$U42_ROLE" == "server" ]]; then lists="$(u42_host LISTS)"; fi
    printf '%s\n' "$lists" > "$U42_DIR/lists"
    if ! u42_prev_make "$U42_ROLE" "$U42_AWG" "$lists" "$U42_ENV"; then
        # отметки нет — вернуть нечего, недописанный дубль не нужен
        [[ -e "$U42_DIR/armed" ]] || u42_prev_drop || true
        return 1
    fi
}

_u42_rebuild() {  # сборка на остановленной 4.2.0 обязана дать то, о чём спросили человека
    u42_build || return 1
    U42_WHY="пока читали план, в прежней версии изменилось то, о чём он говорил, — повторите перенос"
    cmp -s "$U42_STAGE/counts" "$U42_DIR/counts" || return 1
    # файл списков дубль уже назвал: сменился — в дубле не тот
    [[ "$U42_ROLE" == "gateway" || "$(u42_host LISTS)" == "$(cat "$U42_DIR/lists")" ]] || return 1
    U42_WHY=""
}

_u42_gate() {  # таблица inet awg_u42: сторона на 5.0.0 не сменит ключей линка, пока возможен возврат
    local port link chain="input" way="iifname"
    port="$(u42_host CHANNEL)"
    if [[ "$U42_ROLE" == "gateway" ]]; then chain="output"; way="oifname"; fi
    { printf 'table inet awg_u42\ndelete table inet awg_u42\ntable inet awg_u42 {\n chain gate {\n'
      printf '  type filter hook %s priority -10; policy accept;\n' "$chain"
      while IFS= read -r link; do
          printf '  %s "%s" tcp dport %s reject with tcp reset\n' "$way" "$link" "$port"
      done < <(u42_host LINK)
      printf ' }\n}\n'; } | nft -f - || return 1
}

_u42_leftovers() {
    local -a ifaces=()
    u42_reserve_drop "$U42_ROLE" "$U42_AWG" || return 1
    if [[ "$U42_ROLE" == "server" ]]; then
        mapfile -t ifaces < <(u42_host IFACE)
        u42_probes_drop "$U42_AWG" "${ifaces[@]}" || return 1
    fi
    _u42_peers > "$U42_DIR/peers"
}

_u42_peers() {  # интерфейсы AWG, по строке: имя, свой открытый ключ, порт, пиры — после переключения те же
    # порт — только у сервера: у шлюза его выбирает ядро, и после перезапуска линка он другой
    local name all port="-"
    all="$(awg show interfaces)" || return 1
    for name in $all; do
        if [[ "$U42_ROLE" == "server" ]]; then port="$(awg show "$name" listen-port)" || return 1; fi
        printf '%s %s %s %s\n' "$name" "$(awg show "$name" public-key)" "$port" "$(awg show "$name" peers | LC_ALL=C sort | tr '\n' ',')"
    done | LC_ALL=C sort
}

_u42_code_in() {  # код — на место прежнего; сам awg-bot.sh дочитывается по открытому файлу
    local one
    shopt -s nullglob dotglob
    for one in "${INSTALL_DIR:?}"/*; do
        case "${one##*/}" in .venvs|.u42-code) ;; *) rm -rf -- "${one:?}" || return 1 ;; esac
    done
    mv -- "$U42_CODE"/* "$INSTALL_DIR"/ || return 1
    shopt -u nullglob dotglob
    rmdir "$U42_CODE" || return 1
    rm -f "${INSTALL_DIR:?}/.awg-bot-installer-tmp" "${INSTALL_DIR:?}/awg-bot.tgz" "${INSTALL_DIR:?}/awg-bot.tgz.sig"
    chmod +x "$INSTALL_DIR/awg-bot.sh"
    install_dir_open
    chmod 0755 "$INSTALL_DIR/.venvs"        # поставленный с umask 077 закрыт, а окружение читают пользователи частей
    venv_switch "$U42_ENV"
    ln -sfn "$INSTALL_DIR/awg-bot.sh" "$SELF_LINK"
}

_u42_files_in() {
    local owner mode path name gw="/etc/awg-gw" gwd="/var/lib/awg-gw"
    local -a gone=("${ETC_DIR:?}/env" "${ETC_DIR:?}/conf" "${DATA_DIR:?}/reserve" "${DATA_DIR:?}/quorum")
    for name in bot.db bot.db-wal bot.db-shm bot.db-journal installed-digest lan-feeds.json update-guard update-ok \
                update-rolled-back update-running update-hold update-guard.lock restore-done.json restore-failed.json \
                .restore-prune .preflight_write_test .tz-adopted lan-feeds.tmp routing-tun_domains.lst routing-tun_domains.tmp \
                routing-home_domains.lst routing-home_domains.tmp routing-domains.lst routing-subnets.lst; do
        gone+=("${DATA_DIR:?}/$name")
    done
    if [[ "$U42_ROLE" == "gateway" ]]; then
        for name in uplink.pending link.prev link.txn rekey.next rekey.prev join.json join.nft uplink.next uplink.render; do
            gone+=("$gw/$name")
        done
        for name in uplink-pin.json reserve.json quorum.json quorum rsv.status own-lists.new own-fill.new \
                    peer-services.conf.new rollback; do gone+=("$gwd/$name"); done
        gone+=(/run/awg-bot/join.status)
        for name in "${U42_AWG:?}"/*.conf.before; do gone+=("$name"); done
    fi
    U42_WHY="прежняя база и настройки не убраны"
    rm -rf -- "${gone[@]:?}" || return 1
    U42_WHY=""
    parts_users "$U42_ROLE"
    parts_dirs "$U42_ROLE"
    while read -r owner mode path; do
        U42_WHY="файл $path не лёг на место"
        if [[ "$owner" == "agent" ]]; then owner="$AGENT_USER"; fi
        mkdir -p "${path%/*}" || return 1
        install -o "$owner" -g "$owner" -m "$mode" "$U42_STAGE/root$path" "$path" || return 1
    done < "$U42_STAGE/owners"
    sync
    u42_program "$INSTALL_DIR/venv/bin/python" "$INSTALL_DIR" verify --out "$U42_STAGE" --placed || return 1
}

_u42_units_in() {
    local name rc
    if [[ "$U42_ROLE" == "gateway" ]]; then
        systemctl disable awg-bot.service || return 1       # своего бота у шлюза больше нет
        rm -f "${UNIT_PATH:?}" || return 1
    else
        GUARD_NFT_OFF=1
    fi
    install_unit
    for name in $(sbin_copies); do
        rc=0
        sbin_copy_sync "$name" || rc=$?
        U42_WHY="копия $name в /usr/local/sbin не легла"
        [[ "$rc" -ne 1 ]] || return 1
    done
    U42_WHY=""
    link_unit_refresh
    release_first_keep "$U42_DIR/release.tgz"
}

_u42_ready() {  # 0 — таблицы 5.0.0 в ядре, значения обвязки названы, агент отвечает
    local t
    local -a tables=(awg_bot_guard)
    # таблицу блокировок 5.0.0 ставит, только когда есть кого закрыть
    if [[ "$U42_ROLE" == "server" && -n "$(u42_host BLOCKED)" ]]; then tables+=(awg_bot_drop); fi
    if [[ "$U42_ROLE" == "gateway" ]]; then tables=(awg_gw_guard)
    elif [[ -f /etc/systemd/system/awg-bot-routing.service && ! -s "$CORE_CONF/routing.env" ]]; then return 1; fi
    for t in "${tables[@]}"; do nft list table inet "$t" >/dev/null 2>&1 || return 1; done
    [[ -S "$AGENT_SOCK" ]] || return 1
    # только 0: отказ агента и упавшая команда отвечают одним кодом
    cli_tool status --tree "$(tree_version "$INSTALL_DIR")" >/dev/null 2>&1
}

_u42_up() {
    local n=0
    systemctl start awg-core.service awg-agent.service || return 1
    while ! _u42_ready; do
        U42_WHY="служба хоста и агент не готовы за $U42_UP_S с"
        (( n < U42_UP_S )) || return 1
        sleep 1; n=$((n + 1))
    done
    U42_WHY=""
}

_u42_check() {
    local u one
    for u in awg-core awg-agent; do
        U42_WHY="$u не работает или перезапускался"
        systemctl is-active --quiet "$u.service" || return 1
        [[ "$(systemctl show -p NRestarts --value "$u.service")" == "0" ]] || return 1
    done
    U42_WHY="интерфейсы AWG, их ключи, порты или пиры не те, что до переключения"
    one="$(_u42_peers)" || return 1
    [[ "$one" == "$(cat "$U42_DIR/peers")" ]] || return 1
    U42_WHY=""
    if [[ "$U42_ROLE" == "server" ]]; then u42_dns_check; fi
}

u42_note() {  # u42_note СЛОВА — переносу не помеха, но человек должен знать: строка в журнал и в отчёт
    warn "$1"
    printf '%s\n' "$1" >> "$U42_DIR/notes"
}

_u42_commit() {
    install -m 0600 "$U42_STAGE/report.txt" "$U42_DIR/report.txt" || return 1
    if [[ -s "$U42_DIR/notes" ]]; then
        { printf '\nПроверьте\n'; sed 's/^/  /' "$U42_DIR/notes"; } >> "$U42_DIR/report.txt" || return 1
    fi
    sync || return 1
    : > "$U42_DIR/COMMIT" || return 1
    sync || { rm -f "${U42_DIR:?}/COMMIT"; return 1; }
}

u42_after() {  # u42_after РОЛЬ — конец службы: уборка, если её оборвали
    U42_ROLE="$1"
    if _u42_unclean; then
        log "уборка после переноса оборвалась — довожу"
        _u42_after
    fi
}

_u42_after() {  # возврата больше нет: отказ здесь — предупреждение; оборванное повторяется с начала
    local name
    if nft list table inet awg_u42 >/dev/null 2>&1; then
        nft delete table inet awg_u42 \
            || warn "канал шлюзов остался закрытым до перезагрузки — откройте: sudo nft delete table inet awg_u42"
    fi
    if [[ "$U42_ROLE" == "server" ]]; then
        systemctl enable --now awg-bot.service || warn "бот не запустился: journalctl -u awg-bot -e"
        # после отметки: две лишние строки в ядре возврата не стоят
        u42_rfp_drop || warn "счётчики резерва остались в таблице учёта до перезагрузки — на учёт не влияют"
    fi
    # пустой каталог прежнего выпуска; у сервера в нём его копии
    if [[ "$U42_ROLE" == "gateway" ]]; then rmdir "${DATA_DIR:?}/backups" 2>/dev/null || true; fi
    rm -f "${U42_COPIES:?}"/awg-bot-4.2-*.tgz.enc || warn "резервные копии прежней версии не убраны — удалите $U42_COPIES/awg-bot-4.2-*.tgz.enc"
    rm -rf "${U42_STAGE:?}" "${U42_DIR:?}/facts" || warn "собранное не убрано, в нём токен — удалите $U42_STAGE"
    for name in err env counts dns lists peers notes release.tgz release.tgz.sig; do rm -f "${U42_DIR:?}/$name" || true; done
    venv_prune || true
    # последним: armed и дубль — отметка, что уборка не кончена
    u42_prev_drop || warn "дубль прежней версии не убран, в нём ключи и токен — удалите $U42_PREV"
    log "переключение завершено"
}
