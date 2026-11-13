# install/lib/rollback.sh — часть awg-bot.sh: снимок данных перед переходом
# через версию совместимости или шагом схемы базы, возврат на прежнюю версию
# (`rollback`, `rollback --force`, `rollback --forget`), уборка снимка по сроку
# (`__prev_data_sweep`) и архив последнего выпуска для набора шлюза.
#
# Не запускается сам: awg-bot.sh читает его при разборе вслед за update.sh —
# пути, утилиты, замок установки, сторож и удержание набора — оттуда.
#
# Снимок. Два обновления данные назад не отдают (prev_data_why):
#   - с версии ниже COMPAT_FLOOR нового кода — новый код переписывает базу,
#     настройки и юниты так, что прежний их не прочтёт;
#   - с номером схемы базы у нового кода (SCHEMA_STEP маяка awgbot/core/compat.py)
#     больше, чем у базы (PRAGMA user_version), — какой бы ни была версия: первый
#     старт агента переделает базу односторонним шагом. Номер схемы читается при
#     остановленных службах, только на чтение; файла базы нет (или в нём ни
#     одной таблицы) — снимок всё равно снимается: базу создаст новая версия её схемой, и
#     возврат её уберёт; база не читается — обновление отменяется (ловушка
#     второй половины возвращает прежнюю версию), а не идёт без снимка.
# Вторая половина обновления (она исполняется новым скриптом, службы стоят)
# первым делом — до сборки окружения, юнитов и запуска — кладёт в
# $INSTALL_DIR/.prev-data:
#   db/     файлы базы из $DATA_DIR (*.db и *.db-*)
#   etc/    $ETC_DIR целиком (conf, env, awg.state)
#   units/  юниты, которые новая версия перепишет (prev_data_units)
#   awg/    каталог конфигов AWG целиком (prev_data_awg_dir: интерфейсы с
#           пользователями, линки шлюзов и пары, на шлюзе — аплинк и линк)
#   gw/     сервер: выданные стороны линков шлюзов ($GW_SIDES_DIR/gw-*.conf*)
#   host/   файлы настроек хоста, которыми владеет продукт (prev_host_files в
#           prevetc.sh: резолверы, пересылка пакетов, таблица файервола)
#   meta    PREV= (прежняя версия), VERSION= (новая), AT= (секунды эпохи),
#           AWGDIR= (каталог конфигов AWG), GWSIDES=1 (стороны шлюзов сняты),
#           по строке «UNIT=<юнит> <включён> <активен>» на каждый включённый
#           или активный юнит интерфейса, IFUPS=1 и «IFUP=<имя>» на интерфейсы
#           каталога в ядре, «HOST=<раздел> <1|0>» на разделы host/,
#           по строке «SHA=<sha256> <путь внутри снимка>» на каждый файл;
#           после фиксации — ENV= (прежнее окружение) и DONE= (когда)
#   code/   прежний код — после фиксации обновления (до неё он в .prev-code
#           под сторожем или в .hold-code под удержанием набора)
# Каталог 0700, файлы пишутся под umask 077 — снимок несёт секреты из env.
# Места не хватает или копирование отказало — отказ (die): ловушка второй
# половины возвращает прежние код и окружение и поднимает сервис; на хосте к
# этому моменту ничего, кроме кода и ссылки venv, не менялось.
#
# Возврат (prev_data_stage и prev_data_put; их зовут `rollback`, сторож
# обновления, откат набора, ловушка второй половины и возврат после перезагрузки
# посреди неё) приводит хост в согласованное состояние, а не только кладёт
# файлы. Сначала всё прежнее ложится рядом (prev_data_stage) — ДО остановки
# служб и подмены кода: отказ раскладки (место, права, битый снимок) — отказ
# всего возврата, новая версия остаётся над своей базой, снимок и прежний код
# целы. Затем (prev_data_put, прежний код уже на месте) юниты интерфейсов, которых на момент снимка не было,
# останавливаются и снимаются с автозагрузки (интерфейсы сервера, стоящие в ядре
# мимо юнита, — вниз), файлы заменяются (лишние конфиги AWG, стороны шлюзов и
# файлы настроек хоста по шаблонам перечня — прочь), бывшие включёнными и
# активными юниты включаются и запускаются (работавший без интерфейса —
# перезапускается), интерфейсы с изменившимся конфигом приводятся к нему
# (syncconf или перезапуск юнита), службы с вернувшимися настройками хоста
# перезапускаются, в возвращённые настройки сервера пишется
# фактический порт sshd, из возвращённой базы вычищаются отметки пары серверов
# и приводятся отметки обновления, с которого её сняли (prevupd.sh);
# юниты приложения и daemon-reload — последним шагом (иначе ждавший запуска бот
# прежней версии стартовал бы посреди возврата). Гостевой экземпляр и зону
# резерва пути возврата снимают раньше, до подмены кода (prev_zone_drop).
# Подробности и доводы — в соседних частях prevhost.sh и prevzone.sh. Перевод остального
# состояния к виду версии без службы хоста (таблицы, журнал транзакции аплинка
# шлюза, каталог состояния службы хоста) — core_state_to_legacy в update.sh.
#
# Снимок с meta и без code/ — «ждёт фиксации»: его данные возвращают сторож
# обновления и откат набора. С code/ — «зафиксирован»: хранится
# PREV_DATA_DAYS дней от фиксации или до следующего обновления; возвращает
# его только `awg-bot rollback`.

PREV_DATA="$INSTALL_DIR/.prev-data"
PREV_DATA_DAYS=7                                 # срок после фиксации обновления
PREV_DATA_SPARE_KB=16384                         # сколько должно остаться свободным сверх снимка
PREV_DATA_NEW=0                                  # снимок снят этим прогоном второй половины (ловушке)
RELEASE_DIR="$INSTALL_DIR/.release"              # awg-bot.tgz, awg-bot.tgz.sig, version — пара последнего выпуска
PD_CODE=""; PD_ENV=""; PD_BAD=""

