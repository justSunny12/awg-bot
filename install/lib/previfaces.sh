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
#                   обвязку шлюза, чьего юнита в снимке нет (раздел gw-unit),
#                   снимает целиком её скрипт возвращённой версии (--rollback);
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
#                   Из запуска службы хоста (срок — 15 минут) юнит, который уже запускается
#                   (прогон идёт или запуск ждёт очереди — у шлюза обвязка за аплинком),
#                   возврат не ждёт и не запускает (строка в журнале — есть); конфиг
#                   awg-quick@ или awg-link@ вернулся другим — идущему перезапуск в очередь
#                   (--no-block), ждущему — ничего: прочтёт вернувшийся. Запуск обвязки
#                   шлюза оттуда — только в очередь: её прогон идёт до 15 минут.
#                   Юнит обвязки шлюза сам линк к вернувшемуся конфигу не приведёт (см.
#                   IFACE_FIXED_UNITS). Поэтому во всех путях возврата: его конфиг вернётся
#                   другим — юнит останавливается, а интерфейс снимается по нынешнему
#                   конфигу до замены файлов; после замены юнит запускается. Не трогается
#                   только юнит, который не работает, не запускается и на момент снимка
#                   не работал: возврат его и так не запустит. Сверка ядра с вернувшимися
#                   конфигами интерфейс такого юнита не трогает никогда: перезапуск поднятый
#                   линк к конфигу не приводит, а отказ остановки уже назван с командой.
#                   Снимок без IFUPS (на хосте не было ip): юнит, работавший без
#                   интерфейса, перезапускается, только если он был включён
#                   (отслуживший интерфейс снят с автозагрузки — поднимать его нельзя).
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
#   чужие конфиги   возврат по снимку (IFACE_OWN_ONLY=1) юниты awg-quick@/awg-link@ и
#                   интерфейсы чужих конфигов каталога не останавливает, не включает,
#                   не запускает и не снимает (prevhost.sh, prev_own_load).

# Юнит обвязки шлюза: имя интерфейса — в его строках. Его запуск — полный прогон скрипта обвязки (срок юнита —
# 15 минут); остановка интерфейс не снимает (ExecStop нет); запуск поднятый интерфейс не трогает и конфиг на
# месте считает тем, с которым интерфейс поднят. Отсюда iface_fixed_halt и iface_unit_run.
IFACE_FIXED_UNITS="awg-link-gw.service"
IFACE_FIXED_U=""          # ответ iface_fixed_unit
IFACE_LIFE=""             # ответ iface_unit_life
IFACE_HALTED=" "          # «юнит:исход» остановленных до замены файлов (iface_fixed_halt): после неё — запустить;
                          # исход — down: интерфейс снят, none: его в ядре не было, kept: снять не вышло
IFACE_IDLE=" "            # юниты обвязки, которые iface_fixed_halt не тронул: не работают и не работали
IFACE_STARTED=" "         # юниты, которые iface_units_settle запускал (с любым исходом): второй раз их не трогают
IFACE_GW_GONE=" "         # юниты обвязки шлюза, которую iface_gw_unsnapped_drop снимал скриптом
IFACE_OWN_ONLY=0          # 1 — возврат по снимку: юниты awg-quick@/awg-link@ — только конфигов продукта (prev_own_load)

# ── юниты интерфейсов ────────────────────────────────────────────────────────
iface_own_unit() {  # iface_own_unit ЮНИТ — 0: возврату можно его трогать (юнит чужого конфига — нет)
    # Восстановление зовёт те же функции без перечня — для него все юниты каталога свои, как прежде
    [[ "${IFACE_OWN_ONLY:-0}" == "1" ]] || return 0
    local n
    case "$1" in
        awg-quick@*.service|awg-link@*.service) n="${1#*@}"; prev_own_has "${n%.service}" ;;
        *) return 0 ;;
    esac
}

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
        if [[ -f "${UNIT_PATH%/*}/$u" ]]; then printf '%s\n' "$u"; fi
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

