# install/lib/prevreturn.sh — часть awg-bot.sh: журнал возврата на прежнюю
# версию и его исполнитель.
#
# Не запускается сам: awg-bot.sh читает его при разборе вслед за prevlink.sh.
#
# Возврат (сторож, отметка второй половины, откат набора, ловушка второй половины,
# `awg-bot rollback`) после подмены кода необратим: прежний код уже на месте, данные
# новой версии ещё лежат. Оборванный здесь (обрыв питания, kill -9) он оставлял прежний
# код над наполовину возвращёнными данными, а по состоянию на диске не понять, чем
# возврат был: что знала база об обновлении, какие конфиги AWG вернулись другими,
# какие юниты обвязки он остановил. Поэтому до подмены кода путь пишет намерение —
# журнал $PREV_RETURN, — и первый проход, и доводку исполняет один код
# (prev_return_run): каждый шаг — если его строки в журнале нет; раскладка данных в
# доводке — заново из снимка (он во время замены не трогается). Журнал снимается
# последним действием возврата — после сброса на диск и снятия снимка.
#
# Исполнитель — копия работающего скрипта с частями install/lib в $PREV_RETURN_RUN,
# она ложится раньше журнала (prev_return_exec_put). Пока журнал лежит, любую команду
# исполняет она (блок передачи в awg-bot.sh — до чтения частей): посреди подмены кода
# по пути юнита лежит скрипт одной из двух версий, а частей рядом может не быть. Так
# доводит версия, начавшая возврат, — и на сервере, и на шлюзе. Каталог исполнителя
# убирает снятие журнала; снятие самим исполнителем каталог оставляет — он ещё читает
# свои файлы (хвост uninstall, следующий журнал). Такой каталог без журнала ничего не
# значит (блок передачи требует журнал) и уходит концом запуска службы хоста при
# свободном замке установки (prev_return_run_sweep); после команды, исполненной
# исполнителем, — следующим запуском.
#
# Журнал (0600; шапка — целиком временным файлом и переименованием, шаги — дозаписью):
#   WHO=rollback|guard|post|revert|rescue|update   VERSION= (с какой)   PREV= (на какую)
#   CODE= (только $INSTALL_DIR/.prev-code | .hold-code | $PREV_DATA/code)
#   ENV= (прежнее окружение по venv_path_ok | пусто)   DATA=0|1   HOW=|none|pending|carry
#   MIN= (только guard — окно для метки отката)   carry <JSON> (только revert)
#   gwcmd <JSON> (только revert на шлюзе — команда сервера для возвращённой базы, prevupd.sh)
#   link <JSON> (DATA=1 — связь со шлюзами для возвращённой базы, prevlink.sh)
#   step moved (только update) | step out | step code | step told | step data ok|partial
#   changed <имя> peers|full     halted <юнит>:<down|none|kept>
#   host <ключ> (раздел файлов настроек хоста вернётся другим — prevetc.sh, до замены файлов)
# Файл root, но sha256 снимка его не покрывает: шапка не по форме — строка и журнал
# прочь, ничего не тронуто; незнакомая или оборванная строка шага пропускается.
#
# Вид update — план первой половины обновления (cmd_update): ложится до останова частей,
# снимается, когда новый код и отметка второй половины на диске. Возврат по нему — только назад:
# CODE — только .prev-code, ENV пусто, DATA=0, HOW пусто (иное — не по форме). Строка
# `step moved` делит окно: её нет — перенос прежнего в .prev-code не дошёл до конца, и
# перенесённое возвращается на место (prev_return_unmove); есть — прежний код в .prev-code цел, и
# новый, возможно легший половиной, сменяется им (restore_prev_code). Окружение, данные, удержание
# набора, сторож и снимок вид update не трогает: первая половина их не меняла; окружение, которое она
# собрала рядом для новой версии (запись .venvs/.ahead, updenv.sh), уходит — как и у возвратов post и rescue.
#
# План вида update снимается, только когда прежний код встал. Не встал (переименование отказало: диск
# перестал писаться, отвалился) — журнал и исполнитель остаются: на месте не целая версия, и вернуть её
# без архива и проверок подписи умеет только возврат по плану. Шаги возврата повторяемы (строка шага — после
# шага целиком), и каждый запуск службы хоста и каждая дверь (update, rollback, reconfigure, откат набора)
# повторяют возврат; не вышло — над этим кодом не запускается ничего: дверь отказывает, запуск службы хоста
# снимает сам себя и запуск агента и бота (prev_return_hold_start). Отдельной отметки «смесь версий» нет:
# лежит план — значит, на месте не целая версия. Снимает его ещё установщик поставки, раскладывая целый код.

