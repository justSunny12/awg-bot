# install/lib/prevhost.sh — часть awg-bot.sh: то, что возврат на прежнюю версию
# приводит в соответствие с возвращёнными базой и настройками, кроме них самих.
#
# Не запускается сам: awg-bot.sh читает его при разборе вслед за rollback.sh;
# зовут его функции снимка и возврата (prev_data_copy, prev_data_stage, prev_data_put) —
# значит, всё здесь работает и в `awg-bot rollback`, и в возврате сторожем
# обновления, и в откате набора, и в ловушке второй половины обновления.
#
# База и настройки «на момент обновления» знают пиров, линки и порты того
# времени. Без остального хоста в том же виде прежняя версия после возврата
# удалила бы устройства, заведённые позже («неизвестный пир» — в карантин,
# «пропавший» — прочь из базы), приняла бы сессии шлюзов на ключах, которых у
# шлюзов уже нет, и построила бы фильтр SSH-доступа по порту, который sshd
# больше не слушает. Поэтому:
#
#   конфиги AWG     каталог конфигов (AWG_CORE_AWG_DIR в core.env, обеим ролям:
#                   у шлюза в нём аплинк и линк) целиком и выданные стороны линков шлюзов
#                   на сервере ($GW_SIDES_DIR/gw-*.conf*) — в снимке; возврат
#                   кладёт их на место, лишнее убирает.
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
#   порт sshd       на сервере: sshd откат не трогает, а в возвращённые
#                   настройки (network.ssh_port в agent/network.yaml) пишется порт, который sshd
#                   слушает по факту (портов несколько и настроенного среди
#                   них нет — наименьший, строка называет все), — модулем
#                   файлов настроек агента возвращённого кода.
#                   Шлюз следует за фактическим портом сам.
#
# Файлы настроек хоста, которыми владеет продукт, — соседняя часть prevetc.sh.
#
# В meta снимка: AWGDIR=<каталог конфигов AWG>, GWSIDES=1 (стороны шлюзов сняты),
# по строке «UNIT=<юнит> <включён 0|1> <активен 0|1>» на каждый включённый или
# активный юнит, IFUPS=1 (ядро спрошено) и по строке «IFUP=<имя>» на каждый
# интерфейс каталога, стоявший в ядре. AWGDIR несёт каждый снимок (нет — снимок
# не принимается, prev_data_verify). Снимок без IFUPS (на хосте не было ip) — без
# снятия интерфейсов по ядру, а
# юнит, работавший без интерфейса, перезапускается, только если он был включён
# (отслуживший интерфейс снят с автозагрузки — поднимать его нельзя).

IFACE_FIXED_UNITS="awg-link-gw.service"   # юнит линка с именем интерфейса внутри

prev_code_py() {  # prev_code_py АРГУМЕНТЫ… — Python окружения установки над её кодом, с путями этой установки
    ( cd "$INSTALL_DIR" \
        && export AWG_BOT_ETC_DIR="$ETC_DIR" AWG_BOT_DATA_DIR="$DATA_DIR" \
        && ./venv/bin/python "$@" )
}
prev_code_py_agent() {  # prev_code_py_agent АРГУМЕНТЫ… — то же от пользователя агента (его нет — от root) с пределом времени
    # Настройки и база — агента: запись root (временный файл и переименование) оставила бы файл root 0600,
    # и агент его больше не прочёл бы; открытие root'ом пошло бы по ссылке на месте файла и повисло бы на FIFO
    ( cd "$INSTALL_DIR" \
        && export AWG_BOT_ETC_DIR="$ETC_DIR" AWG_BOT_DATA_DIR="$DATA_DIR" \
        && part_run "$(part_owner "$DATA_DIR/bot.db")" timeout 30 ./venv/bin/python "$@" )
}