prev_data_get() {  # prev_data_get КЛЮЧ → первое значение ключа в meta снимка; нет — пусто
    # первая строка — не конвейером в head: под pipefail ранний выход head роняет sed
    local v
    [[ -f "${PREV_DATA:-}/meta" ]] || return 0
    v="$(sed -nE "s/^$1=(.*)$/\1/p" "$PREV_DATA/meta")" || v=""
    [[ -z "$v" ]] || printf '%s\n' "${v%%$'\n'*}"
}
prev_data_now() { date +%s; }
prev_data_when() {  # prev_data_when СЕКУНДЫ → «дд.мм чч:мм», год («дд.мм.гг чч:мм») — только не текущий
    local year now fmt='+%d.%m %H:%M'
    year="$(date -d "@$1" '+%Y' 2>/dev/null || date -r "$1" '+%Y' 2>/dev/null)" || year=""
    now="$(prev_data_now)"
    now="$(date -d "@$now" '+%Y' 2>/dev/null || date -r "$now" '+%Y' 2>/dev/null)" || now=""
    if [[ -z "$year" || "$year" != "$now" ]]; then fmt='+%d.%m.%y %H:%M'; fi
    date -d "@$1" "$fmt" 2>/dev/null || date -r "$1" "$fmt" 2>/dev/null || printf '%s' "$1"
}
prev_data_for() {  # prev_data_for ВЕРСИЯ — 0: целый снимок (meta записана последней) снят с этой версии
    [[ -n "${1:-}" && -f "${PREV_DATA:-}/meta" && "$(prev_data_get PREV)" == "$1" ]]
}
prev_data_sealed() { [[ -f "${PREV_DATA:-}/meta" && -d "$PREV_DATA/code" ]]; }   # обновление зафиксировано
prev_data_units() { printf '%s\n' "$UNIT_PATH" "$CORE_UNIT_PATH"; }             # юниты, которые пишет install_unit
prev_data_db_files() {  # файлы базы в $DATA_DIR, по строке (тот же набор, что снимает wipe)
    local f
    for f in "$DATA_DIR"/*.db "$DATA_DIR"/*.db-*; do
        if [[ -f "$f" ]]; then printf '%s\n' "$f"; fi
    done
}
prev_data_expired() {  # 0 — зафиксированный снимок старше срока
    prev_data_sealed || return 1
    local done_at; done_at="$(prev_data_get DONE)"
    # не число — не срок: по испорченной отметке путь назад не убираем (уберёт следующее обновление)
    [[ "$done_at" =~ ^[0-9]{1,12}$ ]] || return 1
    (( $(prev_data_now) - done_at >= PREV_DATA_DAYS * 86400 ))
}
prev_data_drop() {  # prev_data_drop ПРИЧИНА — снимок прочь (с прежним кодом в нём; его окружение снимет venv_prune)
    [[ -d "${PREV_DATA:-}" ]] || return 0
    local prev; prev="$(prev_data_get PREV)"
    rm -rf "$PREV_DATA"
    log "снимок данных v${prev:-?} убран: $1"
}

prev_data_copy() {  # prev_data_copy PREV NEW — сам снимок; 1 — не лёг (каталог убирает вызвавший)
    # В подоболочке: umask только на время снимка. Проверка каждого шага —
    # явная: функция зовётся под «if !», где set -e не действует.
    (
        umask 077
        mkdir -p "$PREV_DATA/db" "$PREV_DATA/units" || exit 1
        chmod 700 "$PREV_DATA" || exit 1
        # списки — целиком до разбора: цикл выходит на первом отказе, а писатель в
        # закрытый канал под systemd печатает «Broken pipe» (prevetc.sh, ph_entry)
        dbf="$(prev_data_db_files)" || exit 1
        if [[ -n "$dbf" ]]; then
            while IFS= read -r f; do
                cp -a "$f" "$PREV_DATA/db/" || exit 1
            done <<< "$dbf"
        fi
        # каталог настроек — копией самого каталога: его режим и владелец вернутся вместе с содержимым
        if [[ -d "$ETC_DIR" ]]; then
            cp -a "$ETC_DIR" "$PREV_DATA/etc" || exit 1
        else
            mkdir -p "$PREV_DATA/etc" || exit 1
        fi
        for u in $(prev_data_units); do
            if [[ -f "$u" ]]; then cp -a "$u" "$PREV_DATA/units/" || exit 1; fi
        done
        # конфиги AWG и стороны шлюзов: без них возвращённая база разойдётся с хостом (prevhost.sh)
        awg="$(prev_data_awg_dir)" || exit 1
        mkdir -p "$PREV_DATA/awg" "$PREV_DATA/gw" || exit 1
        if [[ -d "$awg" ]]; then cp -a "$awg"/. "$PREV_DATA/awg"/ || exit 1; fi
        sides=0
        if ! is_gateway_role; then
            sides=1
            for f in "$GW_SIDES_DIR"/gw-*.conf*; do
                if [[ -f "$f" ]]; then cp -a "$f" "$PREV_DATA/gw/" || exit 1; fi
            done
        fi
        ifaces="$(iface_unit_candidates "$awg" | iface_units_state)" || exit 1
        kernel="$(iface_kernel_state "$awg")" || exit 1
        hostm="$(prev_host_copy)" || exit 1
        snapf="$(cd "$PREV_DATA" && find db etc units awg gw host -type f | LC_ALL=C sort)" || exit 1
        sums="$(cd "$PREV_DATA" && while IFS= read -r f; do
                    [[ -n "$f" ]] || continue
                    s="$(sha256sum "$f" | awk '{print $1}')"
                    [[ "$s" =~ ^[0-9a-f]{64}$ ]] || exit 1
                    printf 'SHA=%s %s\n' "$s" "$f"
                done <<< "$snapf")" || exit 1
        # meta — последней и переименованием: снимок без неё снимком не считается
        { printf 'PREV=%s\nVERSION=%s\nAT=%s\nAWGDIR=%s\n' "$1" "$2" "$(prev_data_now)" "$awg"
          if [[ "$sides" -eq 1 ]]; then printf 'GWSIDES=1\n'; fi
          if [[ -n "$ifaces" ]]; then printf '%s\n' "$ifaces"; fi
          if [[ -n "$kernel" ]]; then printf '%s\n' "$kernel"; fi
          if [[ -n "$hostm" ]]; then printf '%s\n' "$hostm"; fi
          if [[ -n "$sums" ]]; then printf '%s\n' "$sums"; fi; } > "$PREV_DATA/meta.part" || exit 1
        mv "$PREV_DATA/meta.part" "$PREV_DATA/meta" || exit 1
    )
}

UPDATE_DATA_WHY=""                               # почему этот прогон снимает снимок: floor | schema; пусто — не снимает
UPDATE_DATA_NODB=0                               # 1 — при шаге схемы базы нет (или в файле ни одной таблицы)
prev_data_why() {  # prev_data_why WIPE → UPDATE_DATA_WHY, UPDATE_DATA_NODB; схема базы не прочитана — die (ловушка вернёт прежнюю версию)
    # floor — прежняя версия ниже версии совместимости нового кода; schema —
    # номер схемы базы у нового кода больше, чем у базы: первый старт переделает
    # её одним шагом без пути назад, и прежний код её уже не прочтёт. Службы
    # стоят — номер схемы до старта никто не сдвинет.
    local step
    UPDATE_DATA_WHY=""; UPDATE_DATA_NODB=0
    if update_crosses_floor; then UPDATE_DATA_WHY=floor; return 0; fi
    # wipe: данных после обновления не будет — шаг схемы не повод их снимать
    [[ "${1:-0}" -ne 1 ]] || return 0
    [[ -n "${AWG_UPDATE_PREV:-}" && -d "$AWG_UPDATE_PREV" ]] || return 0
    step="$(schema_step)"
    (( step > 0 )) || return 0
    # Базы нет — первый старт создаст её сразу новой схемы, и прежний код её уже
    # не прочтёт: снимок нужен и тут (раздел базы в нём пуст) — возврат уберёт
    # созданную базу, и прежний код стартует с чистого листа, как без обновления
    if [[ ! -f "$DATA_DIR/bot.db" ]]; then UPDATE_DATA_WHY=schema; UPDATE_DATA_NODB=1; return 0; fi
    db_schema_read \
        || die "схема базы $DATA_DIR/bot.db не прочитана ($DB_SCHEMA_WHY) — не узнать, нужен ли снимок данных: обновление отменено, возвращаю прежнюю версию"
    # файл без единой таблицы — та же «базы нет»: его оставило открытие, а не прежний код
    if (( DB_TABLES == 0 )); then UPDATE_DATA_WHY=schema; UPDATE_DATA_NODB=1; return 0; fi
    if (( step > DB_SCHEMA )); then UPDATE_DATA_WHY=schema; fi
    return 0
}

prev_data_take() {  # снимок перед переходом через версию совместимости или шагом схемы базы; отказ — die (ловушка вернёт прежнюю версию)
    local prev new need avail awg f
    prev="$(tree_version "$AWG_UPDATE_PREV")"; new="$(tree_version "$INSTALL_DIR")"
    if [[ "$UPDATE_DATA_WHY" == "schema" && "$UPDATE_DATA_NODB" == "1" ]]; then
        warn "базы данных ещё нет, а v$new создаст её такой, что v$prev её не прочтёт: сохраняю снимок данных в $PREV_DATA — откат только командой awg-bot rollback, база, созданная после обновления, при откате убирается"
    elif [[ "$UPDATE_DATA_WHY" == "schema" ]]; then
        warn "v$new переделает базу данных так, что v$prev её больше не прочтёт: сохраняю снимок данных в $PREV_DATA — откат только командой awg-bot rollback, изменения после обновления при откате теряются"
    else
        warn "v$new несовместима назад с v$prev: сохраняю снимок данных в $PREV_DATA — откат только командой awg-bot rollback, изменения после обновления при откате теряются"
    fi
    command -v sha256sum >/dev/null 2>&1 \
        || die "снимок данных не снять: нет sha256sum — обновление отменено, возвращаю прежнюю версию"
    awg="$(prev_data_awg_dir)" \
        || die "снимок данных не снять: awg.conf_dir в $CONF_DIR/app.yaml не по форме — обновление отменено, возвращаю прежнюю версию"
    rm -rf "$PREV_DATA"
    # Место — до копирования: база бывает в сотни мегабайт, а раздел с кодом мал.
    # Первая половина (прежним скриптом) этого не проверяла — проверка здесь.
    need="$( { du -sk "$ETC_DIR" 2>/dev/null || true
               du -sk "$awg" 2>/dev/null || true
               if ! is_gateway_role; then
                   for f in "$GW_SIDES_DIR"/gw-*.conf*; do
                       if [[ -f "$f" ]]; then du -sk "$f" 2>/dev/null || true; fi
                   done
               fi
               prev_data_db_files | while IFS= read -r f; do du -sk "$f" 2>/dev/null || true; done
               prev_host_du
             } | awk '{ s += $1 } END { print s + 0 }')"
    avail="$(df -Pk "$INSTALL_DIR" 2>/dev/null | awk 'NR == 2 { print $4 }')" || avail=""
    [[ "$need" =~ ^[0-9]+$ && "$avail" =~ ^[0-9]+$ ]] \
        || die "снимок данных не снять: свободное место в $INSTALL_DIR не определено — обновление отменено, возвращаю прежнюю версию"
    if (( avail < need + PREV_DATA_SPARE_KB )); then
        die "для снимка данных не хватает места в $INSTALL_DIR: нужно $(( (need + PREV_DATA_SPARE_KB + 1023) / 1024 )) МБ, свободно $(( avail / 1024 )) МБ — обновление отменено, возвращаю прежнюю версию"
    fi
    if ! prev_data_copy "$prev" "$new"; then
        rm -rf "$PREV_DATA"
        die "снимок данных не снят (копирование отказало) — обновление отменено, возвращаю прежнюю версию"
    fi
    PREV_DATA_NEW=1
    ok "снимок данных v$prev сохранён: $PREV_DATA"
}

prev_data_begin() {  # prev_data_begin WIPE — первой строкой второй половины: прежний снимок прочь, новый — при переходе или шаге схемы
    local wipe="${1:-0}"
    # причина — до того, как прежний снимок уйдёт: схема не прочиталась — отказ, на хосте ничего не тронуто
    prev_data_why "$wipe"
    if [[ -d "$PREV_DATA" ]]; then
        # Следующая ступень того же набора: удержание держит самое первое прежнее,
        # и снимок его данных остаётся при нём до фиксации или отката набора.
        # Ступень, которой нужен свой снимок, снимает и прежний: откат набора
        # вернул бы первое прежнее на базу, переделанную после его снимка
        if [[ "$wipe" -ne 1 && -z "$UPDATE_DATA_WHY" && "$(hold_id)" != "0" && -f "$UPDATE_HOLD_FILE" && -d "$UPDATE_HOLD_CODE" \
              && "$(hold_get RUN)" == "$(hold_id)" ]] && ! prev_data_sealed && prev_data_for "$(hold_get PREV)"; then
            log "снимок данных v$(prev_data_get PREV) остаётся при удержании набора"
        else
            prev_data_drop "новое обновление"
        fi
    fi
    # wipe — данные удаляются по запросу: их копия под кодом противоречила бы ему
    if [[ -n "$UPDATE_DATA_WHY" && "$wipe" -ne 1 ]]; then prev_data_take; fi
    return 0
}

prev_data_verify() {  # 0 — файлы снимка на месте и сошлись с meta; 1 — нет, PD_BAD — на чём
    PD_BAD=""
    local line sum f got
    if [[ ! -f "$PREV_DATA/meta" ]]; then PD_BAD="meta"; return 1; fi
    while IFS= read -r line; do
        case "$line" in SHA=*) ;; *) continue ;; esac
        line="${line#SHA=}"; sum="${line%% *}"; f="${line#* }"
        got="$(sha256sum "$PREV_DATA/$f" 2>/dev/null | awk '{print $1}')" || got=""
        if [[ -z "$got" || "$got" != "$sum" ]]; then PD_BAD="$f"; return 1; fi
    done < "$PREV_DATA/meta"
    # Возврат убирает из каталога конфигов AWG всё, чего нет в снимке: снимок,
    # назвавший каталог и потерявший свою копию, оставил бы хост без конфигов
    if [[ -n "$(prev_data_get AWGDIR)" && ! -d "$PREV_DATA/awg" ]]; then PD_BAD="awg"; return 1; fi
    if [[ "$(prev_data_get GWSIDES)" == "1" && ! -d "$PREV_DATA/gw" ]]; then PD_BAD="gw"; return 1; fi
    prev_host_verify
}

PD_STAGED=0; PD_STAGE_RC=0; PD_AWG=""
PD_STAGE_DB=""; PD_STAGE_ETC=""; PD_STAGE_AWG=""; PD_STAGE_GW=""
prev_data_stage() {  # всё из снимка — РЯДОМ с местом, до подмены кода; 1 — не легло (нынешнее не тронуто, «рядом» убрано)
    # Возврат со снимком начинается здесь, а не с подмены кода: отказ раскладки
    # (кончилось место — снимку нужен ещё один полный экземпляр базы и настроек,
    # права, битый снимок) отменяет весь возврат, пока на хосте всё нынешнее:
    # код, окружение, базу и настройки новой версии никто не трогал, снимок и
    # прежний код целы — возврат повторяется, когда место освободят. Прежний код
    # над базой новой версии не стартует никогда.
    local awg sides
    PD_STAGED=0; PD_STAGE_RC=0; PD_AWG=""
    PD_STAGE_DB=""; PD_STAGE_ETC=""; PD_STAGE_AWG=""; PD_STAGE_GW=""
    awg="$(prev_data_get AWGDIR)"; sides="$(prev_data_get GWSIDES)"
    # Каталог назван в meta, а sha256 её не покрывает: не по форме — конфиги AWG не трогаем вовсе
    if [[ -n "$awg" ]] && ! prev_data_dir_ok "$awg"; then
        warn "каталог конфигов AWG в снимке данных не по форме ($awg) — конфиги AWG не возвращены"
        awg=""; PD_STAGE_RC=1
    fi
    # Сначала всё прежнее ложится РЯДОМ, и только потом нынешнее уходит: отказ копирования
    # (кончилось место) не должен оставить хост без базы и настроек — ни прежних, ни нынешних.
    mkdir -p "$DATA_DIR" "$ETC_DIR"
    PD_STAGE_DB="$DATA_DIR/.prev-data-in.$$"; PD_STAGE_ETC="$(dirname "$ETC_DIR")/.$(basename "$ETC_DIR").prev-data-in.$$"
    if [[ -n "$awg" ]]; then PD_STAGE_AWG="$(dirname "$awg")/.$(basename "$awg").prev-data-in.$$"; fi
    if [[ "$sides" == "1" ]]; then PD_STAGE_GW="$GW_SIDES_DIR/.gw-prev-data-in.$$"; fi
    PD_AWG="$awg"
    prev_data_unstage_dirs
    if ! { mkdir -m 700 "$PD_STAGE_DB" && mkdir -m 700 "$PD_STAGE_ETC" \
           && { [[ ! -d "$PREV_DATA/db" ]] || cp -a "$PREV_DATA/db"/. "$PD_STAGE_DB"/; } \
           && cp -a "$PREV_DATA/etc"/. "$PD_STAGE_ETC"/ \
           && { [[ -z "$PD_STAGE_AWG" ]] || { mkdir -p "$awg" && mkdir -m 700 "$PD_STAGE_AWG" && cp -a "$PREV_DATA/awg"/. "$PD_STAGE_AWG"/; }; } \
           && { [[ -z "$PD_STAGE_GW" ]] || { mkdir -p "$GW_SIDES_DIR" && mkdir -m 700 "$PD_STAGE_GW" && cp -a "$PREV_DATA/gw"/. "$PD_STAGE_GW"/; }; }; }; then
        prev_data_unstage_dirs
        return 1                                   # нынешнее не тронуто
    fi
    if ! prev_host_stage; then
        prev_host_unstage
        prev_data_unstage_dirs
        return 1
    fi
    PD_STAGED=1
    return 0
}
prev_data_unstage_dirs() {  # каталоги «рядом» базы, настроек, конфигов AWG и сторон шлюзов — прочь
    rm -rf ${PD_STAGE_DB:+"$PD_STAGE_DB"} ${PD_STAGE_ETC:+"$PD_STAGE_ETC"} ${PD_STAGE_AWG:+"$PD_STAGE_AWG"} \
        ${PD_STAGE_GW:+"$PD_STAGE_GW"}
}
prev_data_unstage() {  # возврат отменён после раскладки (прежний код неполон): всё «рядом» — прочь, нынешнее не тронуто
    [[ "${PD_STAGED:-0}" == "1" ]] || return 0
    prev_host_unstage
    prev_data_unstage_dirs
    PD_STAGED=0
}
prev_data_stage_refused() {  # строка причины отказа раскладки — одна на все пути возврата
    printf '%s' "данные снимка не легли рядом с нынешними (копирование отказало — проверь свободное место в $DATA_DIR и $(dirname "$ETC_DIR"))"
}

prev_data_put() {  # prev_data_put [КАК_С_ОБНОВЛЕНИЕМ] — после prev_data_stage: нынешнее прочь, разложенное на место, хост — к нему (службы стоят); 1 — легло не всё
    # КАК_С_ОБНОВЛЕНИЕМ — что возвращённая база знает об обновлении, с которого её сняли
    # (prev_data_updates_settle): пусто — как есть (ловушка второй половины: итог
    # «не обновился» и есть правда), pending — без отметки ожидания итога (сторож:
    # исход называет метка отката), none — обновления нет (`awg-bot rollback`),
    # carry — ход набора нынешней базы (откат набора: итог — причина набора)
    local how="${1:-}"
    local f rc="$PD_STAGE_RC" awg="$PD_AWG" stage_db="$PD_STAGE_DB" stage_etc="$PD_STAGE_ETC" stage_awg="$PD_STAGE_AWG"
    local stage_gw="$PD_STAGE_GW" changed=""
    PD_STAGED=0
    # Юниты интерфейсов, которых на момент снимка не было, — стоп до замены файлов
    # (остановке нужен нынешний конфиг); какие конфиги вернутся другими — тоже до неё
    if [[ -n "$stage_awg" ]]; then
        changed="$(iface_conf_changed "$awg" "$stage_awg")" || changed=""
        iface_units_drop_extra "$awg" "$stage_awg"
        iface_kernel_drop_extra "$awg"
    fi
    # база: нынешние файлы прочь (хвост -wal новой версии поверх прежней базы её испортил бы)
    prev_data_db_files | while IFS= read -r f; do rm -f "$f"; done || true
    for f in "$stage_db"/* "$stage_db"/.[!.]*; do
        if [[ -e "$f" ]]; then mv -f "$f" "$DATA_DIR/" || rc=1; fi
    done
    rmdir "$stage_db" 2>/dev/null || true
    # настройки — целиком: файлы, досеянные новой версией, прежней не нужны
    find "$ETC_DIR" -mindepth 1 -maxdepth 1 -exec rm -rf {} + 2>/dev/null || true
    for f in "$stage_etc"/* "$stage_etc"/.[!.]*; do
        if [[ -e "$f" ]]; then mv -f "$f" "$ETC_DIR/" || rc=1; fi
    done
    rmdir "$stage_etc" 2>/dev/null || true
    # конфиги AWG — целиком: интерфейс, заведённый после обновления, возвращённой базе незнаком
    if [[ -n "$stage_awg" ]]; then
        find "$awg" -mindepth 1 -maxdepth 1 -exec rm -rf {} + 2>/dev/null || true
        for f in "$stage_awg"/* "$stage_awg"/.[!.]*; do
            if [[ -e "$f" || -L "$f" ]]; then mv -f "$f" "$awg/" || rc=1; fi
        done
        rmdir "$stage_awg" 2>/dev/null || true
    fi
    # выданные стороны шлюзов: ключи линка в них — пара к конфигам линков из снимка
    if [[ -n "$stage_gw" ]]; then
        for f in "$GW_SIDES_DIR"/gw-*.conf*; do
            if [[ -f "$f" || -L "$f" ]]; then rm -f "$f"; fi
        done
        for f in "$stage_gw"/gw-*.conf*; do
            if [[ -e "$f" ]]; then mv -f "$f" "$GW_SIDES_DIR/" || rc=1; fi
        done
        rm -rf "$stage_gw"
    fi
    prev_host_put || rc=1                               # файлы настроек хоста: резолверы, sysctl, файервол
    # хост — к возвращённому: юниты интерфейсов и ядро, службы настроек хоста (после интерфейсов:
    # резолвер слушает их адреса), порт sshd в настройках, отметки пары в базе
    if [[ -n "$awg" ]]; then iface_units_settle "$awg" "$changed"; fi
    prev_host_apply
    prev_data_sshd_port
    prev_data_pair_strip
    prev_data_updates_settle "$how"
    # Юниты приложения и daemon-reload — последним шагом: подменённый юнит бота
    # прежней версии (без порядка «после службы хоста») ждавшее задание запуска
    # исполнило бы сразу — бот прочёл бы настройки до записи порта и открыл базу
    # до вычистки отметок пары и отметок обновления
    prev_units_put "$PREV_DATA/units" || rc=1           # юнита, которого в снимке нет, у прежней версии не было
    systemctl daemon-reload 2>/dev/null || true
    return "$rc"
}

prev_data_seal() {  # prev_data_seal КАТАЛОГ_КОДА [ОКРУЖЕНИЕ] — обновление зафиксировано: прежний код — в снимок, срок пошёл
    local code="$1" env="${2:-}"
    rm -rf "$PREV_DATA/code"
    if ! mv "$code" "$PREV_DATA/code"; then
        warn "прежний код не перенесён в снимок данных — снимок убран, awg-bot rollback недоступен"
        rm -rf "$PREV_DATA" "$code"
        return 0
    fi
    ( umask 077; printf 'ENV=%s\nDONE=%s\n' "$env" "$(prev_data_now)" >> "$PREV_DATA/meta" )
    log "снимок данных v$(prev_data_get PREV) хранится $PREV_DATA_DAYS дней или до следующего обновления: вернуться — awg-bot rollback, убрать раньше — awg-bot rollback --forget"
}

prev_data_source() {  # прежний код и окружение под снимок → PD_CODE, PD_ENV; 1 — кода нет
    PD_CODE=""; PD_ENV=""
    local prev; prev="$(prev_data_get PREV)"
    [[ -n "$prev" ]] || return 1
    if [[ -d "$PREV_DATA/code" ]]; then
        PD_CODE="$PREV_DATA/code"; PD_ENV="$(prev_data_get ENV)"
    elif [[ -f "$UPDATE_HOLD_FILE" && -d "$UPDATE_HOLD_CODE" && "$(hold_get PREV)" == "$prev" ]]; then
        PD_CODE="$UPDATE_HOLD_CODE"; PD_ENV="$(hold_get ENV)"
    elif [[ -d "$INSTALL_DIR/.prev-code" && "$(tree_version "$INSTALL_DIR/.prev-code")" == "$prev" ]]; then
        PD_CODE="$INSTALL_DIR/.prev-code"; PD_ENV="$(cat "$INSTALL_DIR/.venvs/.prev" 2>/dev/null || true)"
    else
        return 1
    fi
    return 0
}

# ── rollback: вернуться на версию до обновления со снимком данных ────────────
rollback_force_note() {  # rollback_force_note ВИД — что сломает откат занятого резервом сервера (вид причины — tools/rsvbusy.py --kind)
    case "$1" in
        away)  printf '%s' "всё, что изменилось у пользователей этого сервера на втором сервере, сюда не вернётся" ;;
        guest) printf '%s' "пользователи второго сервера, которых сейчас обслуживает этот сервер, потеряют связь" ;;
        wait)  printf '%s' "изменения, которых этот сервер ждёт от второго, потеряются" ;;
        *)     printf '%s' "состояние резерва на момент обновления не совпадёт с нынешним: пользователи пары могут потерять связь, изменения — потеряться" ;;
    esac
}

cmd_rollback() {  # rollback [--force] | rollback --forget
    require_root
    local force=0
    case "${1:-}" in
        "") ;;
        --force) force=1 ;;
        --forget) cmd_rollback_forget; return 0 ;;
        *) die "usage: awg-bot rollback [--force] | awg-bot rollback --forget" ;;
    esac
    [[ $# -le 1 ]] || die "usage: awg-bot rollback [--force] | awg-bot rollback --forget"
    [[ -f "$PREV_DATA/meta" ]] \
        || die "снимка данных прежней версии нет — возвращаться некуда. Снимок делает обновление через версию совместимости или с переделкой базы данных; хранится он $PREV_DATA_DAYS дней после обновления или до следующего обновления"
    local prev at typed=""
    prev="$(prev_data_get PREV)"; at="$(prev_data_get AT)"
    if prev_data_expired; then
        update_lock -n || die "уже идёт обновление, фиксация или откат — дождись их конца"
        prev_data_drop "прошло $PREV_DATA_DAYS дней после обновления"
        venv_prune
        rm -f "$DATA_DIR/update-running"
        die "снимок данных v$prev старше $PREV_DATA_DAYS дней — убран, вернуться на v$prev больше нельзя"
    fi
    prev_data_source \
        || die "снимок данных v$prev есть, а прежнего кода нет — откат невозможен. Убрать снимок: awg-bot rollback --forget"
    # Сервер занят резервом (свои пользователи у второго сервера, его пользователи
    # здесь, ждём его правки) — отказ с причиной: снимок снят, когда все были у
    # себя, и откат вернул бы это состояние поверх нынешнего. Обход — только
    # --force и только вторым, отдельным согласием ниже. С --force состояния второго
    # сервера сторож не ждёт: человек уже решил откатывать, и причину скажет вторым согласием.
    if [[ "$force" -eq 1 ]]; then reserve_busy_guard "откат" ask nowait; else reserve_busy_guard "откат" ask; fi
    if [[ -n "$RSV_BUSY_WHY" && "$force" -ne 1 ]]; then
        die "откат сейчас невозможен: $RSV_BUSY_WHY. Откатить всё равно — awg-bot rollback --force (скажет, что при этом сломается, и спросит отдельно). Ничего не менялось"
    fi
    # Согласие — только человека за терминалом и только набранным словом: откат
    # стирает всё, что случилось после обновления, и ответ по умолчанию (Enter,
    # труба, сценарий от root) означал бы потерю данных без чьего-либо решения.
    update_stdin_tty || die "откат — только из терминала: подтвердить некому (stdin не терминал). Ничего не менялось"
    warn "возвращаю v$prev и данные на момент обновления ($(prev_data_when "$at")) — всё, что изменилось после (новые профили, сроки, трафик, настройки), пропадёт"
    # пара серверов после отката останется, а резерв может перестать работать — до набора слова
    reserve_after_note "$(tree_version "$PD_CODE")" "$(compat_floor "$PD_CODE")"
    if [[ -n "$RSV_AFTER" ]]; then warn "$RSV_AFTER"; fi
    read -r -p "Для подтверждения набери rollback: " typed || typed=""
    [[ "$typed" == "rollback" ]] || die "слово не совпало — откат отменён, ничего не менялось"
    if [[ -n "$RSV_BUSY_WHY" ]]; then
        # Второе согласие — фразой, а не тем же словом: первое было про потерю
        # своих изменений, это — про пользователей пары, и одно не должно
        # сойти за другое по привычке.
        warn "сервер занят резервом: $RSV_BUSY_WHY"
        warn "откат с --force пройдёт всё равно, и $(rollback_force_note "$RSV_BUSY_KIND")"
        typed=""
        read -r -p "Для подтверждения набери force rollback: " typed || typed=""
        [[ "$typed" == "force rollback" ]] || die "фраза не совпала — откат отменён, ничего не менялось"
        log "rollback: --force, root, сервер занят резервом (${RSV_BUSY_KIND:-?})"
    fi
    update_lock -n || die "уже идёт обновление, фиксация или откат — дождись их конца"
    trap 'rm -f "$DATA_DIR/update-running"' EXIT
    # под замком — заново: пока ждали слово, сторож или следующее обновление могли решить своё
    [[ -f "$PREV_DATA/meta" && "$(prev_data_get PREV)" == "$prev" ]] && prev_data_source \
        || die "снимок данных v$prev за это время убран — откат отменён, ничего не менялось"
    prev_data_verify \
        || die "снимок данных повреждён (не сошёлся с записанным sha256: $PD_BAD) — откат отменён, ничего не менялось"
    # данные снимка — рядом с нынешними ДО остановки и подмены кода: не легли — новая версия работает дальше
    prev_data_stage || die "$(prev_data_stage_refused) — откат отменён, ничего не менялось"
    local code="$PD_CODE" env="$PD_ENV" rc=0
    log "откат: v$(tree_version "$INSTALL_DIR") → v$prev"
    update_guard_disarm                    # неподтверждённое обновление решать больше некому
    systemctl stop "$SERVICE" 2>/dev/null || true
    prev_zone_drop "$code"                 # гость и зона резерва — до подмены кода, пока служба хоста жива
    core_stop
    if ! restore_prev_code "$code" nounits; then        # юниты вернёт снимок (prev_data_put ниже)
        prev_data_unstage
        systemctl start "$SERVICE" 2>/dev/null || true
        die "прежний код неполон — откат отменён, сервис поднят на текущей версии"
    fi
    rm -rf "$INSTALL_DIR/.prev-code" "$UPDATE_HOLD_CODE"     # источник перенесён — прочие копии прежнего прочь
    rm -f "$UPDATE_HOLD_FILE" "$UPDATE_OK"
    if [[ -n "$env" ]]; then
        printf '%s\n' "$env" > "$INSTALL_DIR/.venvs/.prev"
        venv_rollback
    fi
    prev_data_put none || rc=1                       # намеренный возврат: в возвращённой базе обновления нет
    if [[ "$rc" -eq 0 ]]; then
        rm -rf "$PREV_DATA"
    else
        warn "данные из снимка легли не полностью — снимок оставлен в $PREV_DATA: проверь $ETC_DIR и $DATA_DIR"
    fi
    venv_prune
    systemctl start "$SERVICE" 2>/dev/null || true
    if systemctl is-active --quiet "$SERVICE"; then
        ok "готово: службы прежней версии v$prev запущены"
    else
        warn "v$prev возвращена, но $SERVICE не активен — journalctl -u $SERVICE -e -o short-iso"
    fi
}

cmd_rollback_forget() {  # rollback --forget — снимок прочь: пути назад больше нет
    [[ -d "$PREV_DATA" ]] || die "снимка данных прежней версии нет — убирать нечего"
    local prev; prev="$(prev_data_get PREV)"
    # до фиксации снимок — то, чем сторож и откат набора возвращают данные
    if ! prev_data_sealed && [[ -f "$UPDATE_GUARD" || -f "$UPDATE_HOLD_FILE" ]]; then
        die "обновление ещё не зафиксировано — снимок данных нужен для его отката; повтори после фиксации"
    fi
    # Необратимо — как и откат, только человеку за терминалом и только набранным
    # словом: сценарий от root или Enter по привычке не должны снимать путь назад
    update_stdin_tty || die "убрать снимок данных — только из терминала: подтвердить некому (stdin не терминал). Ничего не менялось"
    warn "убираю снимок данных v${prev:-?} — вернуться на v${prev:-?} после этого будет нельзя"
    local typed=""
    read -r -p "Для подтверждения набери forget: " typed || typed=""
    [[ "$typed" == "forget" ]] || die "слово не совпало — снимок не убран, ничего не менялось"
    update_lock -n || die "уже идёт обновление, фиксация или откат — дождись их конца"
    trap 'rm -f "$DATA_DIR/update-running"' EXIT
    # под замком — заново: пока ждали слово, следующее обновление могло снять свой снимок
    if [[ ! -d "$PREV_DATA" || "$(prev_data_get PREV)" != "$prev" ]] \
       || { ! prev_data_sealed && [[ -f "$UPDATE_GUARD" || -f "$UPDATE_HOLD_FILE" ]]; }; then
        die "снимок данных за это время сменился — ничего не менялось"
    fi
    rm -rf "$PREV_DATA"
    venv_prune                             # прежнее окружение держал только снимок
    rm -f "$DATA_DIR/update-running"
    ok "снимок данных v${prev:-?} убран — вернуться на v${prev:-?} больше нельзя"
}

cmd_prev_data_sweep() {  # __prev_data_sweep — уборка по сроку; итог одной строкой в stdout, код 0
    # Зовёт такт: none — снимка нет; pending ВЕРСИЯ — обновление не зафиксировано;
    # kept ВЕРСИЯ ДО — хранится до секунды эпохи ДО; dropped ВЕРСИЯ — убран по
    # сроку; busy — идёт обновление, фиксация или откат (в следующий раз).
    require_root
    if [[ ! -d "$PREV_DATA" ]]; then echo "none"; return 0; fi
    local prev done_at; prev="$(prev_data_get PREV)"; done_at="$(prev_data_get DONE)"
    if ! prev_data_sealed; then echo "pending ${prev:-?}"; return 0; fi
    if ! prev_data_expired; then
        [[ "$done_at" =~ ^[0-9]{1,12}$ ]] || done_at=0
        echo "kept ${prev:-?} $(( done_at + PREV_DATA_DAYS * 86400 ))"
        return 0
    fi
    if ! update_lock -n; then echo "busy"; return 0; fi
    rm -rf "$PREV_DATA"
    venv_prune
    rm -f "$DATA_DIR/update-running"
    echo "dropped ${prev:-?}"
}

# ── архив последнего выпуска — для набора шлюза ──────────────────────────────
# Набор шлюза из кода установки — не архив выпуска (другой tar, другое время):
# подпись выпуска к нему не подходит. Поэтому архив, которым ставилась версия,
# и его подпись (если она была и принята) остаются в $RELEASE_DIR; tools/gwkit.py
# берёт пару, когда версия архива — версия сервера. Прежняя пара заменяется.
release_keep() {  # конец второй половины обновления; отказ сохранить — не помеха обновлению
    local tgz="${AWG_UPDATE_TGZ:-}" sig="" out="" new="$RELEASE_DIR.new"
    if is_gateway_role; then rm -rf "$RELEASE_DIR"; return 0; fi   # наборы собирает сервер AWG
    if [[ -n "$tgz" ]]; then
        if [[ "${AWG_UPDATE_SIG:-0}" == "1" && -f "$tgz.sig" ]]; then sig="$tgz.sig"; fi
    else
        # Первая половина шла прежним скриптом и пути не передала: архив — по
        # тому, что просили убрать после обновления (файл либо каталог с ним).
        # Подпись такого архива прежний скрипт не проверял — проверяется здесь.
        if [[ -n "${AWG_UPDATE_CLEANUP:-}" && -f "$AWG_UPDATE_CLEANUP" ]]; then
            tgz="$AWG_UPDATE_CLEANUP"
        elif [[ -n "${AWG_UPDATE_CLEANUP:-}" && -f "$AWG_UPDATE_CLEANUP/awg-bot.tgz" ]]; then
            tgz="$AWG_UPDATE_CLEANUP/awg-bot.tgz"
        fi
        if [[ -n "$tgz" && -f "$tgz.sig" && -f "$INSTALL_DIR/awgbot/core/keys/main.pub" \
              && -f "$INSTALL_DIR/awgbot/core/verify.py" && -x "$INSTALL_DIR/venv/bin/python" ]]; then
            if out="$(release_verify_run "$tgz" "$tgz.sig")" && [[ "$out" =~ ^ok\ [0-9] ]]; then sig="$tgz.sig"; fi
        fi
    fi
    if [[ -z "$tgz" || ! -f "$tgz" ]]; then
        rm -rf "$RELEASE_DIR"              # архива этой версии нет — пара прежней версии набору не годится
        return 0
    fi
    rm -rf "$new"
    if ( umask 077
         mkdir -p "$new" && chmod 700 "$new" && cp "$tgz" "$new/awg-bot.tgz" || exit 1
         if [[ -n "$sig" ]]; then cp "$sig" "$new/awg-bot.tgz.sig" || exit 1; fi
         printf '%s\n' "$(tree_version "$INSTALL_DIR")" > "$new/version" ); then
        rm -rf "$RELEASE_DIR"
        mv "$new" "$RELEASE_DIR"
        if [[ -n "$sig" ]]; then
            log "архив выпуска с подписью сохранён для набора шлюза: $RELEASE_DIR"
        else
            log "архив выпуска сохранён для набора шлюза без подписи: $RELEASE_DIR"
        fi
    else
        rm -rf "$new"
        warn "архив выпуска не сохранён в $RELEASE_DIR — набор шлюза соберётся из кода установки"
    fi
    return 0
}