PREV_RETURN_DROP="$INSTALL_DIR/.drop-code"       # нынешний код на время подмены — до шага «конец»
PR_KEEP_SIGNALS=0     # 1 — сигналы после снятия журнала остаются мимо: их вернёт ручная команда (rollback)
PR_SETTLED=0          # 1 — доводка прошла по журналу этой установки (prev_return_settle)
PR_LEFT=0             # 1 — план обновления оставлен: прежний код не встал (prev_return_run)
PR_ON=0; PR_RC=0; PR_FIRST=0; PR_WHO=""; PR_VERSION=""; PR_PREV=""; PR_CODE=""; PR_ENV=""; PR_DATA=0; PR_HOW=""; PR_MIN=""

prev_code_whole() {  # prev_code_whole КАТАЛОГ — 0: прежний код цел; нет — строка, 1
    # текущий код снимается только под полный прежний: иначе хост остался бы без кода
    [[ -s "$1/awg-bot.sh" && -f "$1/awgbot/__main__.py" ]] && return 0
    warn "прежний код в $1 неполон — текущий оставлен на месте"
    return 1
}

prev_return_has() {  # prev_return_has СТРОКА — 0: строка шага уже в журнале этого возврата
    [[ "${PR_ON:-0}" == "1" ]] && grep -qxF -- "$*" "$PREV_RETURN" 2>/dev/null
}
prev_return_step() {  # prev_return_step СЛОВО… — строка шага в журнал и на диск; журнала нет — ничего; 1 — строка не легла
    [[ "${PR_ON:-0}" == "1" ]] || return 0
    printf '%s\n' "$*" >> "$PREV_RETURN" 2>/dev/null || return 1
    restore_sync -- "$PREV_RETURN"
    return 0
}
prev_return_note() {  # prev_return_note СТРОКА — как prev_return_step, но одна такая строка на журнал
    prev_return_has "$*" || prev_return_step "$@" || true
}
prev_return_lines() {  # prev_return_lines СЛОВО → значения строк «СЛОВО …» журнала, по строке
    [[ "$PR_ON" == "1" && -f "$PREV_RETURN" ]] || return 0
    sed -nE "s/^$1 (.+)$/\1/p" "$PREV_RETURN" 2>/dev/null || true
}

prev_return_env() {  # прежнее окружение из .venvs/.prev — только по форме (иначе пусто: venv_rollback скажет сам)
    local e; e="$(cat "$INSTALL_DIR/.venvs/.prev" 2>/dev/null)" || e=""
    e="${e%%$'\n'*}"
    if [[ -n "$e" ]] && venv_path_ok "$e"; then printf '%s' "$e"; fi
}

