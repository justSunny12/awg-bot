# install/lib/updhold.sh — часть awg-bot.sh: шаг набора обновлений — удержание
# прежнего до фиксации или отката всего набора (`__update_commit`,
# `__update_revert`). Не запускается сам: awg-bot.sh читает его при разборе вслед
# за updguard.sh; общее устройство обновления — шапка update.sh.

# ── шаг набора: прежнее держится до фиксации или отката всего набора ──────────
# Шаг (сервер или шлюз под командой набора) вышел на связь — прежние код
# (.hold-code) и окружение (ENV в update-hold) не снимаются: откат набора
# (__update_revert) — переименованием на месте, без
# сети. Цепочка ступеней под той же командой держит самое первое прежнее:
# промежуточные ступени снимаются, когда следующая вышла на связь. Фиксация
# набора (__update_commit) — прежнее и сборки ядра прочь.
UPDATE_HOLD_FILE="$UPDATE_ROOT_DIR/update-hold"  # PREV= (версия), ENV= (окружение), AT=, RUN= (id хода/команды)
UPDATE_HOLD_CODE="$INSTALL_DIR/.hold-code"

hold_get() { local v=""; [[ -f "${UPDATE_HOLD_FILE:-}" ]] && v="$(sed -nE "s/^$1=(.*)$/\1/p" "$UPDATE_HOLD_FILE")" || true; [[ -z "$v" ]] || printf '%s\n' "${v%%$'\n'*}"; }

hold_id() {  # id шага набора из AWG_UPDATE_HOLD; не шаг набора — 0
    local id="${AWG_UPDATE_HOLD:-0}"
    [[ "$id" =~ ^[0-9A-Za-z]{1,16}$ ]] || id=0
    printf '%s' "$id"
}

update_hold_drop() {  # удержание набора прочь (ручной update, wipe, переход через COMPAT_FLOOR — прежнее удержание, другой ход)
    [[ -f "$UPDATE_HOLD_FILE" || -d "$UPDATE_HOLD_CODE" ]] || return 0
    log "удержание прежней версии v$(hold_get PREV) снято"
    rm -rf "$UPDATE_HOLD_CODE"
    rm -f "$UPDATE_HOLD_FILE"
}

update_crosses_floor() {  # 0 — прежняя версия (AWG_UPDATE_PREV) ниже версии совместимости нового кода
    [[ -n "${AWG_UPDATE_PREV:-}" && -d "$AWG_UPDATE_PREV" ]] || return 1
    local prev floor
    prev="$(tree_version "$AWG_UPDATE_PREV")"; floor="$(compat_floor)"
    [[ -n "$prev" && -n "$floor" ]] && version_lt "$prev" "$floor"
}

update_hold_take() {  # update_hold_take ID — шаг вышел на связь: его прежнее — в удержание набора (первое — остаётся)
    local run="${1:-}" prev_env=""
    prev_env="$(cat "$INSTALL_DIR/.venvs/.prev" 2>/dev/null)" || prev_env=""
    if [[ -f "$UPDATE_HOLD_FILE" && "$(hold_get RUN)" != "$run" ]]; then
        update_hold_drop                   # удержание другого хода или команды — не наше, прочь
    fi
    if [[ -f "$UPDATE_HOLD_FILE" && -d "$UPDATE_HOLD_CODE" ]]; then
        # следующая ступень той же команды: промежуточное прочь, первое прежнее держится
        rm -rf "$INSTALL_DIR/.prev-code"
        [[ -n "$prev_env" && "$prev_env" != "$(hold_get ENV)" ]] && rm -rf "$prev_env"
        rm -f "$INSTALL_DIR/.venvs/.prev"
        return 0
    fi
    [[ -d "$INSTALL_DIR/.prev-code" ]] || return 0
    rm -rf "$UPDATE_HOLD_CODE"
    mv "$INSTALL_DIR/.prev-code" "$UPDATE_HOLD_CODE"
    rm -f "$INSTALL_DIR/.venvs/.prev"
    ( umask 077; printf 'PREV=%s\nENV=%s\nAT=%s\nRUN=%s\n' "$(tree_version "$UPDATE_HOLD_CODE")" "$prev_env" \
        "$(date +%s)" "$run" > "$UPDATE_HOLD_FILE" )
}

cmd_update_commit() {  # __update_commit — набор зафиксирован: удержанное прежнее и сборки ядра прочь
    require_root
    [[ -f "$UPDATE_HOLD_FILE" ]] || return 0
    update_lock -w 120 || { warn "замок установки занят — фиксация набора не выполнена"; return 1; }
    [[ -f "$UPDATE_HOLD_FILE" ]] || return 0
    if [[ -d "$UPDATE_HOLD_CODE" ]] && ! prev_data_sealed && prev_data_for "$(hold_get PREV)"; then
        # удержанное — версия до обновления со снимком данных: код и
        # окружение уходят в снимок данных, назад — `awg-bot rollback`
        log "набор зафиксирован — прежняя версия v$(hold_get PREV) остаётся в снимке данных"
        prev_data_seal "$UPDATE_HOLD_CODE" "$(hold_get ENV)"
    else
        log "набор зафиксирован — прежняя версия v$(hold_get PREV) больше не нужна"
        rm -rf "$UPDATE_HOLD_CODE"
    fi
    rm -f "$UPDATE_HOLD_FILE"
    prune_old_kernel_builds
    venv_prune
}

