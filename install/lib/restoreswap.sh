# install/lib/restoreswap.sh — часть awg-bot.sh: замена файлов восстановления из копии и её журнал.
#
# Не запускается сам: awg-bot.sh читает его вслед за restore.sh; цели замены, маркеры, интерфейсы и подъём
# частей — оттуда. Журнал (RESTORE_SWAP, каталог установщика) пишет сценарий: цели и их владельцы — с первой
# остановки частей, признаки целей («было», «новое») — до первого переименования, номер шага — перед каждой
# целью, затем точка невозврата, маркер итога, интерфейсы. По нему одна функция (restore_settle) и откатывает
# незавершённую замену, и довершает принятую — из ловушки сценария и из ExecStopPost= юнита после KILL, когда
# ловушки не было, и из ExecStartPre= службы хоста на её старте после обрыва питания, когда не было и
# ExecStopPost=. Откат по признакам и файлам на месте повторяем: прерванный сам — доводится заново.
# Журнал и всё, что легло под .restore-new, сбрасываются на диск до первого переименования, строка шага — до
# переименований своей цели, точка невозврата — после всех и до уборки дублей. Данные довершения (итог слияния,
# состояние интерфейсов до замены — RESTORE_KEEP) лежат у журнала, а не в каталоге копии под /tmp, которого после
# обрыва питания нет, и убираются вместе с журналом.

RESTORE_N=()              # что мог положить вход под .restore-new, кроме целей замены — только уборка
RESTORE_N_AS=()
RESTORE_J_WORK="" RESTORE_J_AWG="" RESTORE_J_HAD="" RESTORE_J_NEW="" RESTORE_J_STEP=-1
RESTORE_J_DONE=0 RESTORE_J_MARKED=0 RESTORE_J_SETTLED=0
RESTORE_J_LOADED=0        # 1 — журнал прочитан этой доводкой
RESTORE_AT_START=0        # 1 — доводка из ExecStartPre= службы хоста: её не трогать, части — не дожидаясь

restore_sync() {  # restore_sync [-- ФАЙЛ…] — сброс на диск: журнал и файлы рядом должны пережить обрыв питания раньше
    # переименований, которые на них опираются. Не сбросилось — запись уже есть в кэше: идём дальше, как без сброса
    sync "$@" 2>/dev/null || true
}

restore_mv() {  # restore_mv ПОЛЬЗОВАТЕЛЬ ИСТОЧНИК ЦЕЛЬ — переименование владельцем; отказ — причина в RESTORE_ERR
    local errf="$RESTORE_WORK/.mv-err"
    part_run "$1" mv -f -- "$2" "$3" 2>"$errf" && return 0
    RESTORE_ERR="$3: $(cat "$errf" 2>/dev/null)"
    return 1
}

