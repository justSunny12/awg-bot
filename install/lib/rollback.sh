# install/lib/rollback.sh — часть awg-bot.sh: снимок данных перед переходом
# через версию совместимости или шагом схемы базы, возврат на прежнюю версию
# (`rollback`, `rollback --forget`), уборка снимка по сроку
# (`__prev_data_sweep [--far]`). Архив последнего выпуска для набора шлюза — в
# соседней части release.sh.
#
# Не запускается сам: awg-bot.sh читает его при разборе вслед за частями
# обновления (update.sh … updhold.sh) — пути, утилиты, замок установки, сторож и
# удержание набора — оттуда.
#
# Снимок. Три обновления данные назад не отдают (prev_data_why):
#   - с версии ниже COMPAT_FLOOR нового кода — новый код переписывает базу,
#     настройки и юниты так, что прежний их не прочтёт;
#   - с номером схемы базы у нового кода (SCHEMA_STEP маяка awgbot/core/compat.py)
#     больше, чем у базы (PRAGMA user_version), — какой бы ни была версия: первый
#     старт агента переделает базу односторонним шагом. Номер схемы читается при
#     остановленных службах, только на чтение; файла базы нет (или в нём ни
#     одной таблицы) — снимок всё равно снимается: базу создаст новая версия её схемой, и
#     возврат её уберёт; база не читается — обновление отменяется (ловушка
#     второй половины возвращает прежнюю версию), а не идёт без снимка;
#   - с другим видом хранилища бота (UI_KIND маяка у нового кода и у прежнего; у
#     прежнего строки нет — вид другой): хранилище чужого вида бот не открывает, а
#     шагов схемы у него нет — вторая половина после снимка убирает его с места
#     (ui_store_drop в updver.sh). Базу для этого не читают: вид хранилища на
#     диске — вид кода, который его писал. У новой поставки строки нет — отказ.
# Вторая половина обновления (она исполняется новым скриптом, службы стоят)
# сразу за окружением (его собирает первая половина до останова частей, здесь
# оно встаёт ссылкой venv) — до юнитов и запуска — кладёт в
# $INSTALL_DIR/.prev-data:
#   db/     файлы базы из $DATA_DIR (*.db и *.db-*)
#   ui/     файлы хранилища бота из $BOT_DATA_DIR (*.db и *.db-*; отложенные
#           ui.db.broken-* не берутся); пуст — хранилища на момент снимка не было
#   etc/    $ETC_DIR целиком (core, agent, bot, awg.state)
#   units/  юниты, которые новая версия перепишет (prev_data_units)
#   awg/    каталог конфигов AWG целиком (prev_data_awg_dir: интерфейсы с
#           пользователями, линки шлюзов и пары, на шлюзе — аплинк и линк);
#           возвращаются из него только конфиги продукта (prevhost.sh, prev_own_load)
#   gw/     сервер: выданные стороны линков шлюзов ($GW_SIDES_DIR/gw-awglink*.conf*)
#   host/   файлы настроек хоста, которыми владеет продукт (prev_host_files в
#           prevetc.sh: на сервере — резолверы, пересылка пакетов, таблица
#           файервола; на шлюзе — каталог обвязки с каталогом своего резолвера
#           VPN-транзита, файл юнита обвязки и юнит резолвера)
#   meta    PREV= (прежняя версия), VERSION= (новая), AT= (секунды эпохи),
#           AWGDIR= (каталог конфигов AWG), OWNS=1 и «OWN=<имя>» на каждый конфиг
#           продукта в нём, GWSIDES=1 (стороны шлюзов сняты),
#           по строке «UNIT=<юнит> <включён> <активен>» на каждый включённый
#           или активный юнит интерфейса, IFUPS=1 и «IFUP=<имя>» на интерфейсы
#           каталога в ядре, «HOST=<раздел> <1|0>» на разделы host/,
#           по строке «SHA=<sha256> <путь внутри снимка>» на каждый файл;
#           после фиксации — ENV= (прежнее окружение) и DONE= (когда)
#   code/   прежний код — после фиксации обновления (до неё он в .prev-code
#           под сторожем или в .hold-code под удержанием набора)
# Каталог 0700, файлы пишутся под umask 077 — снимок несёт токен бота (core/bot.env).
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
# мимо юнита, — вниз), файлы заменяются (лишние конфиги AWG продукта, стороны шлюзов и
# файлы настроек хоста по шаблонам перечня — прочь), бывшие включёнными и
# активными юниты включаются и запускаются (работавший без интерфейса —
# перезапускается), интерфейсы с изменившимся конфигом приводятся к нему
# (syncconf или перезапуск юнита), службы с вернувшимися настройками хоста
# перезапускаются, в возвращённые настройки сервера пишется
# фактический порт sshd, в возвращённой базе приводятся отметки обновления, с
# которого её сняли (prevupd.sh); юниты приложения и daemon-reload — последним
# шагом (иначе ждавший запуска бот прежней версии стартовал бы посреди возврата).
# Подробности и доводы — в соседних частях prevhost.sh и previfaces.sh.
# От подмены кода до конца возврат идёт по журналу (prevreturn.sh): какие конфиги
# AWG вернулись другими и какие юниты обвязки остановлены, prev_data_put пишет в
# него, а возврат, оборванный посреди (обрыв питания, kill -9), доводят запуск
# службы хоста, ловушка `rollback` и первым делом следующая команда, меняющая код:
# раскладка — заново из снимка, записанное — вместе с вычисленным заново.
#
# Снимок с meta и без code/ — «ждёт фиксации»: его данные возвращают сторож
# обновления и откат набора. С code/ — «зафиксирован»: хранится
# PREV_DATA_DAYS дней от фиксации или до следующего обновления; возвращает
# его только `awg-bot rollback`.

PREV_DATA="$INSTALL_DIR/.prev-data"
PREV_DATA_DAYS=7                                 # срок после фиксации обновления
# Дальний предел (`__prev_data_sweep --far`): так агент шлюза убирает снимок, пока обычный срок отложен —
# сессии с сервером AWG нет или сервер ниже. Без предела отрезанный шлюз держал бы копию базы и секретов
# бессрочно; шлюз, пролежавший дольше, вслед за сервером не вернётся — его переставляют набором
PREV_DATA_FAR_DAYS=30
PREV_DATA_SPARE_KB=16384                         # сколько должно остаться свободным сверх снимка
PREV_DATA_NEW=0                                  # снимок снят этим прогоном второй половины (ловушке)
PD_CODE=""; PD_ENV=""; PD_BAD=""

