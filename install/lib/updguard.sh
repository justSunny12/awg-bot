# install/lib/updguard.sh — часть awg-bot.sh: сторож обновления (`__update_guard`:
# окно, таймер, откат сторожем) и замок установки (update_lock — один на
# обновление, сторожа, фиксацию и откат набора). Не запускается сам: awg-bot.sh
# читает его при разборе вслед за updpost.sh; общее устройство обновления — шапка
# update.sh.

# ── сторож обновления: прежняя версия живёт, пока новая не вышла на связь ─────
# После старта нового сервиса прежние код (.prev-code), окружение (.venvs/.prev)
# и сборка ядра не снимаются сразу: сторож —
# таймер systemd через окно (UPDATE_GUARD_MIN минут, update_guard_window) — смотрит отметку жизни, которую
# пишет новый процесс агента (первый ответ Telegram на getUpdates или первое
# подписанное слово сервера AWG в сессии канала).
# Отметка этой версии — фиксация (update_done, prune ядра); нет — откат в той
# же установке: прежние код и окружение на место, перезапуск, метка отката
# для прежнего процесса. Переход через COMPAT_FLOOR (прежняя версия ниже
# версии совместимости нового кода) и шаг схемы базы (номер схемы нового кода
# больше, чем у базы) сторож прикрывает только со снимком данных прежней версии
# (install/lib/rollback.sh): откат возвращает и данные с юнитами из снимка;
# снимка нет — сторожа нет, прежнее снимается сразу после старта.
UPDATE_GUARD="$UPDATE_ROOT_DIR/update-guard"     # сторож взведён: VERSION= и PREV= (пишет post_update)
UPDATE_GUARD_SEEN="$DATA_DIR/update-guard"       # та же отметка для агента: по ней он видит взведённого сторожа; root её не читает
UPDATE_OK="$DATA_DIR/update-ok"                  # отметка жизни «<версия> <время>» (пишет агент; root читает part_read)
UPDATE_ROLLED="$DATA_DIR/update-rolled-back"     # метка отката (JSON) — прочтёт прежний процесс
UPDATE_ABORTED="$DATA_DIR/update-aborted"        # итог оборванной второй половины (JSON) — прочтёт и снимет агент на старте
UPDATE_GUARD_UNIT="awg-bot-update-guard"
UPDATE_GUARD_UNIT_AGAIN="awg-bot-update-guard-again"   # второе имя таймера: перевзвод из самого сторожа (update_guard_arm)
UPDATE_GUARD_MIN_DEF=10                         # окно сторожа по умолчанию, минут (guard_minutes)
UPDATE_GUARD_BOOT_MIN_DEF=5                     # после загрузки в окне — не меньше (guard_boot_minutes)
UPDATE_GUARD_MIN=$UPDATE_GUARD_MIN_DEF          # действующие значения — update_guard_window
UPDATE_GUARD_BOOT_MIN=$UPDATE_GUARD_BOOT_MIN_DEF
UPDATE_LOCK="$UPDATE_GUARD.lock"                 # update, сторож, фиксация и откат набора — по одному