prev_return_exec_put() {  # исполнитель рядом с журналом — раньше журнала; 0 — лежит (или этот процесс он и есть); 1 — не лёг
    # Временным каталогом, сброс на диск, переименование, сброс: лежит журнал — рядом лежит целый исполнитель
    [[ "${PR_SELF_RUN:-0}" == "1" ]] && return 0             # свой каталог исполнитель не трогает: он из него читает
    local part="$PREV_RETURN_RUN.part"
    rm -rf "$PREV_RETURN_RUN" "$part" 2>/dev/null || true
    if ( umask 077; mkdir -p "$UPDATE_ROOT_DIR" && mkdir "$part" && engine_copy "$part" \
           && chmod 0600 "$part/awg-bot.sh" "$part"/install/lib/*.sh ) 2>/dev/null \
       && restore_sync -- "$part/awg-bot.sh" "$part"/install/lib/*.sh && mv -f "$part" "$PREV_RETURN_RUN" 2>/dev/null; then
        restore_sync -f "$UPDATE_ROOT_DIR"           # переименование — одной ФС: полный sync ждал бы чужих дисков
        return 0
    fi
    rm -rf "$part" 2>/dev/null || true
    return 1
}

prev_return_set() {  # prev_return_set WHO VERSION PREV CODE ENV DATA HOW [MIN] → PR_*
    PR_WHO="$1"; PR_VERSION="$2"; PR_PREV="$3"; PR_CODE="$4"; PR_ENV="$5"; PR_DATA="$6"; PR_HOW="$7"; PR_MIN="${8:-}"
}

prev_return_head_put() {  # prev_return_head_put WHO VERSION PREV CODE ENV DATA HOW [MIN] — шапка журнала; 0 — лежит (PR_ON=1); 1 — нет (PR_ON=0)
    prev_return_set "$@"
    local env="$PR_ENV" tmp="$PREV_RETURN.part"
    if [[ -n "$env" ]] && ! venv_path_ok "$env"; then env=""; fi     # путь не по форме доводке не нужен: ссылку venv он не тронет
    PR_ON=0
    ( umask 077; mkdir -p "$UPDATE_ROOT_DIR" ) 2>/dev/null || true
    if ( umask 077
         { printf 'WHO=%s\nVERSION=%s\nPREV=%s\nCODE=%s\nENV=%s\nDATA=%s\nHOW=%s\n' "$PR_WHO" "$PR_VERSION" "$PR_PREV" \
               "$PR_CODE" "$env" "$PR_DATA" "$PR_HOW"
           if [[ -n "$PR_MIN" ]]; then printf 'MIN=%s\n' "$PR_MIN"; fi
           if [[ "$PR_WHO" == "revert" && -n "${PD_CARRY:-}" ]]; then printf 'carry %s\n' "$PD_CARRY"; fi
           if [[ "$PR_WHO" == "revert" && -n "${PD_GWCMD:-}" ]]; then printf 'gwcmd %s\n' "$PD_GWCMD"; fi
           if [[ -n "$PD_LINK" ]]; then printf 'link %s\n' "$PD_LINK"; fi
         } > "$tmp" ) 2>/dev/null && restore_sync -- "$tmp" && mv -f "$tmp" "$PREV_RETURN" 2>/dev/null; then
        restore_sync -f "$UPDATE_ROOT_DIR"
        PR_ON=1
        return 0
    fi
    rm -f "$tmp"
    return 1
}

prev_return_begin() {  # prev_return_begin WHO VERSION PREV CODE ENV DATA HOW [MIN] — до подмены кода: исполнитель, журнал, сигналы — мимо
    prev_return_set "$@"
    PR_FIRST=1; PR_ON=0
    # связь со шлюзами — нынешним кодом, пока он на месте (возврат без данных её не трогает)
    if [[ "$PR_DATA" == "1" ]]; then prev_link_take; else PD_LINK=""; fi
    # исполнитель — до отвода сигналов: прерванная на копии команда ничего не начала
    local exec_ok=0
    if prev_return_exec_put; then exec_ok=1; fi
    # точка невозврата: прервать возврат дальше нечем, кроме kill -9 — его доведёт журнал
    trap '' INT TERM HUP PIPE
    if [[ "$exec_ok" == "1" ]] && prev_return_head_put "$@"; then
        PR_FIRST=1
        return 0
    fi
    # исполнитель без журнала ничего не значит — прочь (свой каталог исполнитель не трогает)
    if [[ "${PR_SELF_RUN:-0}" != "1" ]]; then rm -rf "$PREV_RETURN_RUN" "$PREV_RETURN_RUN.part" 2>/dev/null || true; fi
    warn "журнал возврата не записан ($PREV_RETURN) — возврат, оборванный посреди, не доведётся сам"
    return 0
}

prev_return_load() {  # журнал → PR_*; 1 — шапка не по форме или журнал не этой установки
    local key val seen=" " cur drop code k
    PR_WHO=""; PR_VERSION=""; PR_PREV=""; PR_CODE=""; PR_ENV=""; PR_DATA=""; PR_HOW=""; PR_MIN=""; PD_CARRY=""; PD_GWCMD=""; PD_LINK=""
    while IFS= read -r val; do
        case "$val" in
            [A-Z]*=*) ;;
            carry\ \{*) PD_CARRY="${val#carry }"; continue ;;
            gwcmd\ \{*) PD_GWCMD="${val#gwcmd }"; continue ;;
            link\ \{*) PD_LINK="${val#link }"; continue ;;
            *) continue ;;
        esac
        key="${val%%=*}"; val="${val#*=}"
        case "$seen" in *" $key "*) return 1 ;; esac                                   # ключ дважды — не по форме
        seen="$seen$key "
        case "$key" in
            WHO) PR_WHO="$val" ;; VERSION) PR_VERSION="$val" ;; PREV) PR_PREV="$val" ;; CODE) PR_CODE="$val" ;;
            ENV) PR_ENV="$val" ;; DATA) PR_DATA="$val" ;; HOW) PR_HOW="$val" ;; MIN) PR_MIN="$val" ;;
            # Ключ, которого эта версия не знает, — мимо: доводит версия, начавшая возврат (её
            # исполнитель рядом с журналом), а журнал без исполнителя доводит код на месте —
            # прежняя версия, по тому, что знает
            *) ;;
        esac
    done < "$PREV_RETURN"
    for k in WHO VERSION PREV CODE ENV DATA HOW; do
        case "$seen" in *" $k "*) ;; *) return 1 ;; esac
    done
    case "$PR_WHO" in rollback|guard|post|revert|rescue|update) ;; *) return 1 ;; esac
    [[ "$PR_VERSION" =~ ^[0-9]+(\.[0-9]+){2,3}$ && "$PR_PREV" =~ ^[0-9]+(\.[0-9]+){2,3}$ ]] || return 1
    case "$PR_CODE" in "$INSTALL_DIR/.prev-code"|"$INSTALL_DIR/.hold-code"|"$PREV_DATA/code") ;; *) return 1 ;; esac
    [[ -z "$PR_ENV" ]] || venv_path_ok "$PR_ENV" || return 1
    [[ "$PR_DATA" == "0" || "$PR_DATA" == "1" ]] || return 1
    case "$PR_HOW" in ""|none|pending|carry) ;; *) return 1 ;; esac
    if [[ "$PR_WHO" == "guard" ]]; then [[ "$PR_MIN" =~ ^[0-9]{1,6}$ ]] || return 1; else [[ -z "$PR_MIN" ]] || return 1; fi
    # план обновления — только назад к коду в .prev-code: ни окружения, ни данных он не знает
    if [[ "$PR_WHO" == "update" ]]; then
        [[ "$PR_CODE" == "$INSTALL_DIR/.prev-code" && -z "$PR_ENV" && "$PR_DATA" == "0" && -z "$PR_HOW" ]] || return 1
    fi
    [[ "$PR_WHO" == "revert" ]] || { PD_CARRY=""; PD_GWCMD=""; }
    [[ "$PR_DATA" == "1" ]] || PD_LINK=""
    # этой установки: подмена ещё не начиналась, идёт (нынешний код — в .drop-code) или прошла
    cur="$(tree_version "$INSTALL_DIR")"; drop="$(tree_version "$PREV_RETURN_DROP")"; code="$(tree_version "$PR_CODE")"
    [[ "$cur" == "$PR_VERSION" || "$cur" == "$PR_PREV" || "$drop" == "$PR_VERSION" || "$code" == "$PR_PREV" ]]
}

prev_return_run() {  # по журналу (PR_*) → PR_RC: 0 — возвращено целиком; 1 — данные легли не все; 2 — журнал не этой установки
    # Ответ — в PR_RC, сам вызов кончается нулём: `rollback` зовёт исполнитель без `||`, и отказ простой
    # команды посреди роняет его в ловушку, которая доводит возврат по журналу; исход «легли не все» ронять не должен
    local data="" units="" back=0
    PR_RC=0; PR_LEFT=0
    # 1. код — шагами out и code в самой restore_prev_code; план обновления без строки step moved —
    # перенос прежнего обратно (нового на месте ещё нет)
    if [[ "$PR_DATA" == "1" ]]; then units="nounits"; fi          # юниты вернёт снимок (prev_data_put ниже)
    if [[ "$PR_WHO" == "update" ]] && ! prev_return_has "step moved"; then
        prev_return_unmove "$PR_CODE" && back=1
    elif restore_prev_code "$PR_CODE" "$units"; then
        back=1
    fi
    if [[ "$back" != "1" || "$(tree_version "$INSTALL_DIR")" != "$PR_PREV" ]]; then
        PR_RC=2
        if [[ "$PR_WHO" == "update" && "$back" != "1" ]]; then
            # План остаётся с исполнителем: на месте не целая версия, а вернуть прежнюю умеет только он.
            # Что не встало — строкой выше (restore_prev_code, prev_return_unmove). Части стоят (их остановил
            # путь, начавший возврат) — признак на диске: после удачного повтора их поднимет и ручной запуск
            # службы хоста (parts_resume), не только загрузка
            PR_LEFT=1
            ( umask 077; : > "$PARTS_PAUSE_FILE" ) 2>/dev/null || true
            warn "прежний код v$PR_PREV не встал — план возврата оставлен ($PREV_RETURN), возврат повторит запуск службы хоста" || true
            return 0
        fi
        if [[ "$PR_FIRST" == "1" ]]; then prev_return_halt; return 0; fi
        prev_return_gone
        if [[ "$back" != "1" && -d "$PR_CODE" ]]; then
            # перенос назад отказал посреди: остаток прежнего кода не убирается — он единственная копия
            warn "прежний код v$PR_PREV вернуть не удалось — журнал возврата убран, остаток прежнего — в $PR_CODE"
        else
            warn "журнал возврата не этой установки — убран, данные не тронуты"
        fi
        return 0
    fi
    # 2. прочие копии прежнего — источник перенесён
    case "$PR_WHO" in
        rollback|revert)
            rm -rf "$INSTALL_DIR/.prev-code" "$UPDATE_HOLD_CODE"
            rm -f "$UPDATE_HOLD_FILE"
            if [[ "$PR_WHO" == "rollback" ]]; then rm -f "$UPDATE_OK"; fi ;;
    esac
    # 3. окружение; первая половина обновления ссылку venv не меняла, а .venvs/.prev — запись прошлого
    # обновления (удержание набора, снимок): откат по ней увёл бы окружение на версию раньше прежней
    if [[ -n "$PR_ENV" ]]; then printf '%s\n' "$PR_ENV" > "$INSTALL_DIR/.venvs/.prev"; fi
    if [[ "$PR_WHO" != "update" ]] && [[ -n "$PR_ENV" || "$PR_WHO" != "rollback" ]]; then venv_rollback; fi
    # 4. метка отката — сразу за кодом: прежнему процессу она нужна, а до конца дело может не дойти. Окно,
    # за которое новая версия не вышла на связь, — в метке: своё умолчание вернувшийся код назвал бы вместо него
    if [[ "$PR_WHO" == "guard" ]] && ! prev_return_has "step told"; then
        agent_mark_put "$UPDATE_ROLLED" "$(printf '{"version": %s, "prev": %s, "at": %s, "minutes": %d}' \
            "$(json_str "$PR_VERSION")" "$(json_str "$PR_PREV")" "$(json_str "$(date -Iseconds)")" "$PR_MIN")"$'\n' || true
        prev_return_step step told || true
    fi
    # 5. данные — в доводке раскладки этого процесса нет: заново из снимка
    if [[ "$PR_DATA" == "1" ]]; then
        if prev_return_has "step data ok"; then data=ok
        elif prev_return_has "step data partial"; then data=partial
        else
            if [[ "${PD_STAGED:-0}" != "1" ]]; then
                if ! prev_data_verify; then
                    data=told; warn "возврат данных не доведён: снимок не сошёлся с записанным sha256 ($PD_BAD) — снимок оставлен в $PREV_DATA" || true
                elif ! prev_data_stage; then
                    data=told; warn "возврат данных не доведён: $(prev_data_stage_refused) — снимок оставлен в $PREV_DATA" || true
                fi
            fi
            if [[ -z "$data" ]]; then
                if prev_data_put "$PR_HOW"; then data=ok; else data=partial; fi
            fi
            prev_return_step step data "${data/told/partial}" || true
        fi
    fi
    # 6. конец: данные на диске раньше, чем уходит их единственная вторая копия; журнал — последним
    restore_sync
    # Закрытый терминал может отказать на printf даже при игнорируемом SIGPIPE.
    case "$data" in
        ok) log "данные и юниты v$PR_PREV возвращены из снимка" || true; prev_data_gone ;;
        partial) warn "данные из снимка легли не полностью — снимок оставлен в $PREV_DATA: проверь $ETC_DIR и $DATA_DIR" || true ;;
    esac
    # Новая версия работала или начинала работать: сделанное на ней осталось в ней. Обрыв первой половины до этого
    # не дошёл, а у ручного rollback потеря сделанного после — его смысл и сказана вопросом
    case "$PR_WHO" in
        guard|post|rescue|revert) warn "изменения, сделанные в процессе обновления, могли быть утеряны" || true ;;
    esac
    case "$PR_WHO" in
        rollback) rm -f "$UPDATE_GUARD" "$UPDATE_GUARD_SEEN" ;;      # сторож неподтверждённого обновления: решил откат
        guard) rm -f "$UPDATE_GUARD" "$UPDATE_GUARD_SEEN" "$UPDATE_OK" ;;
        post|update) rm -f "$UPDATE_POST"; prev_return_running_drop ;;    # update: отметка второй половины, если звенья перекрылись
        revert) rm -f "$UPDATE_HOLD_FILE" "$UPDATE_GUARD" "$UPDATE_GUARD_SEEN" "$UPDATE_OK" ;;
        rescue)
            update_guard_disarm                    # сторож прогона, если успел встать: откат уже здесь
            rm -f "$UPDATE_POST"; prev_return_running_drop
            update_work_drop                       # каталог службы хоста — прочь; архив человека остаётся
            # метка — до запуска частей: агент читает и снимает её на старте
            if [[ "$data" == "ok" ]]; then update_aborted_mark reverted_with_data; else update_aborted_mark reverted; fi ;;
    esac
    rm -rf "$PREV_RETURN_DROP" "$PR_CODE"
    # окружение новой версии — прочь; из запуска службы хоста и в ловушке второй половины — потом (следующая уборка),
    # кроме собранного первой половиной и не взятого второй: его каталог назван записью, и он не нужен никому
    case "$PR_WHO" in rollback|revert|guard) [[ "${IN_CORE_START:-0}" == "1" ]] || venv_prune ;; esac
    case "$PR_WHO" in update|post|rescue) [[ ! -f "$INSTALL_DIR/.venvs/.ahead" ]] || venv_ahead_drop ;; esac
    prev_return_gone
    if [[ "$data" == "partial" || "$data" == "told" ]]; then PR_RC=1; fi
    return 0
}

prev_return_unmove() {  # prev_return_unmove КАТАЛОГ — перенос первой половины обновления, не дошедший до конца, — обратно
    # Запись КАТАЛОГА, которой нет на месте, — переименованием назад; есть (скрипт не уходит — в
    # КАТАЛОГЕ его копия, возможно половиной) — запись КАТАЛОГА прочь. Повторяема; сам каталог убирает хвост.
    # 1 — в КАТАЛОГЕ что-то осталось (переименование назад отказало): хвост убрал бы единственную копию
    local f n
    while IFS= read -r -d '' f; do
        n="${f##*/}"
        if [[ -e "$INSTALL_DIR/$n" || -L "$INSTALL_DIR/$n" ]]; then
            rm -rf "${f:?}" 2>/dev/null || true
        else
            mv -f "$f" "$INSTALL_DIR/" 2>/dev/null || true
        fi
    done < <(find "$1" -mindepth 1 -maxdepth 1 -print0 2>/dev/null)
    [[ -n "$(ls -A "$1" 2>/dev/null)" ]] || return 0
    warn "перенесённое в $1 не возвращается на место целиком (остались: $(ls -A "$1" 2>/dev/null | tr '\n' ' ')) — его единственная копия остаётся там" || true
    return 1
}