iface_unit_life() {  # iface_unit_life ЮНИТ → IFACE_LIFE: «active»; «activating» — запуск идёт; «queued» — запуск ждёт очереди systemd; пусто — стоит (одним systemctl show)
    local line st="" job=""
    IFACE_LIFE=""
    while IFS= read -r line; do
        case "$line" in ActiveState=*) st="${line#*=}" ;; Job=*) job="${line#*=}" ;; esac
    done < <(systemctl show -p ActiveState -p Job "$1" 2>/dev/null || true)
    case "$st" in
        active|activating) IFACE_LIFE="$st" ;;
        # юнит, чей запуск ждёт очереди (за другим юнитом), остаётся inactive (или failed) с заданием
        inactive|failed) if [[ -n "$job" && "$job" != "0" ]]; then IFACE_LIFE="queued"; fi ;;
    esac
    return 0
}

iface_fixed_unit() {  # iface_fixed_unit ИМЯ → IFACE_FIXED_U: юнит с постоянным именем, в чьих строках назван интерфейс; пусто — нет
    local u f
    IFACE_FIXED_U=""
    for u in $IFACE_FIXED_UNITS; do
        f="${UNIT_PATH%/*}/$u"
        if [[ -f "$f" ]] && grep -qE "^Environment=\"?[A-Z_]*_IF=$1\"?[[:space:]]*\$" "$f" 2>/dev/null; then
            IFACE_FIXED_U="$u"; return 0
        fi
    done
    return 0
}

iface_unit_of() {  # iface_unit_of ИМЯ → «юнит» — работающий юнит, который держит интерфейс; из запуска службы хоста — и запускающийся: «юнит activating|queued»; пусто — не найден
    local n="$1" u
    iface_fixed_unit "$n"
    for u in "awg-quick@$n.service" "awg-link@$n.service" $IFACE_FIXED_U; do
        if systemctl is-active --quiet "$u" 2>/dev/null; then printf '%s' "$u"; return 0; fi
        [[ "${IN_CORE_START:-0}" == "1" ]] || continue
        iface_unit_life "$u"
        case "$IFACE_LIFE" in activating|queued) printf '%s %s' "$u" "$IFACE_LIFE"; return 0 ;; esac
    done
    return 0
}

iface_fixed_halt() {  # iface_fixed_halt НЫНЕШНИЙ_КАТАЛОГ «ИЗМЕНЁННЫЕ» — до замены файлов: юнит обвязки, чей конфиг вернётся другим, — стоп, интерфейс — вниз (IFACE_HALTED)
    # Вернувшийся конфиг такой юнит возьмёт, только если его прогона нет, а интерфейса в ядре нет
    # (IFACE_FIXED_UNITS). До замены: прогон, начатый раньше, держит копию нынешнего конфига и положил бы её
    # поверх вернувшегося; снятию интерфейса нужен конфиг, с которым он поднят
    local cur="$1" n how u
    IFACE_HALTED=" "; IFACE_IDLE=" "
    while read -r n how; do
        [[ -n "$n" ]] || continue
        iface_fixed_unit "$n"; u="$IFACE_FIXED_U"
        [[ -n "$u" ]] || continue
        iface_unit_life "$u"
        # не работает, не запускается и на момент снимка не работал — возврат его не запустит: не трогаем
        if [[ -z "$IFACE_LIFE" ]] && ! grep -qxF -e "UNIT=$u 0 1" -e "UNIT=$u 1 1" "$PREV_DATA/meta" 2>/dev/null; then
            IFACE_IDLE="$IFACE_IDLE$u "
            continue
        fi
        if ! systemctl stop "$u" >/dev/null 2>&1; then
            warn "юнит $u не остановлен — интерфейс $n останется на прежних значениях: systemctl stop $u && awg-quick down $n && systemctl start $u"
            continue
        fi
        if ! ip link show "$n" >/dev/null 2>&1; then
            IFACE_HALTED="$IFACE_HALTED$u:none "
            log "юнит $u остановлен, интерфейс $n не поднят — снимать нечего: его конфиг вернётся другим"
        elif ! awg-quick down "$cur/$n.conf" >/dev/null 2>&1; then
            IFACE_HALTED="$IFACE_HALTED$u:kept "
            warn "интерфейс $n не снят — он останется на прежних значениях: awg-quick down $n && systemctl restart $u"
        else
            IFACE_HALTED="$IFACE_HALTED$u:down "
            log "юнит $u остановлен, интерфейс $n снят: его конфиг вернётся другим"
        fi
    done <<< "$2"
    return 0
}