REV_SRC=""; REV_ENV=""; REV_PREV=""; REV_DATA=0
REV_TO=""; REV_CHECK=0                     # __update_revert: --to <версия> и --check (revert_args)
revert_args() {  # revert_args АРГУМЕНТЫ… → REV_TO, REV_CHECK; не по форме — строка, 1 (ничего не тронуто)
    REV_TO=""; REV_CHECK=0
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --check) REV_CHECK=1 ;;
            --to)
                [[ $# -ge 2 && "$2" =~ ^[0-9]+(\.[0-9]+){2,3}$ ]] \
                    || { warn "usage: awg-bot __update_revert [--to X.Y.Z[.P]] [--check]"; return 1; }
                REV_TO="$2"; shift ;;
            *) warn "usage: awg-bot __update_revert [--to X.Y.Z[.P]] [--check]"; return 1 ;;
        esac
        shift
    done
    return 0
}

gw_joined_after_snapshot() {  # 0 — шлюз подключён после снимка: файл юнита обвязки есть, в снимке (раздел gw-unit) его нет
    # Признак тот же, что у снятия такой обвязки при возврате (iface_gw_unsnapped_drop): возвращённая база о
    # шлюзе не знает, и возврат снял бы обвязку целиком — шлюз остался бы неподключённым
    local u
    grep -qx 'HOST=gw-unit 1' "$PREV_DATA/meta" 2>/dev/null || return 1
    for u in $IFACE_FIXED_UNITS; do
        if [[ -f "${UNIT_PATH%/*}/$u" && ! -e "$PREV_DATA/host/gw-unit/$u" ]]; then return 0; fi
    done
    return 1
}

revert_sealed() {  # шлюз, --to: зафиксированный снимок данных как источник → REV_*; нет — 1
    # Сервер возвращает парк, шлюз — следом, по слову сервера в канале (полномочие — его сессия, терминала и
    # слова нет). У сервера такого источника нет: свой зафиксированный снимок он отдаёт только человеку
    # (`awg-bot rollback`). Срок снимка здесь не судится: снимок, который ещё лежит, — путь назад вместе с
    # сервером, а уборку ведёт агент шлюза: по сроку, пока сервер не ниже него, иначе — по дальнему пределу
    local prev
    is_gateway_role && prev_data_sealed || return 1
    prev="$(prev_data_get PREV)"
    [[ -n "$prev" ]] || return 1
    ! version_lt "$REV_TO" "$prev" || return 1         # снимок новее названной версии — не туда
    ! gw_joined_after_snapshot || return 1
    prev_data_source || return 1
    REV_SRC="$PD_CODE"; REV_ENV="$PD_ENV"; REV_PREV="$prev"; REV_DATA=1
    return 0
}

revert_source() {  # источник отката набора → REV_*; нет (или он ниже версии совместимости без снимка данных) — 1
    # Удержанное шагом набора (.hold-code) или прежнее ещё не подтверждённого
    # шага (.prev-code под сторожем). Ниже COMPAT_FLOOR назад — только со
    # снимком данных этой версии (REV_DATA=1: откат вернёт и данные с юнитами).
    # Ни того, ни другого, а названа версия (--to), — у шлюза зафиксированный снимок (revert_sealed).
    REV_SRC=""; REV_ENV=""; REV_PREV=""; REV_DATA=0
    if [[ -f "$UPDATE_HOLD_FILE" && -d "$UPDATE_HOLD_CODE" ]]; then
        REV_SRC="$UPDATE_HOLD_CODE"; REV_ENV="$(hold_get ENV)"; REV_PREV="$(hold_get PREV)"
    elif [[ -f "$UPDATE_GUARD" && -d "$INSTALL_DIR/.prev-code" ]]; then
        REV_SRC="$INSTALL_DIR/.prev-code"; REV_ENV="$(cat "$INSTALL_DIR/.venvs/.prev" 2>/dev/null || true)"
        REV_PREV="$(guard_get PREV)"
    elif [[ -n "$REV_TO" ]]; then
        revert_sealed
        return
    fi
    [[ -n "$REV_SRC" ]] || return 1
    local ver floor
    ver="$(tree_version "$REV_SRC")"; floor="$(compat_floor)"
    if prev_data_for "$ver" && ! prev_data_sealed; then
        REV_DATA=1
    elif [[ -n "$ver" && -n "$floor" ]] && version_lt "$ver" "$floor"; then
        REV_SRC=""
        return 1
    fi
    return 0
}