prev_return_running_drop() {  # отметка работающего установщика — прочь, кроме отметки самой идущей команды, доводящей чужой возврат
    if [[ "$PR_FIRST" == "1" || "$(head -n1 "$UPDATE_RUNNING" 2>/dev/null)" != "$$" ]]; then rm -f "$UPDATE_RUNNING"; fi
}

prev_return_halt() {  # первый проход: прежний код не встал — конец пути без данных, как у отказа «прежний код неполон»
    # подмена остановлена до начала (строка — у restore_prev_code) или код на месте не той версии
    if [[ -e "$INSTALL_DIR/.drop-code" ]]; then
        warn "прежний код встал не целиком (версия на месте — $(tree_version "$INSTALL_DIR"), ждали $PR_PREV): проверь $INSTALL_DIR, нынешний код — в $INSTALL_DIR/.drop-code"
    fi
    prev_data_unstage
    case "$PR_WHO" in
        guard) rm -f "$UPDATE_GUARD" "$UPDATE_GUARD_SEEN" ;;
        post) rm -f "$UPDATE_POST" "$UPDATE_RUNNING" ;;
        update) rm -f "$UPDATE_POST" ;;                       # отметку установщика снимает ловушка первой половины
        rescue)
            update_guard_disarm
            rm -f "$UPDATE_RUNNING" "$UPDATE_POST"
            update_work_drop
            update_aborted_mark partial ;;
    esac
    prev_return_gone
}

