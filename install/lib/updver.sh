# install/lib/updver.sh — часть awg-bot.sh: что поставка знает о себе и о базе —
# версия совместимости (compat_floor), номер схемы базы (schema_step,
# db_schema_read, schema_back_why), вид хранилища бота (ui_kind, ui_store_drop),
# версия дерева (tree_version) и сравнение версий (version_lt). Зовут обе половины
# обновления, сторож, откат набора и rollback. Не запускается сам: awg-bot.sh
# читает его при разборе вслед за update.sh; номер схемы и вид хранилища — шапка
# update.sh.

compat_floor() {  # compat_floor [DIR] — версия совместимости кода в DIR (по умолчанию — установленного); пусто — не прочитана
    # код — всегда 0: «не прочитана» — пустой вывод, а не отказ; вызывающие читают его простым
    # присваиванием под set -e, и код sed (файла нет) обрывал бы их на месте, мимо их собственной ветки
    local v                                # строка — первая
    v="$(sed -n 's/^COMPAT_FLOOR *= *"\([0-9][0-9.]*\)".*/\1/p' "${1:-$INSTALL_DIR}/awgbot/core/compat.py" 2>/dev/null)" || v=""
    [[ -z "$v" ]] || printf '%s\n' "${v%%$'\n'*}"
    return 0
}

schema_step() {  # schema_step [DIR] — номер схемы базы, к которому приводит код в DIR (SCHEMA_STEP); строки нет или она не число — код 1, вывода нет
    # Строку несёт каждая поставка 5.x: её нет — маяк не прочитан, а по догадке
    # «0» решались бы снимок данных и отказ понижения
    local n
    n="$(sed -n 's/^SCHEMA_STEP *= *\([0-9][0-9]*\) *$/\1/p' "${1:-$INSTALL_DIR}/awgbot/core/compat.py" 2>/dev/null)" || n=""
    n="${n%%$'\n'*}"
    [[ "$n" =~ ^[0-9]{1,9}$ ]] || return 1
    printf '%s' "$((10#$n))"
}
schema_step_why() {  # schema_step_why [DIR] — причина «номер схемы поставки в DIR не прочитан» словами
    printf '%s' "номер схемы базы поставки не прочитан: ${1:-$INSTALL_DIR}/awgbot/core/compat.py"
}

ui_kind() {  # ui_kind [DIR] — вид хранилища бота у кода в DIR (UI_KIND); строки нет или она не по форме — код 1, вывода нет
    local k
    k="$(sed -n 's/^UI_KIND *= *"\([A-Za-z0-9._/-]*\)" *$/\1/p' "${1:-$INSTALL_DIR}/awgbot/core/compat.py" 2>/dev/null)" || k=""
    k="${k%%$'\n'*}"
    [[ -n "$k" ]] || return 1
    printf '%s' "$k"
}

ui_store_drop() {  # после снимка второй половины: вид хранилища бота сменился (UPDATE_DATA_UI) — файлы хранилища с места прочь
    # Шагов схемы у хранилища бота нет, а хранилище чужого вида новый бот не открывает (выходит без
    # перезапуска): прежнее уже в снимке, новый бот начнёт с чистого. Выпуск, который захочет переделать
    # хранилище на месте, заменит эту строку своим шагом. Отложенные ui.db.broken-* — не файлы набора
    [[ "${UPDATE_DATA_UI:-0}" == "1" ]] || return 0
    local f list
    list="$(prev_data_db_files "$BOT_DATA_DIR")" || list=""
    [[ -n "$list" ]] || return 0
    while IFS= read -r f; do
        rm -f "$f" || die "хранилище бота прежнего вида не убрано ($f) — обновление отменено, возвращаю прежнюю версию"
    done <<< "$list"
    log "хранилище бота прежнего вида убрано: v$(tree_version "$INSTALL_DIR") его не откроет, а прежнее — в снимке данных"
}