update_guard_window() {  # окно сторожа из $AGENT_CONF/updates.yaml → UPDATE_GUARD_MIN, UPDATE_GUARD_BOOT_MIN; ключа нет — умолчание молча; негодное значение — умолчание и одна строка предупреждения
    # Единственное место чтения: таймер, остаток после загрузки и все тексты о
    # сроке берут одно и то же. Цифру человека, которую не приняли, он должен
    # увидеть — поэтому умолчание вместо его значения не молчит.
    local f="$AGENT_CONF/updates.yaml" v b bad=""
    UPDATE_GUARD_MIN=$UPDATE_GUARD_MIN_DEF; UPDATE_GUARD_BOOT_MIN=$UPDATE_GUARD_BOOT_MIN_DEF
    v="$(yaml_get "$f" guard_minutes)"; b="$(yaml_get "$f" guard_boot_minutes)"
    # ключа нет (файл настроек старше ключа — у каждого обновлённого хоста) или он пуст — умолчание молча:
    # это обычное состояние, а не отвергнутая цифра человека
    if [[ -z "$v" ]]; then
        :
    elif [[ "$v" =~ ^[0-9]{1,3}$ ]] && (( 10#$v >= 2 && 10#$v <= 60 )); then
        UPDATE_GUARD_MIN=$(( 10#$v ))
    else
        bad="guard_minutes «$v» — не целое от 2 до 60"
    fi
    if [[ -z "$b" ]]; then
        :
    elif [[ "$b" =~ ^[0-9]{1,3}$ ]] && (( 10#$b >= 1 && 10#$b <= 30 )); then
        if (( 10#$b <= UPDATE_GUARD_MIN )); then
            UPDATE_GUARD_BOOT_MIN=$(( 10#$b ))
        else
            bad="${bad:+$bad; }guard_boot_minutes $(( 10#$b )) больше guard_minutes $UPDATE_GUARD_MIN"
        fi
    else
        bad="${bad:+$bad; }guard_boot_minutes «$b» — не целое от 1 до 30"
    fi
    # остаток после загрузки и по умолчанию не длиннее самого окна (окно 2–4 минуты)
    if (( UPDATE_GUARD_BOOT_MIN > UPDATE_GUARD_MIN )); then UPDATE_GUARD_BOOT_MIN=$UPDATE_GUARD_MIN; fi
    if [[ -n "$bad" ]]; then
        warn "окно сторожа обновления: $bad в $f — беру $UPDATE_GUARD_MIN мин, после перезагрузки в окне — не меньше $UPDATE_GUARD_BOOT_MIN мин"
    fi
    return 0
}
minutes_ru() {  # minutes_ru N → «N минуту | минуты | минут» (после «за», «через»)
    local n="$1" w="минут"
    if (( n % 10 == 1 && n % 100 != 11 )); then
        w="минуту"
    elif (( n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 12 || n % 100 > 14) )); then
        w="минуты"
    fi
    printf '%s %s' "$n" "$w"
}

update_lock() {  # update_lock -n | -w СЕК — замок установки на fd 9 (живёт до конца процесса и через exec)
    # нет flock — без замка, как раньше; замок не взят — 1.
    # Взят — pid в update-running: бот видит, что апдейтер ещё жив (шаг набора
    # ждёт его факта, а не запускает второй); exec сохраняет pid
    ( umask 077; mkdir -p "$UPDATE_ROOT_DIR" ) 2>/dev/null || true
    # свой замок второй раз не берётся: новое открытие fd 9 отпустило бы его на миг ждущему
    if [[ "${UPDATE_LOCK_MINE:-0}" == "1" ]]; then return 0; fi
    if command -v flock >/dev/null 2>&1; then
        exec 9>"$UPDATE_LOCK"
        flock "$@" 9 || return 1
    fi
    printf '%s\n' "$$" > "$UPDATE_RUNNING" 2>/dev/null || true
    UPDATE_LOCK_MINE=1
    return 0
}
UPDATE_LOCK_MINE=0                               # замок взят этим процессом: pid в update-running — его
update_mark_clear() {  # отметку работающего установщика снимает только тот, кто её поставил
    # Служебная команда, которая замка не брала (__update_revert --check, сторож
    # без состояния, --start при занятом замке), чужую отметку не трогает: по
    # ней бот видит, что установщик ещё жив.
    if [[ "${UPDATE_LOCK_MINE:-0}" == "1" ]]; then rm -f "$UPDATE_RUNNING"; fi
    return 0
}
update_unlock() {  # своя отметка update-running прочь и замок установки (fd 9) отпущен: установку процесс больше не ведёт
    update_mark_clear
    if [[ "${UPDATE_LOCK_MINE:-0}" == "1" ]]; then exec 9>&-; fi
    UPDATE_LOCK_MINE=0
    return 0
}

guard_get() { local v=""; [[ -f "$UPDATE_GUARD" ]] && v="$(sed -nE "s/^$1=(.*)$/\1/p" "$UPDATE_GUARD")" || true; [[ -z "$v" ]] || printf '%s\n' "${v%%$'\n'*}"; }

update_guard_due() {  # 0 — обновление прикрыть сторожем: прежний код на месте и в линии совместимости
    [[ -n "${AWG_UPDATE_PREV:-}" && -d "$AWG_UPDATE_PREV" ]] || return 1
    command -v systemd-run >/dev/null 2>&1 || return 1
    local prev floor
    prev="$(tree_version "$AWG_UPDATE_PREV")"; floor="$(compat_floor)"
    [[ -n "$prev" && -n "$floor" ]] || return 1
    if version_lt "$prev" "$floor" || [[ "${UPDATE_DATA_WHY:-}" == "schema" ]]; then
        # переход через COMPAT_FLOOR или шаг схемы базы (prev_data_why этого
        # прогона): назад — только вместе с данными из снимка. Повод ui сюда не
        # входит: снимок при нём снят (иначе обновление отменено), а данные агента
        # прежний код прочтёт и без него
        prev_data_for "$prev" || return 1
    fi
    return 0
}

update_guard_write() {  # update_guard_write — до старта сервиса: что сторожить
    local ver prev
    ver="$(tree_version "$INSTALL_DIR")"; prev="$(tree_version "$AWG_UPDATE_PREV")"
    rm -f "$UPDATE_OK"                     # отметка прошлых запусков не в счёт — только новый процесс
    ( umask 077; mkdir -p "$UPDATE_ROOT_DIR" )
    # AT — секунды эпохи: по ним проверка на старте сервиса считает, истекло ли окно
    # HOLD — id хода или команды набора (0 — не шаг набора).
    # Сторож сменяет отметку второй половины (её снимают после): лечь он должен на диск целиком —
    # временным файлом, сброс, переименование, сброс. Пустой файл сторожа после обрыва питания — «установку
    # сменили мимо сторожа», и за возврат не отвечал бы никто
    ( umask 077; printf 'VERSION=%s\nPREV=%s\nAT=%s\nHOLD=%s\n' "$ver" "$prev" "$(date +%s)" \
        "$(hold_id)" > "$UPDATE_GUARD.part" ) && restore_sync -- "$UPDATE_GUARD.part" \
        && mv -f "$UPDATE_GUARD.part" "$UPDATE_GUARD" || { rm -f "$UPDATE_GUARD.part"; return 1; }
    restore_sync -f "$UPDATE_ROOT_DIR"
    agent_mark_put "$UPDATE_GUARD_SEEN" "$(cat "$UPDATE_GUARD")"$'\n' \
        || warn "отметка сторожа для агента не записана ($UPDATE_GUARD_SEEN) — агент не увидит, что идёт проверка обновления"
}

update_guard_arm() {  # update_guard_arm [МИНУТ] — таймер сторожа; отказ systemd-run — 1
    # RemainAfterElapse=no и --collect: отработавший таймер и его служба
    # выгружаются — следующее обновление взводит сторожа под тем же именем.
    # Второе имя — для перевзвода из самого сторожа: пока его служба исполняется,
    # юнит с её именем занят и systemd-run под ним отказывает; следующий перевзвод
    # вернётся к первому.
    local u
    for u in "$UPDATE_GUARD_UNIT" "$UPDATE_GUARD_UNIT_AGAIN"; do
        if systemd-run --quiet --collect --unit="$u" --on-active="${1:-$UPDATE_GUARD_MIN}min" \
            --timer-property=AccuracySec=10s --timer-property=RemainAfterElapse=no \
            --description="awg-bot: сторож обновления" \
            --property="ExecStopPost=-$INSTALL_DIR/awg-bot.sh __update_settle" \
            "$INSTALL_DIR/awg-bot.sh" __update_guard >/dev/null 2>&1; then
            return 0
        fi
    done
    return 1
}

update_guard_timer_active() {  # 0 — таймер сторожа взведён (под любым из двух имён)
    systemctl is-active --quiet "$UPDATE_GUARD_UNIT.timer" 2>/dev/null \
        || systemctl is-active --quiet "$UPDATE_GUARD_UNIT_AGAIN.timer" 2>/dev/null
}

update_guard_timer_stop() {  # таймер сторожа прочь (оба имени); состояние не трогает
    systemctl stop "$UPDATE_GUARD_UNIT.timer" 2>/dev/null || true
    systemctl stop "$UPDATE_GUARD_UNIT_AGAIN.timer" 2>/dev/null || true
}

update_guard_disarm() {  # снять сторожа: таймер и его состояние
    update_guard_timer_stop
    systemctl reset-failed "$UPDATE_GUARD_UNIT.timer" "$UPDATE_GUARD_UNIT.service" \
        "$UPDATE_GUARD_UNIT_AGAIN.timer" "$UPDATE_GUARD_UNIT_AGAIN.service" 2>/dev/null || true
    rm -f "$UPDATE_GUARD" "$UPDATE_GUARD_SEEN"
}

update_guard_rollback() {  # update_guard_rollback VERSION PREV [nostart] — новая не вышла на связь: прежняя на место
    # nostart — из ExecStartPre юнита службы хоста (сторож стоит только там): она
    # ещё не запущена, а systemctl для неё из её же запуска ждал бы сам себя;
    # запустится она сама, уже прежним кодом. Агент и бот могут уже работать —
    # код сменится и под ними: их останавливаем до подмены и поднимаем после
    # (parts_pause, parts_resume).
    # Из ExecStartPre юнит, которого у прежней версии не было, только снимается с
    # автозагрузки (IN_CORE_START): его файл убирать нельзя, пока сам юнит
    # исполняет ExecStartPre, — systemd оставил бы его в failed («not-found»);
    # запуск без его кода выходит сам (код 78).
    local ver="$1" prev="$2" how="${3:-}" with_data=0 was silent
    silent="v$ver не вышла на связь за $(minutes_ru "$UPDATE_GUARD_MIN")"
    if [[ ! -d "$AWG_UPDATE_PREV" ]]; then
        warn "$silent, но прежнего кода нет — откатывать некуда"
        rm -f "$UPDATE_GUARD" "$UPDATE_GUARD_SEEN"
        return 1
    fi
    # Переход через версию совместимости или шаг схемы базы: прежний код без
    # данных на момент обновления не возвращается — новый уже мог переписать
    # базу и настройки.
    # Снимок проверяется ДО остановки сервиса: не сошёлся — новая версия остаётся.
    was="$(tree_version "$AWG_UPDATE_PREV")"
    # версии у прежнего кода нет — он неполон: под него не судить ни снимок, ни линию совместимости, а
    # доводка возврата засчитала бы удачей дерево неизвестной версии
    if [[ -z "$was" ]]; then
        warn "$silent, но у прежнего кода нет версии (awgbot/__version__.py) — откат невозможен, новая версия оставлена"
        rm -f "$UPDATE_GUARD" "$UPDATE_GUARD_SEEN"
        return 1
    fi
    if prev_data_for "$was" && ! prev_data_sealed; then
        with_data=1
        if ! prev_data_verify; then
            warn "$silent, но снимок данных v$was повреждён (не сошёлся с записанным sha256: $PD_BAD) — откат невозможен, новая версия оставлена"
            rm -f "$UPDATE_GUARD" "$UPDATE_GUARD_SEEN"
            return 1
        fi
        # данные — рядом с нынешними до остановки и подмены кода: не легли — новая версия остаётся над своей базой
        if ! prev_data_stage; then
            warn "$silent, но $(prev_data_stage_refused) — откат невозможен, новая версия оставлена; $(prev_back_words "вернуть прежнюю, освободив место, — awg-bot rollback")"
            rm -f "$UPDATE_GUARD" "$UPDATE_GUARD_SEEN"
            return 1
        fi
    elif version_lt "$was" "$(compat_floor)"; then
        warn "$silent, но снимка данных v$was нет — откат ниже версии совместимости невозможен, новая версия оставлена"
        rm -f "$UPDATE_GUARD" "$UPDATE_GUARD_SEEN"
        return 1
    fi
    warn "$silent — возвращаю v$prev"
    if [[ "$how" == "nostart" ]]; then
        IN_CORE_START=1
        parts_pause
    else
        parts_stop
        core_stop
        parts_down
    fi
    if ! prev_code_whole "$AWG_UPDATE_PREV"; then
        prev_data_unstage
        rm -f "$UPDATE_GUARD" "$UPDATE_GUARD_SEEN"
        if [[ "$how" == "nostart" ]]; then parts_resume; else parts_start || true; fi
        return 1
    fi
    # Метка отката (с окном сторожа) — сразу за кодом, исход называет она: отметка ожидания итога
    # в возвращённой базе — прочь (pending); окружение новой версии из ExecStartPre — потом (следующая уборка)
    prev_return_begin guard "$ver" "$was" "$AWG_UPDATE_PREV" "$(prev_return_env)" "$with_data" pending "$UPDATE_GUARD_MIN"
    prev_return_run || true
    if [[ "$how" == "nostart" ]]; then parts_resume; return 0; fi
    parts_start || true
    return 0
}

cmd_update_guard() {  # __update_guard [--alive|--start] — фиксация по отметке жизни или откат
    # без ключа — таймер сторожа: отметка этой версии — фиксация, нет — откат;
    # --alive — бот, поставив отметку: фиксация сразу, без отметки — ничего
    #   (решает таймер);
    # --start — ExecStartPre юнита, перед каждым стартом сервиса: таймер есть
    #   или сторожа нет — ничего; таймера нет (перезагрузка в окне) — сторож
    #   взводится заново на остаток окна, но не меньше чем на guard_boot_minutes
    #   (окно по стенным часам включает простой хоста), и истёкшее окно тоже даёт
    #   эти минуты; откат прямо на старте — только когда таймер взвести нечем
    #   (systemd-run отказал).
    require_root
    local mode="${1:-}"
    if [[ ! -f "$UPDATE_GUARD" ]]; then
        # сторожа нет, а вторая половина обновления не дошла до него (перезагрузка):
        # на старте службы — возврат прежней версии; идёт сама вторая половина — её
        # замок занят, решать нечего
        [[ "$mode" == "--start" && -f "$UPDATE_POST" ]] || return 0
        update_lock -n || return 0
        if [[ ! -f "$UPDATE_GUARD" && -f "$UPDATE_POST" ]]; then update_post_return; fi
        return 0
    fi
    # одно решение за раз; откат держит замок и запускает сервис — проверка
    # его старта не ждёт замка (ждала бы сама себя), решает тот, кто держит
    if [[ "$mode" == "--start" ]]; then update_lock -n || return 0; elif ! update_lock -w 120; then
        # замок держит другое действие дольше срока: таймер разовый и уже отработал — без перевзвода новую
        # версию, не вышедшую на связь, некому было бы откатить до перезапуска службы хоста
        [[ -n "$mode" ]] || update_guard_arm 1 || true
        return 0
    fi
    # сторож по таймеру: прерванный возврат (его же или чужой) — сначала довести; со старта службы хоста это уже сделано
    if [[ -z "$mode" ]]; then prev_return_settle; fi
    [[ -f "$UPDATE_GUARD" ]] || return 0
    rm -f "$UPDATE_POST"                   # вторая половина дошла до сторожа: решает он
    local ver prev at cur mark left
    ver="$(guard_get VERSION)"; prev="$(guard_get PREV)"; at="$(guard_get AT)"; cur="$(tree_version "$INSTALL_DIR")"
    if [[ -z "$ver" || "$ver" != "$cur" ]]; then
        # установку сменили мимо сторожа (новое обновление, чистая установка) — сторожить нечего
        rm -f "$UPDATE_GUARD" "$UPDATE_GUARD_SEEN"
        return 0
    fi
    AWG_UPDATE_PREV="$INSTALL_DIR/.prev-code"
    mark="$(part_read "$UPDATE_OK" 2>/dev/null | awk 'NR == 1 { print $1 }' || true)"
    if [[ "$mark" == "$ver" ]]; then
        update_guard_timer_stop
        local hold; hold="$(guard_get HOLD)"
        if [[ -n "$hold" && "$hold" != "0" ]]; then
            # шаг набора: прежнее ждёт фиксации или отката всего набора
            log "v$ver вышла на связь — прежняя версия держится до фиксации набора"
            update_hold_take "$hold"
            rm -f "$UPDATE_GUARD" "$UPDATE_GUARD_SEEN" "$UPDATE_OK"
            return 0
        fi
        log "v$ver вышла на связь — прежняя версия v$prev больше не нужна"
        rm -f "$UPDATE_GUARD" "$UPDATE_GUARD_SEEN" "$UPDATE_OK"
        prune_old_kernel_builds
        update_done
        return 0
    fi
    # окно — только тем путям, которые сторожа взводят или решают (--alive не решает)
    if [[ "$mode" != "--alive" ]]; then update_guard_window; fi
    case "$mode" in
        --alive) return 0 ;;
        --start)
            update_guard_timer_active && return 0
            [[ "$at" =~ ^[0-9]+$ ]] || at=0
            left=$(( at + UPDATE_GUARD_MIN * 60 - $(date +%s) ))
            # окно по стенным часам включает простой хоста: после загрузки новой
            # версии — не меньше UPDATE_GUARD_BOOT_MIN минут выйти на связь
            (( left < UPDATE_GUARD_BOOT_MIN * 60 )) && left=$(( UPDATE_GUARD_BOOT_MIN * 60 ))
            # и не больше самого окна: часы после загрузки позади момента взвода
            # (нет RTC, старая отметка fake-hwclock) дали бы остаток длиннее окна, а
            # таймер монотонный — поздняя подводка часов его уже не сократит
            (( left > UPDATE_GUARD_MIN * 60 )) && left=$(( UPDATE_GUARD_MIN * 60 ))
            log "сторож обновления потерян (перезагрузка) — взвожу заново на $(( (left + 59) / 60 )) мин"
            update_guard_arm $(( (left + 59) / 60 )) && return 0
            warn "сторож обновления не взведён заново (systemd-run) — решаю сейчас"
            update_guard_rollback "$ver" "$prev" nostart || true
            return 0 ;;
    esac
    update_guard_rollback "$ver" "$prev"
}

update_running_stale_drop() {  # конец запуска службы хоста: отметка работающего установщика при свободном замке установки — прочь
    # Отметку с pid кладёт замок; обрыв питания посреди установщика (распаковка, сборка ядра — минуты, до
    # плана возврата) оставляет её с мёртвым pid, а после загрузки тот же pid может оказаться у живого
    # процесса — служба хоста считала бы установку идущей и не брала бы ни заданий, ни обновления. Живой
    # установщик держит замок — тогда отметка цела
    [[ -f "$UPDATE_RUNNING" ]] || return 0
    [[ "${UPDATE_LOCK_MINE:-0}" == "1" ]] || update_lock -n || return 0
    update_mark_clear
}

update_marks_part_drop() {  # конец запуска службы хоста: недописанные временные файлы отметок при свободном замке — прочь
    # Отметку второй половины, сторожа и журнал возврата пишут временным файлом и переименованием; обрыв
    # между ними оставляет `*.part`, который ничего не значит (действует только имя без него). Живой
    # установщик держит замок — тогда файл его, и он цел
    [[ -e "$UPDATE_POST.part" || -e "$UPDATE_GUARD.part" || -e "$PREV_RETURN.part" ]] || return 0
    [[ "${UPDATE_LOCK_MINE:-0}" == "1" ]] || update_lock -n || return 0
    rm -f "$UPDATE_POST.part" "$UPDATE_GUARD.part" "$PREV_RETURN.part"
}

parts_paused_left() {  # конец ExecStartPre службы хоста: агент и бот, которых остановил прерванный откат, — снова, не дожидаясь
    # Откат из запуска службы хоста, убитый по сроку между остановом и запуском частей, оставил их
    # стоять (признак — parts_pause); прошёл ли этот запуск откат сам, решать не нужно — снятый
    # признак значит, что части уже подняты. Под замком: идущие обновление или откат поднимут их сами
    [[ -f "$PARTS_PAUSE_FILE" ]] || return 0
    [[ "${UPDATE_LOCK_MINE:-0}" == "1" ]] || update_lock -n || return 0
    log "агент и бот остановлены прерванным откатом — запускаю"
    parts_start --no-block
    return 0
}

cmd_update_settle() {  # awg-bot __update_settle — ExecStopPost= юнитов обновления, отката набора и сторожа: хост — как после загрузки
    # Установщик, убитый посреди дела (нехватка памяти, kill -9, KILL по сроку останова), своей ловушки не
    # исполнил: план возврата или отметка второй половины лежат, а службы стоят — запустить их до
    # перезагрузки некому, и шлюз молчал бы, пока к нему не придут. Здесь — то же, что сделала бы загрузка:
    # лежит план или отметка — служба хоста перезапускается, и её запуск (__update_guard --start) доводит
    # возврат и поднимает агента и бота; иначе стоящее — запуск (агент поднимает и службу хоста: Wants=).
    # Исход установщика не разбирается: дошедший до конца ничего не оставляет, и всё уже работает. Ловушка,
    # не вернувшая прежний код, оставляет план: перезапуск службы хоста — одна попытка возврата сразу, не
    # вышло — запуск снимает себя, службы стоят. Замок установки — на время решения; держит его другой
    # дольше 30 с — установку ведёт он, и службы — его
    require_root
    if ! update_lock -w 30; then
        warn "замок установки занят — службы поднимет тот, кто ведёт установку"
        return 0
    fi
    if [[ -f "$PREV_RETURN" || -f "$UPDATE_POST" ]]; then
        warn "установщик вышел посреди дела (${SERVICE_RESULT:-?}) — перезапускаю службу хоста: она вернёт прежнюю версию"
        # запуск службы хоста берёт замок сам: держать его дальше — значит отдать доводку следующему запуску
        update_unlock
        systemctl restart --no-block "$CORE_SERVICE" 2>/dev/null \
            || warn "служба хоста ($CORE_SERVICE) не перезапущена — прежнюю версию вернёт перезагрузка или sudo systemctl start $CORE_SERVICE"
        return 0
    fi
    if ! parts_up; then
        warn "агент и бот стоят после установщика (${SERVICE_RESULT:-?}) — запускаю"
        parts_start --no-block
    elif ! systemctl is-active --quiet "$CORE_SERVICE" 2>/dev/null; then
        warn "служба хоста стоит после установщика (${SERVICE_RESULT:-?}) — запускаю"
        systemctl start --no-block "$CORE_SERVICE" 2>/dev/null || true
    fi
    return 0
}
