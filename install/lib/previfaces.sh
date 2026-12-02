# install/lib/previfaces.sh — часть awg-bot.sh: юниты интерфейсов и интерфейсы в ядре
# при возврате на прежнюю версию — к снимку данных и к вернувшимся конфигам AWG.
#
# Не запускается сам: awg-bot.sh читает его при разборе рядом с prevhost.sh (там —
# общая шапка возврата и строки meta снимка); зовут его функции снимка и возврата
# (prev_data_copy, prev_data_put) и доводка восстановления (restoreswap.sh).
#
#   юниты           снимок помнит, какие юниты интерфейсов были включены и
#                   активны (awg-quick@<имя>, awg-link@<имя> по конфигам каталога;
#                   awg-link-gw — если юнит стоит), и какие
#                   интерфейсы каталога стояли в ядре. Возврат:
#                   юнит, которого в перечне нет, — остановить и снять с
#                   автозагрузки (до замены файлов: остановке нужен его конфиг);
#                   бывший включённым — включить, бывший активным — запустить.
#                   Состояние юнита по systemd бывает ложью: интерфейс, опущенный
#                   `awg-quick down` мимо юнита (так гасил отслуживший интерфейс
#                   финал переезда до этих правил), оставляет oneshot-юнит
#                   «active» без интерфейса в ядре. Поэтому юнит, который по
#                   перечню работал, а его интерфейса в ядре нет, —
#                   перезапускается, каким бы ни было его состояние, и после
#                   запуска интерфейс проверяется. Обратное: интерфейс сервера
#                   в ядре, его юнит не работает, а на момент снимка в ядре его
#                   не было, — снимается `awg-quick down` по нынешнему конфигу,
#                   до замены файлов (остановка неработающего юнита ничего не
#                   делает, а хукам PostDown нужен конфиг, с которым он поднят).
#                   Из запуска службы хоста (срок 90 с) юнит, который уже запускается
#                   (прогон идёт или запуск ждёт очереди — у шлюза обвязка за аплинком),
#                   возврат не ждёт и не запускает; его конфиг вернулся другим — идущему
#                   перезапуск в очередь (--no-block), ждущему — ничего: прочтёт вернувшийся.
#   ядро            интерфейс, чей конфиг вернулся другим: изменились только пиры
#                   интерфейса с пользователями (юнит awg-quick@) — `awg syncconf`
#                   среза `awg-quick strip`, как это делает само приложение:
#                   сессии остальных пользователей не рвутся. Изменился раздел
#                   [Interface] (ключ, порт, адрес, обфускация, хуки), набор
#                   сетей в AllowedIPs или это линк — перезапуск его юнита:
#                   syncconf не ставит ни адресов, ни маршрутов, ни хуков, а
#                   юнит линка перевыставляет и маршруты, и правила.
#                   Прежняя версия на старте конфиги с ядром не сверяет
#                   (сверка пиров читает файлы), поэтому это делается здесь.

IFACE_FIXED_UNITS="awg-link-gw.service"   # юнит линка с именем интерфейса внутри