prev_data_get() {  # prev_data_get КЛЮЧ → первое значение ключа в meta снимка; нет — пусто
    # первая строка — не конвейером в head: под pipefail ранний выход head роняет sed
    local v
    [[ -f "${PREV_DATA:-}/meta" ]] || return 0
    v="$(sed -nE "s/^$1=(.*)$/\1/p" "$PREV_DATA/meta")" || v=""
    [[ -z "$v" ]] || printf '%s\n' "${v%%$'\n'*}"
}
prev_data_now() { date +%s; }
prev_gw_sides_any() {  # 0 — сервер выдал сторону линка хотя бы одному шлюзу: словам о шлюзах есть кому относиться
    local f
    for f in "$GW_SIDES_DIR"/gw-awglink*.conf*; do
        if [[ -f "$f" ]]; then return 0; fi
    done
    return 1
}
prev_back_words() {  # prev_back_words СЛОВА_СЕРВЕРУ — путь назад словами роли: у шлюза своей команды возврата нет
    if is_gateway_role; then printf 'шлюз вернётся вместе с сервером AWG'; else printf '%s' "$1"; fi
}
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
# юниты, которые пишет install_unit (юниты загрузки таблицы защиты — каждый своей роли: у версии без него откат его снимает)
prev_data_units() { printf '%s\n' "$UNIT_PATH" "$CORE_UNIT_PATH" "$AGENT_UNIT_PATH" "$TARGET_PATH" "$GUARD_UNIT_PATH" "$GW_GUARD_UNIT_PATH"; }
prev_data_db_files() {  # prev_data_db_files [КАТАЛОГ] — файлы базы в каталоге ($DATA_DIR), по строке (тот же набор, что снимает wipe)
    local f d="${1:-$DATA_DIR}"
    for f in "$d"/*.db "$d"/*.db-*; do
        if [[ -f "$f" ]]; then printf '%s\n' "$f"; fi
    done
}
prev_data_expired() {  # prev_data_expired [ДНЕЙ] — 0: зафиксированный снимок старше срока (по умолч. PREV_DATA_DAYS)
    prev_data_sealed || return 1
    local done_at days="${1:-$PREV_DATA_DAYS}"; done_at="$(prev_data_get DONE)"
    # не число — не срок: по испорченной отметке путь назад не убираем (уберёт следующее обновление)
    [[ "$done_at" =~ ^[0-9]{1,12}$ ]] || return 1
    (( $(prev_data_now) - done_at >= days * 86400 ))
}
prev_data_stages_gone() {  # всё «рядом» оборванного прохода — прочь: база, настройки, конфиги AWG (каталог — из meta), стороны шлюзов, разделы хоста
    local awg
    awg="$(prev_data_get AWGDIR)"
    prev_data_dir_ok "$awg" || awg=""
    prev_data_stage_names "$awg" 1
    prev_data_unstage_dirs
    prev_host_stages_gone
    PD_STAGED=0
}
prev_data_gone() {  # снимок прочь — каждое снятие снимка идёт здесь
    # Снимок при живом журнале возврата не убирает никто, кроме самого возврата (PR_ON): доводке нужен
    # именно он — без него прежний код остался бы над данными новой версии навсегда
    if [[ -f "${PREV_RETURN:-}" && "${PR_ON:-0}" != "1" ]]; then
        warn "снимок данных не убран: лежит журнал прерванного возврата — его доведёт запуск службы хоста"
        return 0
    fi
    # Копии базы, токена бота и закрытых ключей, оставленные «рядом» оборванным возвратом, не
    # переживают снимок, из которого их разложили
    prev_data_stages_gone
    rm -rf "$PREV_DATA"
}
prev_data_drop() {  # prev_data_drop ПРИЧИНА — снимок прочь (с прежним кодом в нём; его окружение снимет venv_prune)
    [[ -d "${PREV_DATA:-}" ]] || return 0
    local prev; prev="$(prev_data_get PREV)"
    prev_data_gone
    log "снимок данных v${prev:-?} убран: $1"
}

prev_data_copy() {  # prev_data_copy PREV NEW — сам снимок; 1 — не лёг (каталог убирает вызвавший)
    # В подоболочке: umask только на время снимка. Проверка каждого шага —
    # явная: функция зовётся под «if !», где set -e не действует.
    (
        umask 077
        mkdir -p "$PREV_DATA/db" "$PREV_DATA/ui" "$PREV_DATA/units" || exit 1
        chmod 700 "$PREV_DATA" || exit 1
        # списки — целиком до разбора: цикл выходит на первом отказе, а писатель в
        # закрытый канал под systemd печатает «Broken pipe» (prevetc.sh, ph_entry)
        dbf="$(prev_data_db_files)" || exit 1
        if [[ -n "$dbf" ]]; then
            while IFS= read -r f; do
                cp -a "$f" "$PREV_DATA/db/" || exit 1
            done <<< "$dbf"
        fi
        dbf="$(prev_data_db_files "$BOT_DATA_DIR")" || exit 1
        if [[ -n "$dbf" ]]; then
            while IFS= read -r f; do
                cp -a "$f" "$PREV_DATA/ui/" || exit 1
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
            for f in "$GW_SIDES_DIR"/gw-awglink*.conf*; do
                if [[ -f "$f" ]]; then cp -a "$f" "$PREV_DATA/gw/" || exit 1; fi
            done
        fi
        ifaces="$(iface_unit_candidates "$awg" | iface_units_state)" || exit 1
        kernel="$(iface_kernel_state "$awg")" || exit 1
        own="$(prev_own_list "$awg")" || exit 1
        hostm="$(prev_host_copy)" || exit 1
        snapf="$(cd "$PREV_DATA" && find db ui etc units awg gw host -type f | LC_ALL=C sort)" || exit 1
        sums="$(cd "$PREV_DATA" && while IFS= read -r f; do
                    [[ -n "$f" ]] || continue
                    s="$(sha256sum "$f" | awk '{print $1}')"
                    [[ "$s" =~ ^[0-9a-f]{64}$ ]] || exit 1
                    printf 'SHA=%s %s\n' "$s" "$f"
                done <<< "$snapf")" || exit 1
        # meta — последней и переименованием: снимок без неё снимком не считается
        linkform="$(prev_link_form_of "${AWG_UPDATE_PREV:-}")" || linkform=""
        { printf 'PREV=%s\nVERSION=%s\nAT=%s\nAWGDIR=%s\nOWNS=1\n' "$1" "$2" "$(prev_data_now)" "$awg"
          if [[ -n "$linkform" ]]; then printf 'LINKFORM=%s\n' "$linkform"; fi   # форма связи прежнего кода (prevlink.sh)
          while IFS= read -r f; do if [[ -n "$f" ]]; then printf 'OWN=%s\n' "$f"; fi; done <<< "$own"
          if [[ "$sides" -eq 1 ]]; then printf 'GWSIDES=1\n'; fi
          if [[ -n "$ifaces" ]]; then printf '%s\n' "$ifaces"; fi
          if [[ -n "$kernel" ]]; then printf '%s\n' "$kernel"; fi
          if [[ -n "$hostm" ]]; then printf '%s\n' "$hostm"; fi
          if [[ -n "$sums" ]]; then printf '%s\n' "$sums"; fi; } > "$PREV_DATA/meta.part" || exit 1
        mv "$PREV_DATA/meta.part" "$PREV_DATA/meta" || exit 1
    )
}

UPDATE_DATA_WHY=""                               # почему этот прогон снимает снимок: floor | schema | ui; пусто — не снимает
UPDATE_DATA_NODB=0                               # 1 — при шаге схемы базы нет (или в файле ни одной таблицы)
UPDATE_DATA_UI=0                                 # 1 — вид хранилища бота у нового кода другой: после снимка хранилище с места прочь
prev_data_why() {  # prev_data_why WIPE → UPDATE_DATA_WHY, UPDATE_DATA_NODB, UPDATE_DATA_UI; схема базы или вид хранилища не прочитаны — die (ловушка вернёт прежнюю версию)
    # floor — прежняя версия ниже версии совместимости нового кода; schema —
    # номер схемы базы у нового кода больше, чем у базы: первый старт переделает
    # её одним шагом без пути назад, и прежний код её уже не прочтёт; ui — вид
    # хранилища бота у нового кода другой. Службы стоят — номер схемы до старта
    # никто не сдвинет.
    local step
    UPDATE_DATA_WHY=""; UPDATE_DATA_NODB=0; UPDATE_DATA_UI=0
    if update_crosses_floor; then
        UPDATE_DATA_WHY=floor
        # снимок снимается и так; хранилище другого вида новый бот всё равно не откроет — его тоже с места прочь
        if [[ "${1:-0}" -ne 1 && -n "${AWG_UPDATE_PREV:-}" && -d "$AWG_UPDATE_PREV" ]]; then prev_data_ui_why; fi
        return 0
    fi
    # wipe: данных после обновления не будет — ни шаг схемы, ни вид хранилища не повод их снимать
    [[ "${1:-0}" -ne 1 ]] || return 0
    [[ -n "${AWG_UPDATE_PREV:-}" && -d "$AWG_UPDATE_PREV" ]] || return 0
    step="$(schema_step)" \
        || die "схема базы $DATA_DIR/bot.db не прочитана ($(schema_step_why)) — не узнать, нужен ли снимок данных: обновление отменено, возвращаю прежнюю версию"
    if (( step > 0 )); then
        # Базы нет — первый старт создаст её сразу новой схемы, и прежний код её уже
        # не прочтёт: снимок нужен и тут (раздел базы в нём пуст) — возврат уберёт
        # созданную базу, и прежний код стартует с чистого листа, как без обновления
        if [[ ! -f "$DATA_DIR/bot.db" ]]; then
            UPDATE_DATA_WHY=schema; UPDATE_DATA_NODB=1
        else
            db_schema_read \
                || die "схема базы $DATA_DIR/bot.db не прочитана ($DB_SCHEMA_WHY) — не узнать, нужен ли снимок данных: обновление отменено, возвращаю прежнюю версию"
            # файл без единой таблицы — та же «базы нет»: его оставило открытие, а не прежний код
            if (( DB_TABLES == 0 )); then UPDATE_DATA_WHY=schema; UPDATE_DATA_NODB=1
            elif (( step > DB_SCHEMA )); then UPDATE_DATA_WHY=schema; fi
        fi
    fi
    prev_data_ui_why
    return 0
}
prev_data_ui_why() {  # вид хранилища бота нового кода против прежнего → UPDATE_DATA_UI (и UPDATE_DATA_WHY=ui, если повода ещё нет); у поставки строки нет — die
    # Строку несёт каждая поставка 5.x: её нет — вид не прочитан, а по догадке «тот же» новый бот
    # не открыл бы хранилище прежнего вида. У прежнего кода строки нет — вид другой: лишний снимок не вредит
    # На шлюзе хранилища бота нет: его вид обновление шлюза не решает
    local new old
    if is_gateway_role; then return 0; fi
    new="$(ui_kind)" \
        || die "вид хранилища бота поставки не прочитан ($INSTALL_DIR/awgbot/core/compat.py) — не узнать, нужен ли снимок данных: обновление отменено, возвращаю прежнюю версию"
    old="$(ui_kind "$AWG_UPDATE_PREV")" || old=""
    [[ "$new" != "$old" ]] || return 0
    UPDATE_DATA_UI=1
    if [[ -z "$UPDATE_DATA_WHY" ]]; then UPDATE_DATA_WHY=ui; fi
}

prev_data_take() {  # снимок перед переходом через версию совместимости, шагом схемы базы или сменой вида хранилища бота; отказ — die (ловушка вернёт прежнюю версию)
    local prev new need avail awg f back
    prev="$(tree_version "$AWG_UPDATE_PREV")"; new="$(tree_version "$INSTALL_DIR")"
    back="$(prev_back_words "откат только командой awg-bot rollback")"
    if [[ "$UPDATE_DATA_WHY" == "schema" && "$UPDATE_DATA_NODB" == "1" ]]; then
        warn "базы данных ещё нет, а v$new создаст её такой, что v$prev её не прочтёт: сохраняю снимок данных в $PREV_DATA — $back, база, созданная после обновления, при откате убирается"
    elif [[ "$UPDATE_DATA_WHY" == "schema" ]]; then
        warn "v$new переделает базу данных так, что v$prev её больше не прочтёт: сохраняю снимок данных в $PREV_DATA — $back, изменения после обновления при откате теряются"
    elif [[ "$UPDATE_DATA_WHY" == "ui" ]]; then
        warn "v$new хранит данные бота в другом виде, чем v$prev: сохраняю снимок данных в $PREV_DATA — $back, изменения после обновления при откате теряются"
    else
        warn "v$new несовместима назад с v$prev: сохраняю снимок данных в $PREV_DATA — $back, изменения после обновления при откате теряются"
    fi
    command -v sha256sum >/dev/null 2>&1 \
        || die "снимок данных не снять: нет sha256sum — обновление отменено, возвращаю прежнюю версию"
    awg="$(prev_data_awg_dir)" \
        || die "снимок данных не снять: AWG_CORE_AWG_DIR в $CORE_ENV не по форме — обновление отменено, возвращаю прежнюю версию"
    prev_data_gone
    # Место — до копирования: база бывает в сотни мегабайт, а раздел с кодом мал.
    # Первая половина (прежним скриптом) этого не проверяла — проверка здесь.
    need="$( { du -sk "$ETC_DIR" 2>/dev/null || true
               du -sk "$awg" 2>/dev/null || true
               if ! is_gateway_role; then
                   for f in "$GW_SIDES_DIR"/gw-awglink*.conf*; do
                       if [[ -f "$f" ]]; then du -sk "$f" 2>/dev/null || true; fi
                   done
               fi
               prev_data_db_files | while IFS= read -r f; do du -sk "$f" 2>/dev/null || true; done
               prev_data_db_files "$BOT_DATA_DIR" | while IFS= read -r f; do du -sk "$f" 2>/dev/null || true; done
               prev_host_du
             } | awk '{ s += $1 } END { print s + 0 }')"
    avail="$(df -Pk "$INSTALL_DIR" 2>/dev/null | awk 'NR == 2 { print $4 }')" || avail=""
    [[ "$need" =~ ^[0-9]+$ && "$avail" =~ ^[0-9]+$ ]] \
        || die "снимок данных не снять: свободное место в $INSTALL_DIR не определено — обновление отменено, возвращаю прежнюю версию"
    if (( avail < need + PREV_DATA_SPARE_KB )); then
        die "для снимка данных не хватает места в $INSTALL_DIR: нужно $(( (need + PREV_DATA_SPARE_KB + 1023) / 1024 )) МБ, свободно $(( avail / 1024 )) МБ — обновление отменено, возвращаю прежнюю версию"
    fi
    if ! prev_data_copy "$prev" "$new"; then
        prev_data_gone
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
    # каталог конфигов AWG пишет в meta каждый снимок 5.x: его нет — meta не та
    if [[ -z "$(prev_data_get AWGDIR)" ]]; then PD_BAD="meta"; return 1; fi
    while IFS= read -r line; do
        case "$line" in SHA=*) ;; *) continue ;; esac
        line="${line#SHA=}"; sum="${line%% *}"; f="${line#* }"
        got="$(sha256sum "$PREV_DATA/$f" 2>/dev/null | awk '{print $1}')" || got=""
        if [[ -z "$got" || "$got" != "$sum" ]]; then PD_BAD="$f"; return 1; fi
    done < "$PREV_DATA/meta"
    # Возврат убирает из каталога конфигов AWG всё, чего нет в снимке: снимок,
    # назвавший каталог и потерявший свою копию, оставил бы хост без конфигов
    if [[ ! -d "$PREV_DATA/awg" ]]; then PD_BAD="awg"; return 1; fi
    # пустой раздел хранилища бота — «хранилища не было», и возврат уберёт нынешнее: раздела нет — снимок не тот
    if [[ ! -d "$PREV_DATA/ui" ]]; then PD_BAD="ui"; return 1; fi
    if [[ "$(prev_data_get GWSIDES)" == "1" && ! -d "$PREV_DATA/gw" ]]; then PD_BAD="gw"; return 1; fi
    prev_host_verify
}

PD_STAGED=0; PD_STAGE_RC=0; PD_AWG=""
PD_STAGE_DB=""; PD_STAGE_UI=""; PD_STAGE_ETC=""; PD_STAGE_AWG=""; PD_STAGE_GW=""
prev_data_stage() {  # всё из снимка — РЯДОМ с местом, до подмены кода; 1 — не легло (нынешнее не тронуто, «рядом» убрано)
    # Возврат со снимком начинается здесь, а не с подмены кода: отказ раскладки
    # (кончилось место — снимку нужен ещё один полный экземпляр базы и настроек,
    # права, битый снимок) отменяет весь возврат, пока на хосте всё нынешнее:
    # код, окружение, базу и настройки новой версии никто не трогал, снимок и
    # прежний код целы — возврат повторяется, когда место освободят. Прежний код
    # над базой новой версии не стартует никогда.
    local awg sides
    PD_STAGED=0; PD_STAGE_RC=0; PD_AWG=""
    PD_STAGE_DB=""; PD_STAGE_UI=""; PD_STAGE_ETC=""; PD_STAGE_AWG=""; PD_STAGE_GW=""
    awg="$(prev_data_get AWGDIR)"; sides="$(prev_data_get GWSIDES)"
    # Каталог назван в meta, а sha256 её не покрывает: не по форме — конфиги AWG не трогаем вовсе
    if ! prev_data_dir_ok "$awg"; then
        warn "каталог конфигов AWG в снимке данных не по форме ($awg) — конфиги AWG не возвращены"
        awg=""; PD_STAGE_RC=1
    elif ! grep -qx 'OWNS=1' "$PREV_DATA/meta" 2>/dev/null; then
        # без перечня не отличить конфиги продукта от чужих: каталог AWG не трогаем вовсе
        warn "снимок данных не помнит, какие конфиги AWG ведёт awg-bot, — конфиги AWG не возвращены"
        awg=""; PD_STAGE_RC=1
    fi
    # Сначала всё прежнее ложится РЯДОМ, и только потом нынешнее уходит: отказ копирования
    # (кончилось место) не должен оставить хост без базы и настроек — ни прежних, ни нынешних.
    # Каталог данных бота — только когда снимку есть что в него вернуть: на шлюзе части бота нет
    ( umask 077; mkdir -p "$DATA_DIR" "$ETC_DIR"
      [[ -z "$(prev_data_db_files "$PREV_DATA/ui")" ]] || mkdir -p "$BOT_DATA_DIR" )
    # стадии базы и хранилища бота — рядом с их каталогами, а не в них: каталоги данных — агента и бота, и
    # подменить в них каталог стадии между созданием и копированием root они могли бы; рядом — каталог root, та же ФС
    prev_data_stage_names "$awg" "$sides"
    PD_AWG="$awg"
    prev_data_unstage_dirs
    if ! { mkdir -m 700 "$PD_STAGE_DB" && mkdir -m 700 "$PD_STAGE_UI" && mkdir -m 700 "$PD_STAGE_ETC" \
           && { [[ ! -d "$PREV_DATA/db" ]] || cp -a "$PREV_DATA/db"/. "$PD_STAGE_DB"/; } \
           && cp -a "$PREV_DATA/ui"/. "$PD_STAGE_UI"/ \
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
prev_data_stage_names() {  # prev_data_stage_names КАТАЛОГ_AWG СТОРОНЫ → PD_STAGE_*: где лежит «рядом»
    # Имена без номера процесса: под замком установки проход один, и остаток оборванного прохода
    # убирают по тем же именам следующая раскладка, ловушка `rollback` и снятие снимка
    PD_STAGE_DB="$(dirname "$DATA_DIR")/.$(basename "$DATA_DIR").prev-data-in"
    PD_STAGE_UI="$(dirname "$BOT_DATA_DIR")/.$(basename "$BOT_DATA_DIR").prev-data-in"
    PD_STAGE_ETC="$(dirname "$ETC_DIR")/.$(basename "$ETC_DIR").prev-data-in"
    PD_STAGE_AWG=""; PD_STAGE_GW=""
    if [[ -n "$1" ]]; then PD_STAGE_AWG="$(dirname "$1")/.$(basename "$1").prev-data-in"; fi
    if [[ "$2" == "1" ]]; then PD_STAGE_GW="$GW_SIDES_DIR/.gw-prev-data-in"; fi
}
prev_data_unstage_dirs() {  # каталоги «рядом» базы, хранилища бота, настроек, конфигов AWG и сторон шлюзов — прочь
    rm -rf ${PD_STAGE_DB:+"$PD_STAGE_DB"} ${PD_STAGE_UI:+"$PD_STAGE_UI"} ${PD_STAGE_ETC:+"$PD_STAGE_ETC"} ${PD_STAGE_AWG:+"$PD_STAGE_AWG"} \
        ${PD_STAGE_GW:+"$PD_STAGE_GW"}
}
prev_data_unstage() {  # возврат отменён после раскладки (прежний код неполон): всё «рядом» — прочь, нынешнее не тронуто
    [[ "${PD_STAGED:-0}" == "1" ]] || return 0
    prev_host_unstage
    prev_data_unstage_dirs
    PD_STAGED=0
}
prev_data_stage_refused() {  # строка причины отказа раскладки — одна на все пути возврата
    printf '%s' "данные снимка не легли рядом с нынешними (копирование отказало — проверь свободное место в $DATA_DIR, $(dirname "$BOT_DATA_DIR") и $(dirname "$ETC_DIR"))"
}

pd_attrs() {  # pd_attrs ОБРАЗЕЦ КАТАЛОГ — режим и владелец каталога — как у образца
    local mode own
    mode="$(stat -c %a "$1" 2>/dev/null || stat -f %Lp "$1" 2>/dev/null)" || return 1
    own="$(stat -c %u:%g "$1" 2>/dev/null || stat -f %u:%g "$1" 2>/dev/null)" || return 1
    chmod "$mode" "$2" && chown "$own" "$2"
}
prev_data_etc_over() {  # prev_data_etc_over СТАДИЯ — настройки из стадии поверх нынешних, затем лишнее прочь; 1 — легло не всё
    local stage="$1" src rel dst rc=0
    local -a list=()
    # списки — целиком до переноса: обход каталога, из которого уносят файлы, пропускал бы их
    while IFS= read -r -d '' src; do list+=("$src"); done < <(find "$stage" -mindepth 1 -print0 2>/dev/null)
    # сверху вниз: каталог заводится или приводится к снимку раньше, чем в него ложатся файлы
    for src in ${list[@]+"${list[@]}"}; do
        rel="${src#"$stage"/}"; dst="$ETC_DIR/$rel"
        if [[ -d "$src" && ! -L "$src" ]]; then
            if [[ -L "$dst" || ( -e "$dst" && ! -d "$dst" ) ]]; then rm -f "$dst" || { rc=1; continue; }; fi
            { [[ -d "$dst" ]] || mkdir "$dst"; } && pd_attrs "$src" "$dst" || rc=1
            continue
        fi
        # каталог на месте (и ссылка на каталог) принял бы файл внутрь себя: не снялся — файл не кладём
        if { [[ ! -d "$dst" ]] || rm -rf "$dst"; } && mv -f "$src" "$dst"; then continue; fi
        rc=1
    done
    # снизу вверх: прочь всё, чего в снимке нет (файлы и каталоги, заведённые новой версией)
    list=()
    while IFS= read -r -d '' dst; do list+=("$dst"); done < <(find "$ETC_DIR" -mindepth 1 -depth -print0 2>/dev/null)
    for dst in ${list[@]+"${list[@]}"}; do
        rel="${dst#"$ETC_DIR"/}"
        if [[ ! -e "$PREV_DATA/etc/$rel" && ! -L "$PREV_DATA/etc/$rel" ]]; then rm -rf "$dst"; fi
    done
    return "$rc"
}

prev_data_put() {  # prev_data_put [КАК_С_ОБНОВЛЕНИЕМ] — после prev_data_stage: нынешнее прочь, разложенное на место, хост — к нему (службы стоят); 1 — легло не всё
    # КАК_С_ОБНОВЛЕНИЕМ — что возвращённая база знает об обновлении, с которого её сняли
    # (prev_data_updates_settle): пусто — как есть (ловушка второй половины: итог
    # «не обновился» и есть правда), pending — без отметки ожидания итога (сторож:
    # исход называет метка отката), none — обновления нет (`awg-bot rollback`),
    # carry — ход набора нынешней базы (откат набора: итог — причина набора)
    local how="${1:-}"
    local f rc="$PD_STAGE_RC" awg="$PD_AWG" stage_db="$PD_STAGE_DB" stage_ui="$PD_STAGE_UI" stage_etc="$PD_STAGE_ETC" stage_awg="$PD_STAGE_AWG"
    local stage_gw="$PD_STAGE_GW" changed="" name dst list e kept=" "
    PD_STAGED=0
    # Юниты интерфейсов, которых на момент снимка не было, — стоп до замены файлов
    # (остановке нужен нынешний конфиг); какие конфиги вернутся другими — тоже до неё.
    # Оба знания — и в журнал возврата: после замены файлов «что вернулось другим» уже не
    # вычислить, а остановленное первым проходом доводка должна запустить сама
    ph_gw_fw_note                                    # список SSH-доступа шлюза — пока его не тронул скрипт обвязки
    IFACE_OWN_ONLY=0
    # свои конфиги — до снятия обвязки шлюза: она уносит юнит и итог прогона, по которым узнаётся аплинк
    if [[ -n "$stage_awg" ]]; then prev_own_load "$awg"; fi
    iface_gw_unsnapped_drop                          # обвязка шлюза, подключённого после снимка, — при любом каталоге конфигов AWG
    # линки, у которых есть и нынешний конфиг, и двойник в снимке, — нынешние (связь со шлюзами, prevlink.sh)
    prev_link_keep_set "$awg"
    if [[ -n "$stage_awg" ]]; then
        # чужие конфиги каталога, их юниты и интерфейсы возврат не трогает: дальше — только конфиги продукта
        IFACE_OWN_ONLY=1
        changed="$(iface_conf_changed "$awg" "$stage_awg")" || changed=""
        changed="$(prev_link_unchanged "$changed")"
        changed="$(prev_link_unchanged "$(prev_own_changed "$(prev_data_changed_join "$(prev_own_changed "$changed")")")")"
        iface_units_drop_extra "$awg" "$stage_awg"
        iface_kernel_drop_extra "$awg"
        iface_fixed_halt "$awg" "$changed"           # обвязка шлюза: вернувшийся конфиг сама не возьмёт
        iface_halted_add "$(prev_return_lines halted)"
        for e in $IFACE_HALTED; do prev_return_note halted "$e"; done
    fi
    # База — поверх, без мига «базы нет»: прежний код над пустым каталогом завёл бы её заново. Сначала
    # хвосты нынешней (-wal, -shm, -journal новой версии поверх прежней базы её испортили бы), затем
    # файлы снимка переименованием поверх, затем файлы базы, которых в снимке нет (база, заведённая
    # после шага схемы без базы). Между шагами на месте бывает база новой версии без хвоста — прежний
    # код её не откроет (номер схемы) и пустой не заведёт
    for f in "$DATA_DIR"/*.db-*; do
        if [[ -f "$f" ]]; then rm -f "$f"; fi
    done
    for f in "$stage_db"/* "$stage_db"/.[!.]*; do
        if [[ -e "$f" ]]; then mv -f "$f" "$DATA_DIR/" || rc=1; fi
    done
    if [[ -n "$stage_db" ]]; then rm -rf "$stage_db"; fi
    list="$(prev_data_db_files)" || list=""
    if [[ -n "$list" ]]; then
        while IFS= read -r f; do
            if [[ ! -e "$PREV_DATA/db/${f##*/}" ]]; then rm -f "$f"; fi
        done <<< "$list"
    fi
    # Хранилище бота — по тому же правилу, что база: хвосты нынешнего прочь, файлы снимка поверх, файлы,
    # которых в снимке нет, прочь (раздел пуст — хранилища на момент снимка не было: появившееся позже уходит).
    # Отложенные ui.db.broken-* — не файлы набора: их не берёт снимок и не трогает возврат
    if [[ -n "$stage_ui" ]]; then
        for f in "$BOT_DATA_DIR"/*.db-*; do
            if [[ -f "$f" ]]; then rm -f "$f"; fi
        done
        for f in "$stage_ui"/* "$stage_ui"/.[!.]*; do
            if [[ -e "$f" ]]; then mv -f "$f" "$BOT_DATA_DIR/" || rc=1; fi
        done
        rm -rf "$stage_ui"
        list="$(prev_data_db_files "$BOT_DATA_DIR")" || list=""
        if [[ -n "$list" ]]; then
            while IFS= read -r f; do
                if [[ ! -e "$PREV_DATA/ui/${f##*/}" ]]; then rm -f "$f"; fi
            done <<< "$list"
        fi
    fi
    # Настройки — поверх, лишнее после: core/core.env не исчезает ни на миг — без него юнит службы
    # хоста (EnvironmentFile=) не исполняет и ExecStartPre, которым возврат доводится
    if [[ -n "$stage_etc" ]]; then
        prev_data_etc_over "$stage_etc" || rc=1
        rm -rf "$stage_etc"
    fi
    # конфиги AWG продукта — все: интерфейс, заведённый после обновления, возвращённой базе незнаком. Сначала
    # файлы снимка поверх, затем лишнее прочь: конфиг, который есть и в снимке, и на месте, не исчезает ни на
    # миг — юнит, который в этот момент запускается сам (у шлюза — обвязка при загрузке), читает его когда угодно.
    # Чужой файл каталога — ни поверх, ни прочь: его ведёт не продукт, и снимок о нём не судит
    if [[ -n "$stage_awg" ]]; then
        for f in "$stage_awg"/* "$stage_awg"/.[!.]*; do
            [[ -e "$f" || -L "$f" ]] || continue
            prev_own_file "$f" || continue
            name="${f##*/}"; dst="$awg/$name"
            if pl_kept "$name"; then continue; fi       # линк остаётся нынешним — с хвостами (копия уйдёт со стадией)
            # каталог на месте принял бы файл внутрь себя: не снялся — файл не кладём
            if { [[ ! -d "$dst" ]] || rm -rf "$dst"; } && mv -f "$f" "$dst"; then continue; fi
            rc=1; kept="$kept${name%.conf} "
            # на месте остался нынешний конфиг: вернувшимся другим он не считается
            changed="$(printf '%s\n' "$changed" | awk -v n="${name%.conf}" '$1 != n')" || changed=""
        done
        rm -rf "$stage_awg"                  # не лёгший файл — копия из снимка, а снимок при rc=1 остаётся
        while IFS= read -r -d '' f; do
            dst="$PREV_DATA/awg/${f##*/}"
            prev_own_file "$f" || continue
            if pl_kept "${f##*/}"; then continue; fi    # хвост нынешнего линка (.next/.prev) остаётся с ним
            if [[ ! -e "$dst" && ! -L "$dst" ]]; then rm -rf "$f"; fi
        done < <(find "$awg" -mindepth 1 -maxdepth 1 -print0 2>/dev/null || true)
        prev_own_models_drop "$kept" || rc=1
        prev_own_foreign "$awg"
    fi
    # выданные стороны шлюзов: ключи линка в них — пара к конфигам линков из снимка
    # поверх, затем лишнее прочь: сторона, которая есть и в снимке, и на месте, не исчезает ни на миг
    if [[ -n "$stage_gw" ]]; then
        for f in "$stage_gw"/gw-awglink*.conf*; do
            if pl_kept "${f##*/}"; then continue; fi    # сторона нынешнего линка — нынешняя: ключ канала выводится из неё
            if [[ -e "$f" ]]; then mv -f "$f" "$GW_SIDES_DIR/" || rc=1; fi
        done
        rm -rf "$stage_gw"
        for f in "$GW_SIDES_DIR"/gw-awglink*.conf*; do
            if pl_kept "${f##*/}"; then continue; fi
            if [[ -f "$f" || -L "$f" ]] && [[ ! -e "$PREV_DATA/gw/${f##*/}" && ! -L "$PREV_DATA/gw/${f##*/}" ]]; then rm -f "$f"; fi
        done
    fi
    # Снимок с хоста, где пользователей частей ещё не было: база и настройки в нём — root. Владельцы — до
    # шагов ниже: порт sshd и отметки обновления в них читает и пишет пользователь агента
    parts_owners || warn "владельцы в каталогах частей не приведены (chown) — часть может не прочесть файлы, которые туда положила установка"
    prev_host_put || rc=1                               # файлы настроек хоста: резолверы, sysctl, файервол, обвязка шлюза
    # связь со шлюзами — в возвращённую базу и настройки, до юнитов интерфейсов: не легла — линки из снимка целиком
    if ! prev_link_put; then
        prev_link_back "$awg"
        changed="$(printf '%s\n%s' "$changed" "$PL_BACK" | awk 'NF && !seen[$1]++')"
    fi
    prev_link_unit_put                                  # шлюз: линк и порт канала в юните обвязки — нынешние, до её запуска
    # вернувшиеся юниты обвязки шлюза и его резолвера — systemd до юнитов интерфейсов: запуск ниже идёт уже с
    # их строками (обвязка, поднятая возвратом конфига линка, перечитывает резолвер по его юниту)
    if ph_changed gw-unit || ph_changed gw-dns-unit; then systemctl daemon-reload 2>/dev/null || true; fi
    # хост — к возвращённому: юниты интерфейсов и ядро, службы настроек хоста (после интерфейсов:
    # резолвер слушает их адреса), порт sshd в настройках
    if [[ -n "$awg" ]]; then iface_units_settle "$awg" "$changed"; fi
    IFACE_OWN_ONLY=0
    prev_host_apply
    prev_data_sshd_port
    prev_data_updates_settle "$how"
    # Юниты приложения и daemon-reload — последним шагом: подменённый юнит бота
    # прежней версии (без порядка «после службы хоста») ждавшее задание запуска
    # исполнило бы сразу — бот прочёл бы настройки до записи порта и открыл базу
    # до вычистки отметок пары и отметок обновления
    prev_units_put "$PREV_DATA/units" || rc=1           # юнита, которого в снимке нет, у прежней версии не было
    systemctl daemon-reload 2>/dev/null || true
    return "$rc"
}