prev_return_gone() {  # журнал прочь — последним действием возврата; за ним — исполнитель рядом
    rm -f "$PREV_RETURN" "$PREV_RETURN.part"
    # снятие журнала и уборка кода, ушедшего с места (каталог установки может лежать на другой ФС); данные
    # возврата сбросил полный sync конца возврата
    restore_sync -f "$UPDATE_ROOT_DIR" "$INSTALL_DIR"
    PR_ON=0
    # Исполнитель свой каталог не убирает: он ещё читает из него (хвост uninstall, следующий журнал) —
    # его уберёт конец запуска службы хоста (prev_return_run_sweep)
    if [[ "${PR_SELF_RUN:-0}" != "1" ]]; then rm -rf "$PREV_RETURN_RUN" "$PREV_RETURN_RUN.part" 2>/dev/null || true; fi
    # ручная команда (rollback) ещё запускает остановленные службы — сигналы ей вернёт она сама
    if [[ "${PR_KEEP_SIGNALS:-0}" != "1" ]]; then trap - INT TERM HUP PIPE; fi
}

prev_return_check() {  # журнал лежит и годен → PR_*, 0; не этой установки или не по форме — строка, журнал прочь, 1
    [[ -f "$PREV_RETURN" ]] || return 1
    trap '' INT TERM HUP PIPE
    PR_ON=1
    prev_return_load && return 0
    prev_return_gone
    warn "журнал возврата не этой установки или не по форме — убран, ничего не менялось"
    return 1
}