# ── юниты интерфейсов ────────────────────────────────────────────────────────
iface_conf_names() {  # iface_conf_names КАТАЛОГ… — имена интерфейсов по файлам *.conf, по строке
    local d f n
    for d in "$@"; do
        for f in "$d"/*.conf; do
            if [[ ! -f "$f" ]]; then continue; fi
            n="$(basename "$f" .conf)"
            if [[ "$n" =~ ^[A-Za-z0-9_.-]{1,15}$ ]]; then printf '%s\n' "$n"; fi
        done
    done | LC_ALL=C sort -u
}

iface_unit_candidates() {  # iface_unit_candidates КАТАЛОГ… — юниты, которые могут держать интерфейсы этих каталогов
    local n u
    iface_conf_names "$@" | while IFS= read -r n; do
        printf '%s\n' "awg-quick@$n.service" "awg-link@$n.service"
    done
    # юнит с постоянным именем — только если он на хосте стоит: о чужом systemd не спрашиваем
    for u in $IFACE_FIXED_UNITS; do
        if [[ -f "$(dirname "$UNIT_PATH")/$u" ]]; then printf '%s\n' "$u"; fi
    done
}

iface_units_state() {  # юниты со stdin → «UNIT=<юнит> <включён> <активен>» для включённых или активных
    local u en ac
    while IFS= read -r u; do
        en=0; ac=0
        if systemctl is-enabled --quiet "$u" 2>/dev/null; then en=1; fi
        if systemctl is-active --quiet "$u" 2>/dev/null; then ac=1; fi
        if [[ "$en" -eq 1 || "$ac" -eq 1 ]]; then printf 'UNIT=%s %s %s\n' "$u" "$en" "$ac"; fi
    done
}

iface_unit_boot() {  # iface_unit_boot ЮНИТ → «activating» — запуск идёт, «queued» — запуск ждёт очереди systemd; пусто — иначе и вне запуска службы хоста
    [[ "${PREV_FROM_START:-0}" == "1" ]] || return 0
    local line st="" job=""
    while IFS= read -r line; do
        case "$line" in ActiveState=*) st="${line#*=}" ;; Job=*) job="${line#*=}" ;; esac
    done < <(systemctl show -p ActiveState -p Job "$1" 2>/dev/null || true)
    # юнит, чей запуск ждёт очереди (за другим юнитом), остаётся inactive (или failed) с заданием
    if [[ "$st" == "activating" ]]; then printf 'activating'
    elif [[ ( "$st" == "inactive" || "$st" == "failed" ) && -n "$job" && "$job" != "0" ]]; then printf 'queued'; fi
    return 0
}

iface_unit_of() {  # iface_unit_of ИМЯ → активный (из запуска службы хоста — и запускающийся) юнит, который держит интерфейс; пусто — не найден
    local n="$1" u f
    for u in "awg-quick@$n.service" "awg-link@$n.service"; do
        if systemctl is-active --quiet "$u" 2>/dev/null || [[ -n "$(iface_unit_boot "$u")" ]]; then printf '%s' "$u"; return 0; fi
    done
    for u in $IFACE_FIXED_UNITS; do
        f="$(dirname "$UNIT_PATH")/$u"
        if [[ -f "$f" ]] && grep -qE "^Environment=\"?[A-Z_]*_IF=$n\"?[[:space:]]*\$" "$f" 2>/dev/null \
           && { systemctl is-active --quiet "$u" 2>/dev/null || [[ -n "$(iface_unit_boot "$u")" ]]; }; then
            printf '%s' "$u"; return 0
        fi
    done
    return 0
}

iface_of_unit() {  # iface_of_unit ЮНИТ → имя интерфейса, который он держит; пусто — не узнать
    local u="$1" n f
    case "$u" in
        awg-quick@*.service|awg-link@*.service) n="${u#*@}"; n="${n%.service}" ;;
        *)
            f="$(dirname "$UNIT_PATH")/$u"
            # первая строка — не конвейером в head: под pipefail ранний выход head роняет sed
            n="$(sed -nE 's/^Environment="?[A-Z_]*_IF=([A-Za-z0-9_.-]{1,15})"?[[:space:]]*$/\1/p' "$f" 2>/dev/null)" || n=""
            n="${n%%$'\n'*}"
            ;;
    esac
    if [[ "$n" =~ ^[A-Za-z0-9_.-]{1,15}$ ]]; then printf '%s' "$n"; fi
}

iface_kernel_state() {  # iface_kernel_state КАТАЛОГ → «IFUPS=1» и «IFUP=<имя>» на интерфейсы каталога в ядре; ip нет — пусто
    local n
    command -v ip >/dev/null 2>&1 || return 0
    printf 'IFUPS=1\n'
    iface_conf_names "$1" | while IFS= read -r n; do
        if ip link show "$n" >/dev/null 2>&1; then printf 'IFUP=%s\n' "$n"; fi
    done
}

iface_was_up() {  # iface_was_up ИМЯ ВКЛЮЧЁН — 0: по снимку интерфейс должен стоять в ядре
    # Ядро на момент снимка спрошено — по нему; нет — по автозагрузке юнита
    if grep -qx 'IFUPS=1' "$PREV_DATA/meta" 2>/dev/null; then
        grep -qx "IFUP=$1" "$PREV_DATA/meta" 2>/dev/null
    else
        [[ "$2" == "1" ]]
    fi
}

# ── конфиг и ядро ────────────────────────────────────────────────────────────
iface_conf_head() {  # раздел [Interface] конфига (всё до первого пира), без хвостовых пробелов
    awk '/^[[:space:]]*\[Peer\]/ { exit } { sub(/[[:space:]]+$/, ""); print }' "$1" 2>/dev/null || true
}

iface_conf_nets() {  # сети AllowedIPs конфига, кроме адресов /32: по ним awg-quick ставит маршруты при подъёме
    { sed -nE 's/^[[:space:]]*AllowedIPs[[:space:]]*=[[:space:]]*//p' "$1" 2>/dev/null || true; } \
        | tr ',' '\n' | tr -d ' \t\r' | { grep -vE '(^$|/32$)' || true; } | LC_ALL=C sort -u
}