prev_data_changed_join() {  # prev_data_changed_join ВЫЧИСЛЕННЫЕ → «имя peers|full» по строке: записанные в журнал и вычисленные; новые — в журнал
    # перечень идёт в имена файлов и юнитов: строка журнала не по форме пропускается
    local out="" n how
    while read -r n how; do
        [[ "$n" =~ ^[A-Za-z0-9_.-]{1,15}$ && ( "$how" == "peers" || "$how" == "full" ) ]] || continue
        [[ $'\n'"$out" != *$'\n'"$n "* ]] || continue
        out="$out"$'\n'"$n $how"
    done <<< "$(prev_return_lines changed)"
    while read -r n how; do
        [[ -n "$n" && $'\n'"$out" != *$'\n'"$n "* ]] || continue
        out="$out"$'\n'"$n $how"
        prev_return_step changed "$n" "$how"
    done <<< "$1"
    printf '%s' "${out#$'\n'}"
}

prev_return_settle_first() {  # rollback и --forget: журнал лежит — замок и доводка; 0 — доведено и снимка больше нет
    [[ -f "$PREV_RETURN" ]] || return 1
    update_lock -n || die "уже идёт обновление, фиксация или откат — дождись их конца"
    prev_return_settle
    prev_return_left_refuse
    if [[ -f "$PREV_RETURN" ]]; then die "прерванный возврат не доведён — журнал $PREV_RETURN цел, снимок не тронут"; fi
    # Журнал был не этой установки (убран, ничего не тронуто), снимок остался (данные легли не все) или журнал —
    # план прерванного обновления (он снимка не касался) — дальше обычный путь, а он ждёт слова человека: не под
    # замком; Ctrl-C и закрытый терминал снова обрывают команду
    if [[ "${PR_SETTLED:-0}" == "1" && "${PR_WHO:-}" == "update" ]]; then
        ok "прерванное обновление до v$PR_VERSION отменено — стоит v$PR_PREV" || true
    fi
    if [[ "${PR_SETTLED:-0}" != "1" || -d "$PREV_DATA" || "${PR_WHO:-}" == "update" ]]; then update_unlock; trap - INT TERM HUP PIPE; return 1; fi
    rm -f "$UPDATE_RUNNING"
    return 0
}