prev_return_settle() {  # журнал лежит — довести возврат, затем части вверх (из запуска службы хоста — не дожидаясь); нет — ничего
    # Зовут под замком установки: запуск службы хоста, ловушка `rollback` и первым делом команды, меняющие
    # код (update, rollback, reconfigure, uninstall, __update_revert, сторож по таймеру), — иначе они начали
    # бы своё поверх смеси версий. PR_SETTLED=1 — довели по журналу этой установки; чужой журнал — 0.
    # Каждая строка — в условии или с `|| true`: под `set -e` доводка не роняет того, кто её позвал
    PR_SETTLED=0
    prev_return_check || return 0
    # Сигналы мимо до запуска частей: прерванная после снятия журнала доводка оставила бы службы стоять.
    # Прежнее значение возвращается после запуска — ручная команда (rollback) держит его сама
    local keep="${PR_KEEP_SIGNALS:-0}"
    PR_KEEP_SIGNALS=1
    if [[ "$PR_WHO" == "update" ]]; then
        warn "обновление до v$PR_VERSION прервано — возвращаю v$PR_PREV" || true
    else
        warn "возврат на v$PR_PREV прерван — довожу" || true
    fi
    PD_STAGED=0; PR_FIRST=0
    # Из команды части могут работать (служба хоста поднялась на том, что было, или её запустил человек) —
    # код и данные меняются не под ними. Из запуска службы хоста их уже остановил или, при загрузке, оставил
    # в очереди за службой хоста prev_return_settle_start
    if [[ "${IN_CORE_START:-0}" != "1" ]]; then
        parts_stop || true
        core_stop || true
        parts_down || true
    fi
    prev_return_run || true
    if [[ "$PR_RC" -ne 2 ]]; then PR_SETTLED=1; fi
    # план остался — над этим кодом не запускается ничего: дверь откажет сама (prev_return_left_refuse),
    # запуск службы хоста снимет себя (prev_return_hold_start)
    if [[ "$PR_LEFT" == "1" ]]; then :
    elif [[ "${IN_CORE_START:-0}" == "1" ]]; then parts_resume || true; else parts_start || true; fi
    PR_KEEP_SIGNALS="$keep"
    if [[ "$keep" != "1" ]]; then trap - INT TERM HUP PIPE; fi
    return 0
}