iface_halted_add() {  # iface_halted_add «ЮНИТ:КАК …» — после iface_fixed_halt: остановленные прерванным проходом возврата (журнал) — к своим
    # Доводка застаёт такой юнит стоящим, а интерфейс снятым: своя остановка назвала бы его «не поднят» или
    # «не работал» — запустит его и скажет о нём записанное первым проходом. Строка журнала не по форме — мимо
    local e u
    for e in $1; do
        u="${e%:*}"
        [[ "$u" =~ ^awg-[A-Za-z0-9@_.-]+\.service$ ]] || continue
        case "${e##*:}" in down|none|kept) ;; *) continue ;; esac
        IFACE_HALTED="${IFACE_HALTED// $u:down / }"; IFACE_HALTED="${IFACE_HALTED// $u:none / }"
        IFACE_HALTED="${IFACE_HALTED// $u:kept / }"; IFACE_HALTED="$IFACE_HALTED$e "
        IFACE_IDLE="${IFACE_IDLE// $u / }"
    done
    return 0
}

iface_unit_run() {  # iface_unit_run start|restart ЮНИТ — 0: исполнено; 2: поставлено в очередь (строка — здесь); 1: отказ
    # Из запуска службы хоста прогон обвязки не ждётся никогда: срок её юнита — 15 минут, и столько же — срок
    # запуска службы хоста; ожидание съело бы его целиком
    if [[ "${IN_CORE_START:-0}" == "1" && " $IFACE_FIXED_UNITS " == *" $2 "* ]]; then
        systemctl --no-block "$1" "$2" >/dev/null 2>&1 || return 1
        if [[ "$1" == "restart" ]]; then
            log "перезапуск $2 поставлен в очередь — возврат его не ждёт"
        else
            log "запуск $2 поставлен в очередь — возврат его не ждёт"
        fi
        return 2
    fi
    systemctl "$1" "$2" >/dev/null 2>&1 || return 1
}

iface_of_unit() {  # iface_of_unit ЮНИТ → имя интерфейса, который он держит; пусто — не узнать
    local u="$1" n f
    case "$u" in
        awg-quick@*.service|awg-link@*.service) n="${u#*@}"; n="${n%.service}" ;;
        *)
            f="${UNIT_PATH%/*}/$u"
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

iface_gw_unsnapped_drop() {  # обвязка шлюза, подключённого после снимка, — снять целиком скриптом обвязки (IFACE_GW_GONE)
    # Файл её юнита на месте, а в снимке (раздел gw-unit) его нет. Остановка юнита сняла бы только прогон, а
    # линк, таблицы, маршруты и каталог обвязки остались бы под базой, которая о шлюзе не знает: их снимает
    # скрипт обвязки кода на месте (возвращённой версии), как любой прогон обвязки после возврата. Признак —
    # из файлов снимка, а не из перечня юнитов: у шлюза, подключённого после снимка, на момент снимка могло не
    # быть ни одного юнита интерфейса. До замены файлов и при любом каталоге конфигов AWG в снимке: замена
    # файлов хоста уберёт файл юнита, и без снятия линк остался бы без юнита
    local u
    IFACE_GW_GONE=" "
    for u in $IFACE_FIXED_UNITS; do
        [[ -f "${UNIT_PATH%/*}/$u" ]] || continue
        grep -qx 'HOST=gw-unit 1' "$PREV_DATA/meta" 2>/dev/null || continue
        [[ ! -e "$PREV_DATA/host/gw-unit/$u" ]] || continue
        IFACE_GW_GONE="$IFACE_GW_GONE$u "
        # идущий прогон отпускает замок обвязки: снятию нужен он; отказ остановки скажет отказ снятия
        systemctl stop "$u" >/dev/null 2>&1 || true
        if sh "$INSTALL_DIR/install/routing-gw-setup.sh" --rollback >/dev/null 2>&1; then
            log "шлюз подключён после снимка: обвязка снята целиком — после возврата шлюз не подключён, подключи его заново командой из бота сервера AWG"
        else
            warn "шлюз подключён после снимка, а обвязка не снята: sh $INSTALL_DIR/install/routing-gw-setup.sh --rollback"
            iface_unit_drop "$u"
        fi
    done
    return 0
}