iface_conf_changed() {  # iface_conf_changed НЫНЕШНИЙ_КАТАЛОГ КАТАЛОГ_СНИМКА → «имя peers|full» на каждый конфиг, вернувшийся другим
    local cur="$1" snap="$2" n
    iface_conf_names "$snap" | while IFS= read -r n; do
        # конфига сейчас нет — интерфейса по нему в ядре нет: его поднимет запуск юнита
        if [[ ! -f "$cur/$n.conf" ]] || cmp -s "$cur/$n.conf" "$snap/$n.conf"; then continue; fi
        if [[ "$(iface_conf_head "$cur/$n.conf")" == "$(iface_conf_head "$snap/$n.conf")" \
              && "$(iface_conf_nets "$cur/$n.conf")" == "$(iface_conf_nets "$snap/$n.conf")" ]]; then
            printf '%s peers\n' "$n"
        else
            printf '%s full\n' "$n"
        fi
    done
}

iface_syncconf() {  # iface_syncconf КАТАЛОГ ИМЯ — пиры конфига в ядро без перезапуска интерфейса; 1 — не вышло
    local dir="$1" n="$2" tmp rc=0
    command -v awg >/dev/null 2>&1 && command -v awg-quick >/dev/null 2>&1 || return 1
    # срез — рядом с конфигом и 0600 с первого байта: в нём закрытый ключ интерфейса
    tmp="$(umask 077; mktemp "$dir/.strip.XXXXXX" 2>/dev/null)" || return 1
    if awg-quick strip "$dir/$n.conf" > "$tmp" 2>/dev/null && awg syncconf "$n" "$tmp" 2>/dev/null; then rc=0; else rc=1; fi
    rm -f "$tmp"
    return "$rc"
}

iface_units_drop_extra() {  # iface_units_drop_extra НЫНЕШНИЙ_КАТАЛОГ КАТАЛОГ_СНИМКА — юниты, которых на момент снимка не было: стоп и с автозагрузки
    # До замены файлов: остановке интерфейса (awg-quick down, --down скрипта линка) нужен его конфиг.
    # Перечня в снимке нет вовсе — состояние юнитов на момент снимка неизвестно
    # (systemctl тогда не отвечал): по пустому перечню ничего не останавливаем.
    grep -q '^UNIT=' "$PREV_DATA/meta" 2>/dev/null || return 0
    local u
    iface_unit_candidates "$1" "$2" | LC_ALL=C sort -u | while IFS= read -r u; do
        if grep -qF "UNIT=$u " "$PREV_DATA/meta" 2>/dev/null; then continue; fi
        if systemctl is-enabled --quiet "$u" 2>/dev/null || systemctl is-active --quiet "$u" 2>/dev/null; then
            if systemctl disable --now "$u" >/dev/null 2>&1; then
                log "юнит $u остановлен и снят с автозагрузки: на момент снимка его не было"
            else
                warn "юнит $u не остановлен — на момент снимка его не было: systemctl disable --now $u"
            fi
        fi
    done
    return 0
}

iface_kernel_drop_extra() {  # iface_kernel_drop_extra НЫНЕШНИЙ_КАТАЛОГ — интерфейсы сервера в ядре мимо юнита, которых на момент снимка там не было: вниз
    # После iface_units_drop_extra и до замены файлов: хукам PostDown нужен
    # нынешний конфиг. Только интерфейсы сервера (юнит awg-quick@): линки снимают
    # их юниты и скрипты вместе с маршрутами. Ядро на момент снимка не спрошено —
    # не знаем, что там стояло: ничего не снимаем.
    grep -qx 'IFUPS=1' "$PREV_DATA/meta" 2>/dev/null || return 0
    if is_gateway_role; then return 0; fi
    local cur="$1" n
    iface_conf_names "$cur" | while IFS= read -r n; do
        if [[ "$n" =~ ^awg(link|pair|rsv|q) ]]; then continue; fi
        if grep -qx "IFUP=$n" "$PREV_DATA/meta" 2>/dev/null; then continue; fi
        ip link show "$n" >/dev/null 2>&1 || continue
        if systemctl is-active --quiet "awg-quick@$n.service" 2>/dev/null; then continue; fi
        if awg-quick down "$cur/$n.conf" >/dev/null 2>&1; then
            log "интерфейс $n снят: на момент снимка его в ядре не было, а юнит awg-quick@$n.service не работает"
        else
            warn "интерфейс $n не снят — на момент снимка его в ядре не было: awg-quick down $n"
        fi
    done
    return 0
}

iface_up_check() {  # iface_up_check ЮНИТ ИМЯ — после запуска юнита: интерфейс в ядре или предупреждение
    if [[ -z "$2" ]] || ip link show "$2" >/dev/null 2>&1; then return 0; fi
    warn "интерфейс $2 не поднялся после запуска $1 — подними его руками: systemctl restart $1, проверка — ip link show $2, причина — journalctl -u $1 -e -o short-iso"
}