prev_data_seal() {  # prev_data_seal КАТАЛОГ_КОДА [ОКРУЖЕНИЕ] — обновление зафиксировано: прежний код — в снимок, срок пошёл
    local code="$1" env="${2:-}"
    rm -rf "$PREV_DATA/code"
    if ! mv "$code" "$PREV_DATA/code"; then
        warn "прежний код не перенесён в снимок данных — снимок убран, awg-bot rollback недоступен"
        prev_data_gone
        rm -rf "$code"
        return 0
    fi
    ( umask 077; printf 'ENV=%s\nDONE=%s\n' "$env" "$(prev_data_now)" >> "$PREV_DATA/meta" )
    log "снимок данных v$(prev_data_get PREV) хранится $PREV_DATA_DAYS дней или до следующего обновления: $(prev_back_words "вернуться — awg-bot rollback, убрать раньше — awg-bot rollback --forget")"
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
cmd_rollback() {  # rollback | rollback --forget
    require_root
    # Возврат по журналу в этой команде (и в --forget) кончается запуском служб, а журнал снимается раньше: сигналы, отведённые
    # журналом, остаются мимо до конца команды. Глобально, а не local — EXIT-ловушка аварийного выхода читает его.
    PR_KEEP_SIGNALS=1
    case "${1:-}" in
        "") ;;
        --forget) cmd_rollback_forget; return 0 ;;
        *) die "usage: awg-bot rollback | awg-bot rollback --forget" ;;
    esac
    [[ $# -le 1 ]] || die "usage: awg-bot rollback | awg-bot rollback --forget"
    # прерванный возврат — до любых проверок снимка и прежнего кода: их состояние меняет как раз он
    if prev_return_settle_first; then
        ok "прерванный возврат на v$PR_PREV доведён — снимка больше нет" || true
        return 0
    fi
    [[ -f "$PREV_DATA/meta" ]] \
        || die "снимка данных прежней версии нет — возвращаться некуда. Снимок делает обновление через версию совместимости или с переделкой базы данных; хранится он $PREV_DATA_DAYS дней после обновления или до следующего обновления"
    local prev at typed=""
    prev="$(prev_data_get PREV)"; at="$(prev_data_get AT)"
    if prev_data_expired; then
        # без пробы замка заданий: ветка частей не останавливает — как --forget и уборка снимков
        update_lock -n || die "уже идёт обновление, фиксация или откат — дождись их конца"
        prev_data_drop "прошло $PREV_DATA_DAYS дней после обновления"
        venv_prune
        rm -f "$UPDATE_RUNNING"
        die "снимок данных v$prev старше $PREV_DATA_DAYS дней — убран, вернуться на v$prev больше нельзя"
    fi
    prev_data_source \
        || die "снимок данных v$prev есть, а прежнего кода нет — откат невозможен. Убрать снимок: awg-bot rollback --forget"
    # Согласие — только человека за терминалом и только набранным словом: откат
    # стирает всё, что случилось после обновления, и ответ по умолчанию (Enter,
    # труба, сценарий от root) означал бы потерю данных без чьего-либо решения.
    update_stdin_tty || die "откат — только из терминала: подтвердить некому (stdin не терминал). Ничего не менялось"
    ! prev_link_other \
        || die "связь со шлюзами у v$prev записана в другой форме, а перевода у этой версии нет — откат отрезал бы шлюзы от управления; откат отменён, ничего не менялось"
    warn "возвращаю v$prev и данные на момент обновления ($(prev_data_when "$at")) — всё, что изменилось после (новые профили, сроки, трафик, настройки), пропадёт"
    if prev_gw_sides_any; then log "шлюзы вернутся следом по мере выхода на связь, итог по каждому скажет бот"; fi
    prev_link_after_words
    read -r -p "Для подтверждения набери rollback: " typed || typed=""
    [[ "$typed" == "rollback" ]] || die "слово не совпало — откат отменён, ничего не менялось"
    update_lock -n || die "уже идёт обновление, фиксация или откат — дождись их конца"
    prev_return_settle                     # прерванный возврат — сначала довести (снимок, если он его, уйдёт с ним)
    prev_return_left_refuse                # план обновления, легший, пока набирали слово, не вернул код — не поверх смеси
    trap - INT TERM HUP PIPE
    jobs_probe "ничего не изменилось; повтори позже" || { update_unlock; die "$JOBS_WHY"; }
    # до начала останова служб возврат прерывать можно: разложенное «рядом» (копии базы, токена,
    # ключей) — прочь; отметка установщика снимается первой — сбой уборки её не оставит
    trap 'rm -f "$UPDATE_RUNNING"; prev_data_stages_gone || true' EXIT
    # под замком — заново: пока ждали слово, сторож или следующее обновление могли решить своё
    [[ -f "$PREV_DATA/meta" && "$(prev_data_get PREV)" == "$prev" ]] && prev_data_source \
        || die "снимок данных v$prev за это время убран — откат отменён, ничего не менялось"
    prev_data_verify \
        || die "снимок данных повреждён (не сошёлся с записанным sha256: $PD_BAD) — откат отменён, ничего не менялось"
    # данные снимка — рядом с нынешними ДО остановки и подмены кода: не легли — новая версия работает дальше
    prev_data_stage || die "$(prev_data_stage_refused) — откат отменён, ничего не менялось"
    local code="$PD_CODE" env="$PD_ENV" rc=0
    # С останова служб команда либо доводит откат, либо поднимает службы снова: закрытый терминал и Ctrl-C её
    # больше не обрывают, отказ любой команды (и записи в закрытый терминал) — одна ловушка до конца команды
    trap '' INT TERM HUP PIPE
    RB_GUARD_TIMED=0
    trap rollback_rescue EXIT
    log "откат: v$(tree_version "$INSTALL_DIR") → v$prev"
    # Неподтверждённое обновление решает откат: таймер сторожа на это время прочь, а его состояние остаётся —
    # его снимет исполнитель возврата. Откат не состоялся — таймер снова на остаток окна, если он стоял
    if update_guard_timer_active; then RB_GUARD_TIMED=1; fi
    update_guard_timer_stop
    parts_stop
    core_stop
    parts_down
    if ! prev_code_whole "$code"; then
        prev_data_unstage
        trap 'rm -f "$UPDATE_RUNNING"' EXIT
        update_guard_rearm "$RB_GUARD_TIMED" || true
        parts_start || true
        die "прежний код неполон — откат отменён, сервис поднят на текущей версии"
    fi
    # намеренный возврат: в возвращённой базе обновления нет (none); юниты вернёт снимок; прочие копии
    # прежнего, окружение и снимок — исполнитель
    prev_return_begin rollback "$(tree_version "$INSTALL_DIR")" "$(tree_version "$code")" "$code" "$env" 1 none
    prev_return_run
    if [[ "$PR_RC" -eq 2 ]]; then
        # прежний код не встал (строка о причине — выше): работает нынешний код, снимок цел
        trap 'rm -f "$UPDATE_RUNNING"' EXIT
        update_guard_rearm "$RB_GUARD_TIMED" || true
        parts_start || true
        die "откат на v$prev остановлен — прежняя версия не встала, снимок данных цел"
    fi
    # о каждой части — одна строка (parts_check), итог — одна строка после
    local up=0
    parts_start --quiet || true
    parts_check "запущен" || up=$?
    if [[ "$up" -eq 0 ]]; then
        ok "готово: службы прежней версии v$prev запущены" || true
    else
        warn "v$prev возвращена, но запущены не все службы" || true
    fi
}

RB_GUARD_TIMED=0                        # таймер сторожа стоял, когда rollback его остановил (ловушка взводит его снова)
rollback_rescue() {  # ловушка rollback с останова служб: журнал лежит — довести; нет — разложенное прочь, сторож назад, части вверх
    local rc=$?
    trap - EXIT                                # доводка сама не должна запускать эту ловушку во вложенной оболочке
    rm -f "$UPDATE_RUNNING"
    [[ "$rc" -eq 0 ]] && return 0
    # журнал лежит — точка невозврата пройдена: «на том, что есть» значило бы запуск на смеси версий
    if [[ -f "$PREV_RETURN" ]]; then
        warn "откат прервался (код $rc) — довожу возврат по журналу" || exec >/dev/null 2>&1
        prev_return_settle || true
        return 0
    fi
    # журнала нет — откат не начался: копии «рядом» прочь, сторож — как был, службы — на нынешней версии
    prev_data_stages_gone || true
    update_guard_rearm "$RB_GUARD_TIMED" || true
    warn "откат прервался (код $rc) — запускаю службы на том, что есть" || true
    parts_start || true
}

cmd_rollback_forget() {  # rollback --forget — снимок прочь: пути назад больше нет
    # снимок при живом журнале не убирается: сначала довести возврат, которому он нужен
    if prev_return_settle_first; then
        ok "прерванный возврат на v$PR_PREV доведён — снимка больше нет" || true
        return 0
    fi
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
    if prev_gw_sides_any; then log "шлюзы уберут свои снимки по сроку сами"; fi
    local typed=""
    read -r -p "Для подтверждения набери forget: " typed || typed=""
    [[ "$typed" == "forget" ]] || die "слово не совпало — снимок не убран, ничего не менялось"
    update_lock -n || die "уже идёт обновление, фиксация или откат — дождись их конца"
    trap 'rm -f "$UPDATE_RUNNING"' EXIT
    # под замком — заново: пока ждали слово, следующее обновление могло снять свой снимок
    if [[ ! -d "$PREV_DATA" || "$(prev_data_get PREV)" != "$prev" ]] \
       || { ! prev_data_sealed && [[ -f "$UPDATE_GUARD" || -f "$UPDATE_HOLD_FILE" ]]; }; then
        die "снимок данных за это время сменился — ничего не менялось"
    fi
    # слово набрано и всё перепроверено — снятие снимка Ctrl-C и закрытый терминал не обрывают на середине
    trap '' INT TERM HUP PIPE
    prev_data_gone
    venv_prune                             # прежнее окружение держал только снимок
    rm -f "$UPDATE_RUNNING"
    ok "снимок данных v${prev:-?} убран — вернуться на v${prev:-?} больше нельзя"
}

sweep_days() {  # sweep_days АРГУМЕНТЫ… → SWEEP_DAYS; не по форме — строка, 1 (ничего не тронуто)
    SWEEP_DAYS="$PREV_DATA_DAYS"
    case "$#:${1:-}" in
        0:) ;;
        1:--far) SWEEP_DAYS="$PREV_DATA_FAR_DAYS" ;;
        *) warn "usage: awg-bot __prev_data_sweep [--far]"; return 1 ;;
    esac
}