cmd_update_revert() {  # __update_revert [--to ВЕРСИЯ] [--check] — откат набора: прежние код и окружение на место
    # Источника нет — код 2: откатываться не на что, понижение — с GitHub.
    # --check — только ответ. Сам откат — под замком установки, источник
    # выбирается заново после остановки сервиса (сторож или --alive могли
    # решить, пока ждали замок). Аргументы не по форме — код 1 до всего.
    require_root
    revert_args "$@" || return 1
    # Прерванный возврат — сначала довести, под замком и до выбора источника: прерванный откат набора уже
    # убрал удержанное, и без доводки команда ответила бы «откатывать некуда» над смесью версий
    if [[ "$REV_CHECK" != "1" && -f "$PREV_RETURN" ]]; then
        update_lock -w 120 || { warn "замок установки занят — откат набора не выполнен"; return 1; }
        prev_return_settle
        if [[ "$PR_LEFT" == "1" ]]; then warn "прежний код не встал — откат набора не выполнен, план возврата цел"; return 1; fi
    fi
    if ! revert_source; then
        [[ "$REV_CHECK" == "1" ]] || warn "прежней версии нет — откатывать некуда"
        return 2
    fi
    [[ "$REV_CHECK" == "1" ]] && return 0
    update_lock -w 120 || { warn "замок установки занят — откат набора не выполнен"; return 1; }
    local timed=0                          # таймер сторожа стоял: отказ ниже взводит его снова
    if update_guard_timer_active; then timed=1; fi
    update_guard_timer_stop
    parts_stop
    core_stop
    parts_down
    if ! revert_source; then
        warn "прежней версии нет — откатывать некуда"
        update_guard_rearm "$timed"
        parts_start || true
        return 2
    fi
    local src="$REV_SRC" env="$REV_ENV" prev="$REV_PREV" data="$REV_DATA"
    # путь окружения — из файла каталога данных: только каталог окружений самой установки
    if [[ -n "$env" ]] && ! venv_path_ok "$env"; then
        warn "окружение прежней версии ($env) — не из каталога окружений установки ($INSTALL_DIR/.venvs) — откат набора не выполнен"
        update_guard_rearm "$timed"
        parts_start || true
        return 1
    fi
    # снимок данных проверяется до подмены кода: прежний код без своих данных не возвращается
    if [[ "$data" -eq 1 ]] && ! prev_data_verify; then
        warn "снимок данных v${prev:-?} повреждён (не сошёлся с записанным sha256: $PD_BAD) — откат набора не выполнен"
        update_guard_rearm "$timed"
        parts_start || true
        return 1
    fi
    # данные — рядом с нынешними до подмены кода: не легли — новая версия поднимается над своей базой
    if [[ "$data" -eq 1 ]] && ! prev_data_stage; then
        warn "$(prev_data_stage_refused) — откат набора не выполнен"
        update_guard_rearm "$timed"
        parts_start || true
        return 1
    fi
    # ход набора и команда сервера шлюзу из нынешней базы — нынешним кодом, пока он на месте: возвращённая база
    # доведёт ход до итога, а шлюз ответит серверу «возвращён», а не «не обновился»
    if [[ "$data" -eq 1 ]]; then prev_data_carry_take; prev_data_gwcmd_take; fi
    warn "откат набора — возвращаю v${prev:-?}"
    if ! prev_code_whole "$src"; then
        prev_data_unstage
        update_guard_rearm "$timed"
        parts_start || true
        return 1
    fi
    # источник и второй (если был), удержание, сторож, окружение и ход набора в возвращённой базе — исполнитель
    prev_return_begin revert "$(tree_version "$INSTALL_DIR")" "$(tree_version "$src")" "$src" "$env" "$data" carry
    prev_return_run || true
    if [[ "$PR_RC" -eq 2 ]]; then update_guard_rearm "$timed"; fi    # прежний код не встал: как при неполном — сторож снова
    parts_start || true
    return 0
}

update_guard_rearm() {  # update_guard_rearm СТОЯЛ(0|1) — откат набора не состоялся: таймер сторожа, если он стоял, — снова, на остаток окна
    # Остаток — от взвода (AT): не меньше минуты (окно, истёкшее за время отказа, решит сторож) и не
    # больше окна. Сторож без таймера иначе ждал бы следующего запуска службы хоста
    [[ "${1:-0}" == "1" && -f "$UPDATE_GUARD" ]] || return 0
    update_guard_window
    local at left
    at="$(guard_get AT)"; [[ "$at" =~ ^[0-9]+$ ]] || at=0
    left=$(( at + UPDATE_GUARD_MIN * 60 - $(date +%s) ))
    (( left < 60 )) && left=60
    (( left > UPDATE_GUARD_MIN * 60 )) && left=$(( UPDATE_GUARD_MIN * 60 ))
    update_guard_arm $(( (left + 59) / 60 )) && return 0
    warn "сторож обновления не взведён заново (systemd-run) — решит следующий запуск службы хоста"
    return 0
}