iface_units_settle() {  # iface_units_settle КАТАЛОГ «ИЗМЕНЁННЫЕ» [КОГДА] — после замены файлов: юниты к перечню снимка, ядро — к вернувшимся конфигам
    # КОГДА — о каком моменте перечень, словами вызывающего (откат — снимок, восстановление — до него)
    local dir="$1" changed="$2" when="${3:-на момент снимка}" line u en ac started=" " n how owner up
    while IFS= read -r line; do
        case "$line" in UNIT=*) ;; *) continue ;; esac
        line="${line#UNIT=}"; u="${line%% *}"; line="${line#* }"; en="${line%% *}"; ac="${line#* }"
        # перечень — из meta снимка, sha256 его не покрывает: в systemctl идёт только имя юнита интерфейса
        if [[ ! "$u" =~ ^awg-[A-Za-z0-9@_.-]+\.service$ ]]; then continue; fi
        if [[ "$en" == "1" ]] && ! systemctl is-enabled --quiet "$u" 2>/dev/null; then
            systemctl enable "$u" >/dev/null 2>&1 || warn "юнит $u не включён в автозагрузку: systemctl enable $u"
        fi
        [[ "$ac" == "1" ]] || continue
        # интерфейс юнита — только с конфигом в каталоге: о чужом в ядре не судим
        n="$(iface_of_unit "$u")"
        if [[ -n "$n" && ! -f "$dir/$n.conf" ]]; then n=""; fi
        if ! systemctl is-active --quiet "$u" 2>/dev/null; then
            # уже запускается — не ждём (срок запуска службы хоста) и не запускаем: его запуск идёт без нас
            if [[ -n "$(iface_unit_boot "$u")" ]]; then continue; fi
            if systemctl start "$u" >/dev/null 2>&1; then
                started="$started$u "
                log "юнит $u запущен: $when он работал"
                iface_up_check "$u" "$n"
            else
                warn "юнит $u не запустился — journalctl -u $u -e -o short-iso"
            fi
        elif [[ -n "$n" ]] && ! ip link show "$n" >/dev/null 2>&1 && iface_was_up "$n" "$en"; then
            # «active» без интерфейса: опущен мимо юнита — запуск не поднимет, только перезапуск
            if systemctl restart "$u" >/dev/null 2>&1; then
                started="$started$u "
                log "юнит $u перезапущен: $when он работал, а интерфейса $n в ядре нет"
                iface_up_check "$u" "$n"
            else
                warn "юнит $u не перезапустился — интерфейса $n в ядре нет: journalctl -u $u -e -o short-iso"
            fi
        fi
    done < "$PREV_DATA/meta"
    if [[ -z "$changed" ]]; then return 0; fi
    printf '%s\n' "$changed" | while read -r n how; do
        if [[ -z "$n" ]]; then continue; fi
        up=0; if ip link show "$n" >/dev/null 2>&1; then up=1; fi
        # не поднят — конфиг возьмёт запуск юнита; кроме уже идущего: он мог прочесть прежний
        if [[ "$up" -eq 0 && "${PREV_FROM_START:-0}" != "1" ]]; then continue; fi
        owner="$(iface_unit_of "$n")"
        case "$started" in *" $owner "*) continue ;; esac                          # только что запущен уже с вернувшимся конфигом
        case "$(if [[ -n "$owner" ]]; then iface_unit_boot "$owner"; fi)" in
            queued) continue ;;                                                    # ждёт очереди: прочтёт уже вернувшийся
            activating)
                if systemctl --no-block restart "$owner" >/dev/null 2>&1; then
                    log "интерфейс $n: конфиг вернулся другим, а $owner ещё запускается — перезапуск поставлен в очередь"
                else
                    warn "перезапуск $owner не поставлен в очередь — интерфейс $n может остаться на прежних значениях: systemctl restart $owner"
                fi
                continue ;;
        esac
        if [[ "$up" -eq 0 ]]; then continue; fi
        if [[ "$how" == "peers" && "$owner" == "awg-quick@$n.service" ]] && iface_syncconf "$dir" "$n"; then
            log "интерфейс $n приведён к вернувшемуся конфигу без перезапуска (awg syncconf)"
            continue
        fi
        if [[ -z "$owner" ]]; then
            warn "конфиг интерфейса $n вернулся, а его юнит не найден — интерфейс работает на прежних значениях: перезапусти его"
        elif systemctl restart "$owner" >/dev/null 2>&1; then
            log "интерфейс $n приведён к вернувшемуся конфигу перезапуском $owner"
        else
            warn "юнит $owner не перезапустился — интерфейс $n работает на прежних значениях: journalctl -u $owner -e -o short-iso"
        fi
    done
    return 0
}