prev_return_settle_start() {  # из запуска службы хоста (__update_guard --start): журнал есть — довести под замком установки; 1 — замок не взят
    [[ -f "$PREV_RETURN" ]] || return 0
    # держатель — сам прерванный путь в своей ловушке или короткая чужая команда. Не дождались — строка, и
    # этот запуск службы хоста идёт дальше, не дожидаясь (отказ проверки перед запуском старт не срывает):
    # доводит держатель замка или следующий запуск
    if ! update_lock -w 30; then
        warn "замок установки занят — прерванный возврат доведёт следующий запуск службы хоста"
        return 1
    fi
    prev_return_check || return 0                  # чужой журнал — ничего не трогая, и частей тоже
    IN_CORE_START=1
    parts_pause
    # прерванный путь части остановил (parts_stop или parts_pause) — после доводки они снова, не дожидаясь
    PARTS_PAUSED=1
    prev_return_settle
    if [[ "$PR_LEFT" == "1" ]]; then prev_return_hold_start; return 1; fi
    return 0
}

prev_return_hold_start() {  # из запуска службы хоста: план остался — этот запуск и запуск агента и бота прочь
    # Агент и бот — первыми, бот раньше агента и с ожиданием (parts_stop): при загрузке их стартовые задания
    # ждут службу хоста, останов службы хоста чужих заданий не снимает. Бот первым и потому, что его
    # стартовое задание ждёт только агента: снятое раньше задание агента отпустило бы бота на смеси версий.
    # С ожиданием — чтобы к постановке останова службы хоста части уже стояли и её задание исполнилось сразу.
    # Служба хоста — последней и заданием, не дожидаясь: этот процесс — её ExecStartPre, задание её останова
    # снимает его вместе с systemctl, который это задание поставил, и всё нужное делается до него; останов,
    # которого он ждал бы, ждал бы его конца. После останова Restart= не срабатывает — петли нет. Выйти сразу
    # нельзя: выход ExecStartPre systemd разбирает раньше очереди заданий, и служба хоста успела бы начать
    # ExecStart на смеси версий. Поэтому ждём, пока задание не снимет этот процесс сигналом (юнит ещё в
    # activating), — не дольше 30 с. Признак parts-paused лежит (prev_return_run): после удачного повтора
    # агента и бота поднимет и ручной запуск службы хоста
    local n=0
    warn "прежний код вернуть не удалось — службы не запускаю: устрани причину (строка выше), затем $CORE_START_WORDS"
    parts_stop
    systemctl stop --no-block "$CORE_SERVICE" 2>/dev/null || true
    while [[ "$n" -lt 30 && "$(systemctl show -p ActiveState --value "$CORE_SERVICE" 2>/dev/null)" == "activating" ]]; do
        sleep 1; n=$((n + 1))
    done
}