DB_SCHEMA=0; DB_SCHEMA_WHY=""; DB_TABLES=0
db_schema_read() {  # номер схемы базы (PRAGMA user_version) → DB_SCHEMA, число таблиц → DB_TABLES; файла нет — 0 и 0; 1 — не прочитан (причина в DB_SCHEMA_WHY)
    # Только на чтение (mode=ro) и интерпретатором окружения установки: программы
    # sqlite3 на хосте может не быть, а модуль sqlite3 есть у любого Python.
    # Не прочитан — не «ноль»: по нему решается, нужен ли снимок данных и
    # прочтёт ли базу понижение, а по догадке ни то, ни другое не решить.
    # Файл без единой таблицы — та же «базы нет» (такой оставляет открытие базы
    # слоем, который создаёт файл): решает вызывающий по DB_TABLES.
    local db="$DATA_DIR/bot.db" py out rc=0
    DB_SCHEMA=0; DB_SCHEMA_WHY=""; DB_TABLES=0
    [[ -f "$db" ]] || return 0
    py="$(command -v python3 2>/dev/null || true)"
    if [[ -x "$INSTALL_DIR/venv/bin/python" ]]; then py="$INSTALL_DIR/venv/bin/python"; fi
    if [[ -z "$py" ]]; then DB_SCHEMA_WHY="нет Python"; return 1; fi
    # база — агента: открывает её он сам, с пределом времени (part_read — почему)
    out="$(part_run "$(part_owner "$db")" timeout 10 "$py" -I -c 'import os, pathlib, sqlite3, sys
try:
    uri = pathlib.Path(os.path.abspath(sys.argv[1])).as_uri() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True, timeout=5)
    try:
        ver = int(con.execute("PRAGMA user_version").fetchone()[0])
        print(ver, int(con.execute("SELECT count(*) FROM sqlite_master WHERE type = ?", ("table",)).fetchone()[0]))
    finally:
        con.close()
except Exception as e:
    print(str(e).splitlines()[0] if str(e) else type(e).__name__)
    sys.exit(3)' "$db" 2>/dev/null)" || rc=$?
    if [[ "$rc" -eq 0 && "$out" =~ ^([0-9]{1,9})\ ([0-9]{1,9})$ ]]; then
        DB_SCHEMA="${BASH_REMATCH[1]}"; DB_TABLES="${BASH_REMATCH[2]}"
        return 0
    fi
    if [[ "$rc" -eq 3 && -n "$out" ]]; then DB_SCHEMA_WHY="$out"; else DB_SCHEMA_WHY="Python не ответил"; fi
    return 1
}

SCHEMA_BACK=""
schema_back_why() {  # schema_back_why DIR ВЕРСИЯ — поставка в DIR не прочтёт базу (её схема новее) → SCHEMA_BACK; база или номер поставки не прочитаны — 1 (причина в DB_SCHEMA_WHY)
    # Половина правила понижения (вторая — версия совместимости, в cmd_update):
    # шаги схемы односторонние, и код с меньшим номером переделанную базу не
    # прочтёт — назад только вместе с данными на момент обновления.
    local step
    SCHEMA_BACK=""
    db_schema_read || return 1
    step="$(schema_step "$1")" || { DB_SCHEMA_WHY="$(schema_step_why "$1")"; return 1; }
    if (( step < DB_SCHEMA )); then
        SCHEMA_BACK="откат на v$2 невозможен, база новее поставки (схема базы $DB_SCHEMA, поставка знает $step)"
    fi
    return 0
}

tree_version() {  # tree_version DIR — версия поставки в каталоге (awgbot/__version__.py); пусто — не прочитана
    # код — всегда 0, как у compat_floor: пустой вывод решает вызывающий своей веткой
    local v                                # строка — первая
    v="$(sed -n 's/^__version__ *= *"\([0-9][0-9.]*\)".*/\1/p' "$1/awgbot/__version__.py" 2>/dev/null)" || v=""
    [[ -z "$v" ]] || printf '%s\n' "${v%%$'\n'*}"
    return 0
}

version_lt() {  # version_lt A B — A строго старше B (X.Y.Z или X.Y.Z.P)
    [[ -n "$1" && -n "$2" && "$1" != "$2" ]] || return 1
    local low; low="$(printf '%s\n%s\n' "$1" "$2" | sort -V)"
    [[ "${low%%$'\n'*}" == "$1" ]]
}