iface_units_drop_extra() {  # iface_units_drop_extra НЫНЕШНИЙ_КАТАЛОГ КАТАЛОГ_СНИМКА — юниты, которых на момент снимка не было: стоп и с автозагрузки
    # До замены файлов: остановке интерфейса (awg-quick down, --down скрипта линка) нужен его конфиг.
    # Обвязку шлюза, подключённого после снимка, уже сняла iface_gw_unsnapped_drop (IFACE_GW_GONE).
    local u
    # Перечня в снимке нет вовсе — состояние юнитов на момент снимка неизвестно
    # (systemctl тогда не отвечал): по пустому перечню ничего не останавливаем.
    grep -q '^UNIT=' "$PREV_DATA/meta" 2>/dev/null || return 0
    iface_unit_candidates "$1" "$2" | LC_ALL=C sort -u | while IFS= read -r u; do
        if grep -qF "UNIT=$u " "$PREV_DATA/meta" 2>/dev/null; then continue; fi
        case "${IFACE_GW_GONE:- }" in *" $u "*) continue ;; esac
        iface_own_unit "$u" || continue
        iface_unit_drop "$u"
    done
    return 0
}

iface_unit_drop() {  # iface_unit_drop ЮНИТ — юнит, которого на момент снимка не было: работает или включён — стоп и с автозагрузки
    if systemctl is-enabled --quiet "$1" 2>/dev/null || systemctl is-active --quiet "$1" 2>/dev/null; then
        if systemctl disable --now "$1" >/dev/null 2>&1; then
            log "юнит $1 остановлен и снят с автозагрузки: на момент снимка его не было"
        else
            warn "юнит $1 не остановлен — на момент снимка его не было: systemctl disable --now $1"
        fi
    fi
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
        iface_own_unit "awg-quick@$n.service" || continue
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

iface_ownerless_warn() {  # iface_ownerless_warn ИМЯ — конфиг поднятого интерфейса вернулся, а держащего его юнита нет
    warn "конфиг интерфейса $1 вернулся, а его юнит не найден — интерфейс работает на прежних значениях: перезапусти его"
}

iface_units_settle() {  # iface_units_settle КАТАЛОГ «ИЗМЕНЁННЫЕ» [КОГДА] — после замены файлов: юниты к перечню снимка, ядро — к вернувшимся конфигам
    # КОГДА — о каком моменте перечень, словами вызывающего (откат — снимок, восстановление — до него)
    local dir="$1" changed="$2" when="${3:-на момент снимка}" line u en ac started=" " n how owner boot up r e was
    local idle="${IFACE_IDLE:- }"
    # остановленные до замены (iface_fixed_halt) — снова: интерфейс поднимется по конфигу на месте
    for e in ${IFACE_HALTED:-}; do
        u="${e%:*}"; was="${e##*:}"
        n="$(iface_of_unit "$u")"
        started="$started$u "                       # отказ запуска — тоже: второй попытки и второй строки не будет
        r=0; iface_unit_run start "$u" || r=$?
        if [[ "$r" -eq 1 ]]; then
            if [[ "$was" == "down" ]]; then
                warn "юнит $u не запустился — интерфейс $n снят возвратом и не поднят: journalctl -u $u"
            else
                warn "юнит $u не запустился — journalctl -u $u -e -o short-iso"
            fi
            continue
        fi
        [[ "$r" -eq 0 ]] || continue
        # интерфейс не снялся — запуск поднятый не трогает: последнее слово за предупреждением о снятии
        [[ "$was" != "kept" ]] || continue
        if [[ $'\n'"$changed"$'\n' != *$'\n'"$n "* ]]; then
            log "юнит $u запущен снова — конфиг интерфейса $n не вернулся"
        elif ip link show "$n" >/dev/null 2>&1; then
            log "интерфейс $n приведён к вернувшемуся конфигу перезапуском $u"
        fi
        # линк, которого по снимку в ядре не было, скрипт обвязки мог не поднять сознательно — совет не к месту
        en=0; if grep -qxF -e "UNIT=$u 1 0" -e "UNIT=$u 1 1" "$PREV_DATA/meta" 2>/dev/null; then en=1; fi
        if iface_was_up "$n" "$en"; then iface_up_check "$u" "$n"; fi
    done
    IFACE_HALTED=" "; IFACE_IDLE=" "
    while IFS= read -r line; do
        case "$line" in UNIT=*) ;; *) continue ;; esac
        line="${line#UNIT=}"; u="${line%% *}"; line="${line#* }"; en="${line%% *}"; ac="${line#* }"
        # перечень — из meta снимка, sha256 его не покрывает: в systemctl идёт только имя юнита интерфейса
        if [[ ! "$u" =~ ^awg-[A-Za-z0-9@_.-]+\.service$ ]]; then continue; fi
        iface_own_unit "$u" || continue
        if [[ "$en" == "1" ]] && ! systemctl is-enabled --quiet "$u" 2>/dev/null; then
            systemctl enable "$u" >/dev/null 2>&1 || warn "юнит $u не включён в автозагрузку: systemctl enable $u"
        fi
        [[ "$ac" == "1" ]] || continue
        case "$started" in *" $u "*) continue ;; esac                              # запущен выше, после остановки
        # интерфейс юнита — только с конфигом в каталоге: о чужом в ядре не судим
        n="$(iface_of_unit "$u")"
        if [[ -n "$n" && ! -f "$dir/$n.conf" ]]; then n=""; fi
        if ! systemctl is-active --quiet "$u" 2>/dev/null; then
            # уже запускается — не ждём (срок запуска службы хоста) и не запускаем: его запуск идёт без нас
            if [[ "${IN_CORE_START:-0}" == "1" ]]; then
                iface_unit_life "$u"
                case "$IFACE_LIFE" in activating|queued) log "юнит $u уже запускается — возврат его не ждёт"; continue ;; esac
            fi
            r=0; iface_unit_run start "$u" || r=$?
            started="$started$u "                   # отказ — тоже: второй попытки и второй строки не будет
            if [[ "$r" -eq 1 ]]; then warn "юнит $u не запустился — journalctl -u $u -e -o short-iso"; continue; fi
            if [[ "$r" -eq 0 ]]; then
                log "юнит $u запущен: $when он работал"
                iface_up_check "$u" "$n"
            fi
        elif [[ -n "$n" ]] && ! ip link show "$n" >/dev/null 2>&1 && iface_was_up "$n" "$en"; then
            # «active» без интерфейса: опущен мимо юнита — запуск не поднимет, только перезапуск
            r=0; iface_unit_run restart "$u" || r=$?
            if [[ "$r" -eq 1 ]]; then
                warn "юнит $u не перезапустился — интерфейса $n в ядре нет: journalctl -u $u -e -o short-iso"
                continue
            fi
            started="$started$u "
            if [[ "$r" -eq 0 ]]; then
                log "юнит $u перезапущен: $when он работал, а интерфейса $n в ядре нет"
                iface_up_check "$u" "$n"
            fi
        fi
    done < "$PREV_DATA/meta"
    IFACE_STARTED="$started"                       # перевыставлению обвязки после (prev_host_apply): уже запущенные
    if [[ -z "$changed" ]]; then return 0; fi
    printf '%s\n' "$changed" | while read -r n how; do
        if [[ -z "$n" ]]; then continue; fi
        # линк обвязки шлюза ведёт только iface_fixed_halt: её перезапуск поднятый линк к вернувшемуся конфигу не
        # приводит, а из запуска службы хоста её прогон не ждётся; отказ остановки уже назван с командой. Остаётся
        # прежнее слово о поднятом линке юнита, которого остановка не тронула: он не работал и не работает
        iface_fixed_unit "$n"
        if [[ -n "$IFACE_FIXED_U" ]]; then
            case "$idle" in *" $IFACE_FIXED_U "*) if ip link show "$n" >/dev/null 2>&1; then iface_ownerless_warn "$n"; fi ;; esac
            continue
        fi
        up=0; if ip link show "$n" >/dev/null 2>&1; then up=1; fi
        # не поднят — конфиг возьмёт запуск юнита; кроме уже идущего: он мог прочесть прежний
        if [[ "$up" -eq 0 && "${IN_CORE_START:-0}" != "1" ]]; then continue; fi
        read -r owner boot <<< "$(iface_unit_of "$n")"
        case "$started" in *" $owner "*) continue ;; esac                          # только что запущен уже с вернувшимся конфигом
        case "$boot" in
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
            iface_ownerless_warn "$n"
        elif systemctl restart "$owner" >/dev/null 2>&1; then
            log "интерфейс $n приведён к вернувшемуся конфигу перезапуском $owner"
        else
            warn "юнит $owner не перезапустился — интерфейс $n работает на прежних значениях: journalctl -u $owner -e -o short-iso"
        fi
    done
    return 0
}