# ── каталог конфигов AWG ─────────────────────────────────────────────────────
prev_data_dir_ok() {  # prev_data_dir_ok КАТАЛОГ — 0: путь по форме и не каталог самой системы
    # В каталог от root кладутся файлы и из него убирается лишнее: путь не по
    # форме или в каталог системы — не каталог конфигов, что бы ни говорили настройки
    [[ "$1" =~ ^(/[A-Za-z0-9._+@-]+)+$ && ! "$1" =~ (^|/)\.\.?(/|$) ]] || return 1
    case "$1" in
        /etc/amnezia/*|/etc/wireguard|/etc/wireguard/*) ;;
        /etc/*|/usr/*|/bin/*|/sbin/*|/lib*|/boot/*|/proc/*|/sys/*|/dev/*|/root|/root/*|/etc|/usr|/bin|/sbin|/boot|/proc|/sys|/dev)
            return 1 ;;
    esac
    return 0
}

prev_data_awg_dir() {  # каталог конфигов AWG этой установки → stdout; 1 — в настройках он не по форме
    local d
    # обеим ролям — каталог службы хоста: у шлюза она держит в нём линк и аплинк
    d="$(core_get AWG_CORE_AWG_DIR)" || d=""
    d="${d:-$AWG_CONF_DEFAULT}"
    prev_data_dir_ok "$d" || return 1
    printf '%s' "$d"
}

# ── юниты приложения рядом с прежним кодом ───────────────────────────────────
# Снимок данных бывает только при переходе через версию совместимости и шаге
# схемы базы, а юниты приложения (prev_data_units) новая версия переписывает
# при любом обновлении. Поэтому вторая половина каждого обновления кладёт их
# копию в каталог прежнего кода ($PREV_UNITS): копия едет вместе с ним (.prev-code → .hold-code → code/
# снимка), и откат кода без снимка возвращает её. Юнита, которого в копии нет,
# у прежней версии не было: с автозагрузки и прочь, как при возврате снимка.
# Каталога нет (код отодвигал скрипт без этого правила) — юниты не трогаются.
PREV_UNITS=".prev-units"
UNITS_CHANGED=0
# 1 — возврат идёт из запуска службы хоста (ExecStartPre: сторож на старте, отметка второй половины).
# Юнит, которого у прежней версии не было, только снимается с автозагрузки: сам он сейчас может исполнять
# ExecStartPre, и удалённый из-под него файл systemd помнил бы как «not-found failed»; запуск без своего
# кода выходит сам (код 78). Юнит интерфейса, который уже запускается, не ждётся (iface_unit_boot).
PREV_FROM_START=0

prev_units_put() {  # prev_units_put КАТАЛОГ — юниты приложения из КАТАЛОГА на место (которого там нет — с автозагрузки и прочь); UNITS_CHANGED=1 — что-то сменилось; 1 — легло не всё
    local u name rc=0
    UNITS_CHANGED=0
    for u in $(prev_data_units); do
        name="$(basename "$u")"
        if [[ -f "$1/$name" ]]; then
            if ! cmp -s "$1/$name" "$u"; then UNITS_CHANGED=1; fi
            cp -a "$1/$name" "$u" || rc=1
        elif [[ -f "$u" ]]; then
            # у прежней версии такого юнита не было: с автозагрузки и прочь —
            # иначе он поднимался бы при загрузке над кодом, который его не знает
            UNITS_CHANGED=1
            systemctl disable "$name" 2>/dev/null || true
            if [[ "${PREV_FROM_START:-0}" == "1" ]]; then
                log "юнит $name снят с автозагрузки — у прежней версии его нет (файл оставлен: возврат идёт из запуска службы)"
            else
                rm -f "$u"
            fi
        fi
    done
    return "$rc"
}

prev_units_save() {  # prev_units_save КАТАЛОГ_КОДА — копия юнитов приложения в каталог прежнего кода; не легла — откат юнитов не тронет
    local code="$1" stage
    [[ -n "$code" && -d "$code" ]] || return 0
    stage="$code/$PREV_UNITS.part"
    rm -rf "$stage" "${code:?}/$PREV_UNITS"
    # частичная копия хуже никакой: юнит, не успевший лечь, откат счёл бы лишним
    # и снял с автозагрузки — поэтому копия ложится целиком переименованием
    if ( umask 077
         mkdir -p "$stage" || exit 1
         for u in $(prev_data_units); do
             if [[ -f "$u" ]]; then cp -a "$u" "$stage/" || exit 1; fi
         done ) && mv "$stage" "$code/$PREV_UNITS"; then
        return 0
    fi
    rm -rf "$stage" "${code:?}/$PREV_UNITS"
    warn "юниты прежней версии не сохранены рядом с её кодом — откат без снимка данных их не вернёт"
    return 0
}

prev_units_restore() {  # prev_units_restore КАТАЛОГ_КОДА [nounits] — юниты из копии в КАТАЛОГЕ_КОДА (restore_prev_code зовёт с каталогом установки, куда копия переехала с кодом); копия — прочь в любом случае
    local dir="$1/$PREV_UNITS"
    [[ -d "$dir" ]] || return 0
    if [[ "${2:-}" != "nounits" ]]; then
        prev_units_put "$dir" || warn "юниты прежней версии вернулись не все — проверь $(dirname "$UNIT_PATH")"
        if [[ "$UNITS_CHANGED" -eq 1 ]]; then systemctl daemon-reload 2>/dev/null || true; fi
    fi
    # копия — не код: в каталоге установки она не остаётся
    rm -rf "$dir"
    return 0
}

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

# ── порт sshd на сервере ─────────────────────────────────────────────────────
sshd_socket_ports() {  # вывод `ss -Hltnp` со stdin → порты сокетов, которые держит настоящий sshd, по строке
    # Имя процесса выставляет кто угодно, исполняемый файл — нет: сокет считается
    # сокетом sshd по /proc/<pid>/exe, как у службы хоста
    local line pid exe
    while IFS= read -r line; do
        if [[ "$line" != *'"sshd",pid='* ]]; then continue; fi
        pid="$(printf '%s' "$line" | sed -nE 's/.*\("sshd",pid=([0-9]+).*/\1/p')"
        exe="$(readlink "$PROC_DIR/$pid/exe" 2>/dev/null || true)"; exe="${exe% (deleted)}"
        if [[ "${exe##*/}" != "sshd" ]]; then continue; fi
        printf '%s\n' "$line" | awk '{ n = split($4, a, ":"); print a[n] }'
    done
}