restore_swap() {  # 0 — всё заменено; 1 — отказ (причина в RESTORE_ERR)
    local i t u had="" new=""
    # признаки целей — до первого переименования: по ним откат после KILL знает, что было до замены
    for t in "${RESTORE_TARGETS[@]}"; do
        if [[ -e "$t" || -L "$t" ]]; then had+=1; else had+=0; fi
        if [[ -e "$t$RESTORE_NEW" || -L "$t$RESTORE_NEW" ]]; then new+=1; else new+=0; fi
    done
    printf 'swap %s %s\n' "$had" "$new" >> "$RESTORE_SWAP" || { RESTORE_ERR="journal"; return 1; }
    restore_sync                                       # журнал и всё, что легло под .restore-new, — до первого переименования
    RESTORE_PHASE=swapping
    for (( i = 0; i < ${#RESTORE_TARGETS[@]}; i++ )); do
        t="${RESTORE_TARGETS[$i]}"; u="${RESTORE_AS[$i]}"
        printf 'step %s\n' "$i" >> "$RESTORE_SWAP" || { RESTORE_ERR="journal"; return 1; }
        restore_sync -- "$RESTORE_SWAP"
        if [[ "${had:$i:1}" == 1 ]]; then restore_mv "$u" "$t" "$t$RESTORE_OLD" || return 1; fi
        [[ "${new:$i:1}" == 1 ]] || continue           # только убрать в дубль (спутники базы, модели интерфейсов)
        restore_mv "$u" "$t$RESTORE_NEW" "$t" || return 1
    done
    return 0
}

restore_journal_load() {  # журнал → RESTORE_TARGETS/RESTORE_AS (цели), RESTORE_N (и уборка), RESTORE_J_*; 1 — журнала нет
    # строки: «work КАТАЛОГ», «awg КАТАЛОГ», «t|n ПОЛЬЗОВАТЕЛЬ|- ПУТЬ», «swap БЫЛО НОВОЕ» (по знаку 0/1 на цель),
    # «step N» (взялся за цель N), «done» (точка невозврата), «marked» (маркер итога лёг), «settled» (интерфейсы)
    local line kind rest u
    [[ -f "$RESTORE_SWAP" ]] || return 1
    RESTORE_TARGETS=(); RESTORE_AS=(); RESTORE_N=(); RESTORE_N_AS=()
    RESTORE_J_WORK="" RESTORE_J_AWG="" RESTORE_J_HAD="" RESTORE_J_NEW="" RESTORE_J_STEP=-1
    RESTORE_J_DONE=0 RESTORE_J_MARKED=0 RESTORE_J_SETTLED=0 RESTORE_J_LOADED=1
    while IFS= read -r line; do
        kind="${line%% *}"; rest="${line#* }"
        case "$kind" in
            work) RESTORE_J_WORK="$rest" ;;
            awg) RESTORE_J_AWG="$rest" ;;
            t|n) u="${rest%% *}"; [[ "$u" != "-" ]] || u=""
                 if [[ "$kind" == t ]]; then RESTORE_TARGETS+=("${rest#* }"); RESTORE_AS+=("$u")
                 else RESTORE_N+=("${rest#* }"); RESTORE_N_AS+=("$u"); fi ;;
            swap) RESTORE_J_HAD="${rest%% *}"; RESTORE_J_NEW="${rest#* }" ;;
            step) [[ "$rest" =~ ^[0-9]+$ ]] && RESTORE_J_STEP="$rest" ;;
            done) RESTORE_J_DONE=1 ;;
            marked) RESTORE_J_MARKED=1 ;;
            settled) RESTORE_J_SETTLED=1 ;;
        esac
    done < "$RESTORE_SWAP"
    if [[ -n "$RESTORE_J_HAD" ]] && ! [[ "$RESTORE_J_HAD" =~ ^[01]+$ && "$RESTORE_J_NEW" =~ ^[01]+$ \
            && ${#RESTORE_J_HAD} -eq ${#RESTORE_TARGETS[@]} && ${#RESTORE_J_NEW} -eq ${#RESTORE_TARGETS[@]} ]]; then
        warn "журнал восстановления не по форме — файлы не трогаю: $RESTORE_SWAP"
        RESTORE_J_HAD="" RESTORE_J_STEP=-1
    fi
    restore_work_ok "$RESTORE_J_WORK" || RESTORE_J_WORK=""
    return 0
}

restore_rollback() {  # по журналу, с последнего тронутого шага: .restore-old на место, новое прочь (служба хоста стоит)
    local i t u
    for (( i = RESTORE_J_STEP; i >= 0; i-- )); do
        t="${RESTORE_TARGETS[$i]}"; u="${RESTORE_AS[$i]}"
        if [[ "${RESTORE_J_HAD:$i:1}" == 1 ]]; then
            if [[ -e "$t$RESTORE_OLD" || -L "$t$RESTORE_OLD" ]]; then
                part_run "$u" mv -f -- "$t$RESTORE_OLD" "$t" 2>/dev/null || warn "не вернулся $t — прежний лежит в $t$RESTORE_OLD"
            fi
        elif [[ "${RESTORE_J_NEW:$i:1}" == 1 && ! -e "$t$RESTORE_NEW" && ! -L "$t$RESTORE_NEW" ]]; then
            part_run "$u" rm -f -- "$t" 2>/dev/null || true
        fi
    done
}

restore_unstage() {  # .restore-new прочь (отказ до точки невозврата) — у целей и у всего, что мог положить вход
    local i
    for (( i = 0; i < ${#RESTORE_TARGETS[@]}; i++ )); do
        part_run "${RESTORE_AS[$i]}" rm -f -- "${RESTORE_TARGETS[$i]}$RESTORE_NEW" 2>/dev/null || true
    done
    for (( i = 0; i < ${#RESTORE_N[@]}; i++ )); do
        part_run "${RESTORE_N_AS[$i]}" rm -f -- "${RESTORE_N[$i]}$RESTORE_NEW" 2>/dev/null || true
    done
}

restore_olds_drop() {  # замена принята: временные дубли прочь
    local i
    for (( i = 0; i < ${#RESTORE_TARGETS[@]}; i++ )); do
        [[ "${RESTORE_J_HAD:$i:1}" == 1 ]] || continue
        part_run "${RESTORE_AS[$i]}" rm -f -- "${RESTORE_TARGETS[$i]}$RESTORE_OLD" 2>/dev/null || true
    done
}

restore_finish() {  # точка невозврата — сначала в журнал, затем дубли прочь
    # переименования — на диске до строки done, строка done — до уборки дублей: иначе после обрыва
    # питания журнал звал бы довершать замену, которой на диске нет, или откатывать к убранным дублям
    restore_sync
    printf 'done\n' >> "$RESTORE_SWAP" || true
    restore_sync
    RESTORE_PHASE=done
    restore_journal_load && restore_olds_drop
}

restore_settle() {  # по журналу: до точки невозврата — откат и маркер отказа, после — довершение; части — вверх
    restore_journal_load || return 0
    RESTORE_WORK="$RESTORE_J_WORK"
    if [[ "$RESTORE_J_DONE" -eq 0 ]]; then
        if [[ -z "$RESTORE_J_HAD" ]]; then
            # вход идёт своим юнитом: сигнал сценарию его не остановил бы, а файлы он кладёт до выхода
            systemctl stop "$RESTORE_ENTRY_UNIT" 2>/dev/null || true
        else
            # служба хоста могла уже подняться на новых файлах (отказ запрета) или ждать перезапуска
            # (Restart=always): откат — только под стоящей. Из её ExecStartPre= она ещё не поднята
            [[ "$RESTORE_AT_START" -eq 1 ]] || core_stop
            restore_rollback
            [[ "$RESTORE_AT_START" -eq 0 ]] || restore_ifaces_back
        fi
        restore_unstage
        [[ -n "$RESTORE_CODE" ]] || RESTORE_CODE="aborted"
        restore_fail_mark
        restore_settle_up
    else
        RESTORE_CODE=""
        restore_olds_drop
        if [[ -d "$RESTORE_KEEP" ]]; then
            [[ "$RESTORE_J_MARKED" -eq 1 ]] || restore_done_mark
            [[ "$RESTORE_J_SETTLED" -eq 1 || -z "$RESTORE_J_AWG" ]] || restore_ifaces "$RESTORE_J_AWG"
        fi
        restore_settle_up
    fi
    rm -f "$RESTORE_SWAP"
    rm -rf -- "$RESTORE_KEEP"
}

restore_ifaces_back() {  # возврат на загрузке: юниты интерфейсов могли подняться на новых конфигах раньше службы хоста
    local changed
    [[ -n "$RESTORE_J_AWG" && -f "$RESTORE_KEEP/now/meta" ]] || return 0
    changed="$(cat "$RESTORE_KEEP/now/changed" 2>/dev/null)" || changed=""
    PREV_DATA="$RESTORE_KEEP/now" iface_units_settle "$RESTORE_J_AWG" "$changed" "до восстановления"
}

restore_settle_up() {  # служба хоста и части — вверх после доводки
    if [[ "$RESTORE_AT_START" -eq 1 ]]; then
        # служба хоста сейчас стартует сама, а агент и бот идут после неё (After=): ждущий запуск ждал бы
        # конца её запуска — того, внутри которого он сам
        parts_start --no-block || true
        return 0
    fi
    systemctl is-active --quiet "$CORE_SERVICE" 2>/dev/null || restore_core_start || true
    [[ "$RESTORE_J_DONE" -eq 1 ]] && parts_up && return 0
    parts_start || true
}

restore_settle_start() {  # из ExecStartPre= службы хоста (__update_guard --start): восстановление, оборванное вместе с хостом
    # Обрыв питания посреди замены: ни ловушки, ни ExecStopPost= не было, а служба хоста поднимается на
    # загрузке — файлы возвращаются (или довершаются) по журналу до её подъёма, и агент с ботом,
    # идущие после неё, стартуют уже на согласованных. Замок занят — это старт службы хоста из самого
    # сценария или доводка из ExecStopPost=: решают они
    [[ -f "$RESTORE_SWAP" ]] || return 0
    update_lock -n || return 0
    [[ -f "$RESTORE_SWAP" ]] || return 0
    warn "восстановление прервано вместе с хостом — довожу по журналу"
    (
        trap '' TERM HUP
        RESTORE_AT_START=1 RESTORE_DETAIL="boot"
        restore_settle
        restore_cleanup
    ) || warn "прерванное восстановление доведено не до конца — журнал: $RESTORE_SWAP"
    return 0
}

cmd_restore_settle() {  # awg-bot restore --settle — из ExecStopPost= юнита восстановления: прерванное — по журналу
    # Сценарий, убитый KILL (срок останова, обрыв), ловушки не исполнил: замена могла остаться на середине,
    # а части — стоять. Журнала нет — сценарий довёл всё сам
    [[ -f "$RESTORE_SWAP" ]] || return 0
    update_lock -w 60 || die "замок установки занят — прерванное восстановление не доведено, журнал: $RESTORE_SWAP"
    # пока ждали замка, журнал мог довести и убрать сам сценарий — его итог не перетираем
    [[ -f "$RESTORE_SWAP" ]] || return 0
    trap '' TERM HUP
    warn "восстановление прервано — довожу по журналу"
    RESTORE_DETAIL="${SERVICE_RESULT:-killed}"
    RESTORE_J_LOADED=0
    restore_settle
    [[ "$RESTORE_J_LOADED" -eq 0 ]] || restore_result "${RESTORE_CODE:-ok}"
    restore_cleanup
}