prev_data_orphan() {  # prev_data_orphan ДНЕЙ — 0: снимок не зафиксирован, решать его некому (ни сторожа, ни удержания, ни отметок хода) и он старше срока
    local at f
    for f in "$UPDATE_GUARD" "$UPDATE_HOLD_FILE" "$UPDATE_POST" "$PREV_RETURN"; do
        if [[ -e "$f" ]]; then return 1; fi
    done
    at="$(prev_data_get AT)"
    [[ "$at" =~ ^[0-9]{1,12}$ ]] || return 1
    (( $(prev_data_now) - at >= $1 * 86400 ))
}

cmd_prev_data_sweep() {  # __prev_data_sweep [--far] — уборка по сроку (--far — по дальнему пределу); итог одной строкой в stdout, код 0
    # Зовёт такт: none — снимка нет; pending ВЕРСИЯ — обновление не зафиксировано
    # (и срок снимка, который решать некому, не вышел);
    # kept ВЕРСИЯ ДО — хранится до секунды эпохи ДО; dropped ВЕРСИЯ — убран по
    # сроку; busy — идёт обновление, фиксация или откат (в следующий раз).
    require_root
    sweep_days "$@" || return 1
    if [[ ! -d "$PREV_DATA" ]]; then echo "none"; return 0; fi
    local prev done_at; prev="$(prev_data_get PREV)"; done_at="$(prev_data_get DONE)"
    if ! prev_data_sealed; then
        # обычно его ещё решит фиксация или откат; решать некому и срок вышел — убирается, как зафиксированный:
        # в снимке база, токен и ключи, бессрочно они рядом с кодом не лежат
        if ! prev_data_orphan "$SWEEP_DAYS"; then echo "pending ${prev:-?}"; return 0; fi
    elif ! prev_data_expired "$SWEEP_DAYS"; then
        [[ "$done_at" =~ ^[0-9]{1,12}$ ]] || done_at=0
        echo "kept ${prev:-?} $(( done_at + SWEEP_DAYS * 86400 ))"
        return 0
    fi
    if ! update_lock -n; then echo "busy"; return 0; fi
    # пока замок не взят, снимок мог смениться или уйти под чужим действием
    if ! prev_data_sealed && ! prev_data_orphan "$SWEEP_DAYS"; then update_unlock; echo "busy"; return 0; fi
    # живой журнал возврата — снимок нужен его доводке: в следующий раз
    if [[ -f "$PREV_RETURN" ]]; then update_unlock; echo "busy"; return 0; fi
    prev_data_gone
    venv_prune
    rm -f "$UPDATE_RUNNING"
    echo "dropped ${prev:-?}"
}