sshd_ports_fact() {  # порты, которые sshd слушает по факту, по строке; 1 — не узнать
    # Порты — объединением: сокеты настоящего sshd (ss) и, если ssh.socket запущен или включён, порты
    # самого юнита сокета (строки `[::]:22 (Stream)`, `0.0.0.0:2222 (Stream)`) — их держит systemd, а
    # не sshd. `sshd -T` — только запасным, когда юнит сокета портов не назвал: пока ssh.service не
    # запущен, каталога /run/sshd нет, и на Ubuntu 24.04 `sshd -T` падает
    local out ports sock=""
    command -v ss >/dev/null 2>&1 || return 1
    out="$(ss -Hltnp 2>/dev/null)" || return 1
    ports="$(printf '%s\n' "$out" | sshd_socket_ports | { grep -E '^[0-9]{1,5}$' || true; } | sort -un)" || ports=""
    if systemctl is-active --quiet ssh.socket 2>/dev/null || systemctl is-enabled --quiet ssh.socket 2>/dev/null; then
        sock="$( { systemctl show -p Listen --value ssh.socket 2>/dev/null || true; } \
            | awk '$2 == "(Stream)" { n = split($1, a, ":"); print a[n] }' \
            | { grep -E '^[0-9]{1,5}$' || true; } | sort -un)" || sock=""
        if [[ -z "$sock" ]]; then
            sock="$( { sshd -T 2>/dev/null || true; } | awk '$1 == "port" && $2 ~ /^[0-9]+$/ { print $2 }' | sort -un)" || sock=""
        fi
    fi
    ports="$(printf '%s\n%s\n' "$ports" "$sock" | { grep -E '^[0-9]{1,5}$' || true; } | sort -un)" || ports=""
    [[ -n "$ports" ]] || return 1
    printf '%s\n' "$ports"
}

prev_data_sshd_port() {  # после возврата данных: порт sshd в возвращённых настройках сервера — по факту; отказ — предупреждение
    # Порт сменили после обновления: в настройках на момент снимка он прежний,
    # и прежняя версия построила бы фильтр SSH-доступа по нему — вход закрыт.
    if is_gateway_role || [[ ! -f "$AGENT_CONF/network.yaml" ]]; then return 0; fi
    local want ports fact
    # чтение и запись — модулем файлов настроек агента возвращённого кода по объявлению порта:
    # путь ключа в файле и форму значения знает он, а не этот скрипт
    want="$(prev_code_py_agent -c 'import sys
from awgbot.agent.firewall.model import SSH_PORT
from awgbot.agent.kernel.conf import Files
files = Files(sys.argv[1])
files.declare((SSH_PORT,))
print(files.files().get(SSH_PORT.file, {}).get(SSH_PORT.key, ""))' "$ETC_DIR" 2>/dev/null)" || want=""
    want="${want%%$'\n'*}"
    [[ "$want" =~ ^[0-9]{1,5}$ ]] || want=22
    if ! ports="$(sshd_ports_fact)"; then
        warn "порт sshd по факту не узнан — в возвращённых настройках остался порт $want: сверь его с sshd, прежде чем включать фильтр SSH-доступа"
        return 0
    fi
    # без конвейеров в grep -q и head: под pipefail их ранний выход роняет писателя
    if grep -qx "$want" <<< "$ports"; then return 0; fi
    fact="${ports%%$'\n'*}"
    # Портов несколько — пишется наименьший, а строка называет все: выбор сделан
    # за человека, и он должен видеть, из чего (22 рядом с портом администратора)
    local all="" p
    while IFS= read -r p; do
        if [[ -n "$p" ]]; then all="${all:+$all, }$p"; fi
    done <<< "$ports"
    # запись — тем же модулем: файл остаётся таким, каким его пишет он сам (комментарии и порядок целы)
    if prev_code_py_agent -c 'import sys
from awgbot.agent.firewall.model import SSH_PORT
from awgbot.agent.kernel.conf import Files
Files(sys.argv[1]).put(SSH_PORT, int(sys.argv[2]))' "$ETC_DIR" "$fact" >/dev/null 2>&1; then
        if [[ "$all" == "$fact" ]]; then
            warn "порт sshd после обновления сменили: в возвращённые настройки записан порт $fact, который sshd слушает по факту (на момент снимка был $want)"
        else
            warn "порт sshd после обновления сменили: в возвращённые настройки записан порт $fact — наименьший из портов, которые sshd слушает по факту ($all); на момент снимка был $want"
        fi
    elif [[ "$all" == "$fact" ]]; then
        warn "sshd слушает порт $fact, а в возвращённых настройках — $want, и записать новый не удалось: исправь network.ssh_port в $AGENT_CONF/network.yaml, иначе фильтр SSH-доступа закроет вход"
    else
        warn "sshd слушает порты $all, а в возвращённых настройках — $want, и записать порт $fact не удалось: исправь network.ssh_port в $AGENT_CONF/network.yaml, иначе фильтр SSH-доступа закроет вход"
    fi
    return 0
}