prev_return_left_refuse() {  # дверь: план обновления остался (прежний код не встал) — отказ словами
    [[ "${PR_LEFT:-0}" == "1" ]] || return 0
    die "прерванное обновление до v$PR_VERSION не вернуло v$PR_PREV — план возврата цел ($PREV_RETURN), службы стоят: устрани причину (строка выше) и повтори или запусти службу хоста ($CORE_START_WORDS)"
}

prev_return_status() {  # строки status: журнал лежит — о нём и что делать, 0 (строки агента не спрашивать); нет — 1
    # Только читает — ни замка, ни доводки: доводят запуск службы хоста и команды, меняющие код. Пока журнал
    # лежит, в каталоге установки может быть не целая версия: ни её номер, ни инструмент агента из неё не годятся
    [[ -f "$PREV_RETURN" ]] || return 1
    local tail="возврат доводит запуск службы хоста: $CORE_START_WORDS; не довёл — причина в journalctl -u $CORE_SERVICE -e -o short-iso"
    if command -v flock >/dev/null 2>&1 && ! flock -n "$UPDATE_LOCK" true 2>/dev/null; then
        echo "план возврата лежит ($PREV_RETURN), замок установки занят — идёт обновление или возврат; строки агента не спрашиваю"
        echo "повтори status после его конца"
    elif ! prev_return_load; then
        echo "журнал возврата не этой установки или не по форме ($PREV_RETURN); строки агента не спрашиваю"
        echo "журнал уберёт запуск службы хоста: $CORE_START_WORDS"
    elif [[ "$PR_WHO" == "update" ]]; then
        echo "обновление до v$PR_VERSION прервано, прежняя v$PR_PREV не вернулась — $STATUS_PLAN_WORDS ($PREV_RETURN), в $INSTALL_DIR может быть не целая версия; строки агента не спрашиваю"
        echo "$tail"
    else
        echo "возврат на v$PR_PREV прерван — $STATUS_PLAN_WORDS ($PREV_RETURN); строки агента не спрашиваю"
        echo "$tail"
    fi
    return 0
}
STATUS_PLAN_WORDS="план возврата цел"            # строка status над лежащим журналом (prev_return_status)

prev_return_run_sweep() {  # конец запуска службы хоста: каталог исполнителя без журнала — прочь, под замком установки
    # Так уходит и исполнитель, который только что довёл возврат сам (дальше он ничего не читает), и
    # остаток обрыва между копией и журналом. Замок занят — мимо: уберёт следующий запуск
    [[ -e "$PREV_RETURN_RUN" || -e "$PREV_RETURN_RUN.part" ]] || return 0
    [[ -f "$PREV_RETURN" ]] && return 0
    [[ "${UPDATE_LOCK_MINE:-0}" == "1" ]] || update_lock -n || return 0
    [[ -f "$PREV_RETURN" ]] && return 0
    rm -rf "$PREV_RETURN_RUN" "$PREV_RETURN_RUN.part" 2>/dev/null || true
    return 0
}
