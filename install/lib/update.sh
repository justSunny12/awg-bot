# install/lib/update.sh — часть awg-bot.sh: обновление (`update`, вторая
# половина `__post_update`), сторож обновления (`__update_guard`), удержание,
# фиксация и откат набора обновлений (`__update_commit`, `__update_revert`).
# Снимок данных при переходе через версию совместимости и при шаге схемы базы,
# `rollback` — в соседней части rollback.sh, архив выпуска для набора шлюза и
# запуск проверки подписи — в release.sh;
# приведение хоста к возвращённым данным — в prevhost.sh (конфиги AWG, порт sshd),
# previfaces.sh (юниты интерфейсов, ядро) и prevetc.sh (файлы настроек хоста продукта). Копию юнитов приложения в каталог
# прежнего кода (.prev-units, prev_units_save) вторая половина кладёт при
# каждом обновлении: откат кода без снимка возвращает её вместе с кодом. Туда же —
# копию пары выпуска прежней версии (.prev-release, prev_release_save): любой
# возврат кода кладёт её на место, и набор шлюза после отката собирается.
#
# Номер схемы базы. Маяк awgbot/core/compat.py несёт номер схемы, к которому
# приводит поставка (SCHEMA_STEP; строки нет или она не число — номер не
# прочитан, и это отказ, а не 0), у базы он в PRAGMA
# user_version (db_schema_read: только на чтение, Python окружения установки).
# Поставка с номером больше, чем у базы, — повод для снимка (вторая половина);
# с номером меньше — отказ `update` до остановки сервиса тем же правилом, что
# понижение ниже версии совместимости: назад — только `awg-bot rollback`.
# Вид хранилища бота (UI_KIND маяка; меняется вместе с bot/store/schema.py KIND)
# у новой поставки другой, чем у прежнего кода, — тоже повод для снимка; после
# него хранилище прежнего вида уходит с места (ui_store_drop): шагов схемы у него нет.
# Из бота эти глаголы запускает core (группа update, awgbot/core/update/):
# `update` — после проверки подписи, временным юнитом awg-bot-selfupdate-*;
# `__update_guard --alive` и `__update_commit` — юнитом awg-bot-update-commit-*,
# `__update_revert` — awg-bot-update-revert-*, `__update_revert --check` —
# обычным запуском. Сам бот процессов установки не запускает.
#
# Не запускается сам: awg-bot.sh читает его при разборе
# (`. "$SELF_DIR/install/lib/update.sh"`), и пути, утилиты (log, warn, die,
# yaml_*, core_*), сборка окружения и юнита — оттуда. После подмены кода новый
# awg-bot.sh берёт и новые части (exec в cmd_update). Тесты склеивают части
# в один текст (tests/botscript.py).
#
# Шаги окружения новой версии (update_env_steps) — шаг второй половины
# update (cmd_post_update).
#
# Части (install/lib/parts.sh) везде, где под ними меняется код, — обновление,
# ловушки обеих половин, откат сторожем, откат набора, rollback: стоп — бот, затем
# агент (parts_stop), затем служба хоста (core_stop); запуск — агент, который
# поднимает и службу хоста (Wants=), затем бот (parts_start), а перед запуском —
# владельцы файлов, которые root положил в каталоги частей (parts_owners). Откат
# из ExecStartPre службы хоста саму её не трогает: работающих агента и бота
# останавливает до подмены кода и поднимает после, не дожидаясь (parts_pause,
# parts_resume). Обновление и откат скриптами — только между выпусками 5.x:
# служба хоста есть в коде по обе стороны, и её состояние возвращать в вид
# другой версии не нужно.
#
# Окно сторожа — настройка (agent/updates.yaml в каталоге настроек установки):
# guard_minutes — за сколько минут новая версия должна выйти на связь (2…60,
# по умолчанию 10), guard_boot_minutes — не меньше стольких минут после
# перезагрузки в окне (1…30 и не больше guard_minutes, по умолчанию 5). Читает
# их одна функция (update_guard_window) там, где сторожа взводят или решают:
# вторая половина обновления и __update_guard (таймер, проверка на старте);
# ключа нет или он пуст — умолчание молча; значение не по форме или вне
# пределов — умолчание и одна строка предупреждения. Тексты о сроке называют
# прочитанное значение.
#
# Юнит службы хоста к обвязке маршрутизации порядком (After=) не привязан ни у
# одной роли (сервер — awg-bot-routing.service, шлюз — awg-link-gw.service):
# oneshot с Restart=on-failure держит своё задание запуска, пока
# перезапускается, — отказ обвязки держал бы службу хоста и
# бота до срока попытки (15 минут) и паузы между попытками.

json_str() {  # json_str TEXT → "TEXT" с экранированием для JSON (без переводов строк)
    local s="${1//\\/\\\\}"
    s="${s//\"/\\\"}"
    s="$(printf '%s' "$s" | tr -d '\000-\037')"
    printf '"%s"' "$s"
}

# ── update ───────────────────────────────────────────────────────────────────
locate_tgz() {  # locate_tgz DEFAULT_NAME EXPLICIT → печатает путь или пусто
    # Имя по умолчанию — как у ассета релиза (awg-bot.tgz): его человек и
    # скачивает руками; ищем в текущем каталоге и рядом со скриптом.
    local name="$1" explicit="${2:-}" d
    if [[ -n "$explicit" ]]; then [[ -f "$explicit" ]] && { echo "$explicit"; return; }; die "архив не найден: $explicit"; fi
    for d in "$(pwd)" "$SELF_DIR"; do
        [[ -f "$d/$name" ]] && { echo "$d/$name"; return; }
    done
    return 0
}

# ── подпись выпуска ──────────────────────────────────────────────────────────
# Архив принимает код УСТАНОВЛЕННОЙ поставки (awgbot/core/verify.py и ключи
# awgbot/core/keys/*.pub), а не то, что лежит в самом архиве: проверяемое не
# может ручаться за себя. Модуль запускается файлом, в изолированном режиме
# (-I: ни PYTHONPATH, ни текущий каталог в поиск модулей не попадают), Python —
# окружения установки (PyNaCl стоит там). Всё это — до распаковки архива и до
# остановки сервиса: отказ ничего не меняет. Запуск модуля и разбор его ответа
# (release_verify_run, release_describe, release_key_note) — в части release.sh.
update_stdin_tty() { [[ -t 0 ]]; }   # вопрос «без подписи» — только человеку за терминалом
update_signature_gate() {  # update_signature_gate TGZ UNSIGNED(0|1) — принять архив или отказать (die); зовётся, когда ключи в установленной поставке есть
    local tgz="$1" unsigned="${2:-0}" out rc=0
    SIG_VER=""; SIG_SHA=""; SIG_KEY=""; SIG_KEPT=0
    case "$tgz" in /*) ;; *) tgz="$PWD/$tgz" ;; esac      # модуль запускается из каталога установки
    [[ -x "$INSTALL_DIR/venv/bin/python" ]] \
        || die "подпись не проверить: нет окружения Python установленной поставки ($INSTALL_DIR/venv) — код НЕ подменён, сервис не трогали"
    # Самообновление из чата: подпись уже проверила служба хоста и назвала роль
    # ключа; sha256 — того архива, что она проверила. Архив не тот (или роль не
    # названа как положено) — отметке веры нет, проверка идёт своим чередом.
    if [[ -n "${AWG_BOT_SIGNED:-}" ]]; then
        release_describe "$tgz"
        if [[ "$AWG_BOT_SIGNED" =~ ^(main|spare)$ && "${AWG_BOT_VERIFIED_SHA256:-}" == "$SIG_SHA" ]]; then
            release_key_note "$AWG_BOT_SIGNED"
            log "подпись выпуска v$SIG_VER проверена службой хоста: ключ $SIG_KEY"
            # файл подписи рядом с архивом кладёт она же — тот, что проверяла; набор шлюза сверит его ещё раз
            if [[ -f "$tgz.sig" ]]; then SIG_KEPT=1; fi
            return 0
        fi
        warn "отметка службы хоста о подписи — не от этого архива: проверяю подпись здесь"
    fi
    if [[ -f "$tgz.sig" ]]; then
        out="$(release_verify_run "$tgz" "$tgz.sig")" || rc=$?
        if [[ $rc -eq 0 && "$out" =~ ^ok\ ([0-9][0-9.]*)\ ([0-9a-f]{64})\ (main|spare)$ ]]; then
            SIG_VER="${BASH_REMATCH[1]}"; SIG_SHA="${BASH_REMATCH[2]}"
            release_key_note "${BASH_REMATCH[3]}"
            log "подпись выпуска v$SIG_VER верна: ключ $SIG_KEY"
            SIG_KEPT=1                     # принятая подпись уедет в $RELEASE_DIR вместе с архивом
            return 0
        fi
        case "$out" in
            "подпись выпуска не "*)
                die "$out — код НЕ подменён, сервис не трогали. Скачай awg-bot.tgz и awg-bot.tgz.sig одного выпуска заново и повтори" ;;
        esac
        die "подпись не проверить: модуль проверки установленной поставки не запустился — код НЕ подменён, сервис не трогали"
    fi
    if [[ "$unsigned" != "1" ]]; then
        # у шлюза update человека отказывает по роли: путь без подписи — набор с сервера
        local how="запусти с --unsigned: awg-bot update --unsigned $tgz"
        if is_gateway_role; then how="поставь набором с сервера AWG"; fi
        die "у архива нет подписи — код НЕ подменён, сервис не трогали. Положи рядом $tgz.sig из выпуска или $how"
    fi
    # Без подписи — только человеку за терминалом и только набрав номер версии:
    # согласие по умолчанию (Enter, --yes, труба) означало бы, что подпись
    # снимается любым сценарием, запущенным от root.
    update_stdin_tty || die "обновление без подписи — только из терминала: подтвердить некому (stdin не терминал). Код НЕ подменён, сервис не трогали"
    release_describe "$tgz"
    warn "у архива нет подписи выпуска — проверить, кто его собрал, нечем"
    printf '  архив:  %s\n  версия: %s\n  sha256: %s\n' "$tgz" "$SIG_VER" "$SIG_SHA" >&2
    local typed=""
    read -r -p "Поставить без подписи? Набери номер версии архива: " typed || typed=""
    [[ "$typed" == "$SIG_VER" ]] || die "номер версии не совпал — обновление отменено: код НЕ подменён, сервис не трогали"
    journal_line "update: без подписи, root, $SIG_VER $SIG_SHA"
}
journal_line() {  # journal_line ТЕКСТ — строка на экран и в системный журнал (тег awg-bot); нет logger — только экран
    # вывод установщика из терминала в журнал сам не попадает, а строка о
    # снятой подписи должна остаться и после того, как терминал закрыли
    log "$1"
    if command -v logger >/dev/null 2>&1; then logger -t awg-bot "$1" 2>/dev/null || true; fi
    return 0
}

cmd_update() {
    require_root; require_installed
    local unsigned=0 arg="" a
    for a in "$@"; do
        if [[ "$a" == "--unsigned" ]]; then unsigned=1; elif [[ -z "$arg" ]]; then arg="$a"; fi
    done
    # Отметка работающего установщика (pid в update-running) — до передачи второй половине
    # снимает любой выход: отказ, «нет» на вопросе, Ctrl+C на вопросе (без этого оставался
    # мёртвый pid). Замок отпускается сам с концом процесса. Ловушка — до замка: и отказ
    # «уже идёт обновление» убирает подпись рядом с архивом (update_first_exit)
    UPDATE_TMP=""; UPDATE_NEWVER=""
    trap 'update_first_exit "$?"' EXIT
    # одно обновление за раз: второй апдейтер (повтор шага набора, ручной поверх
    # кнопки) не начинает, пока первый не довёл; замок переходит в __post_update
    update_lock -n || die "уже идёт обновление, фиксация или откат — дождись их конца"
    prev_return_settle                    # прерванный возврат — сначала довести: новое поверх смеси версий не ложится
    # Задание службы хоста — отказ до остановки частей. Замок здесь не отпускается: отказ взявшего замок
    # оставляет агенту отметку отказа первой половины, а отметку update-running снимает ловушка
    jobs_probe "код НЕ подменён, сервис не трогали; повтори позже" || die "$JOBS_WHY"
    [[ -z "${UPDATE_EARLY_FAIL:-}" ]] || rm -f "$UPDATE_EARLY_FAIL"   # отказ прошлого установщика — ему на смену пришёл этот
    local tgz; tgz="$(locate_tgz "awg-bot.tgz" "$arg")"
    [[ -n "$tgz" ]] || die "не найден awg-bot.tgz (в текущем каталоге или рядом со скриптом); укажи путь: awg-bot update <tgz>"
    log "обновление из: $tgz"

    # Подпись выпуска — первой, до распаковки: архив, который не принят, не
    # читает даже tar. Ключи и модуль проверки есть у каждой поставки 5.x: нет
    # их — проверять нечем, и это отказ ворот, а не пропуск проверки.
    SIG_KEPT=0
    update_signature_gate "$tgz" "$unsigned"

    # Всё, что может отказать, — ДО остановки сервиса: распаковка, проверка
    # состава, сборка ядра. Пока это идёт, работает прежний код, и любой отказ
    # ничего не ломает — сервис даже не трогали. Версия поставки проверяется
    # раньше вопросов об удалении данных: отказ «откат невозможен» не должен
    # идти после «Удалить данные?»
    local tmp; tmp="$(mktemp -d)"
    UPDATE_TMP="$tmp"                           # ловушке нужна глобальная: EXIT срабатывает уже вне функции
    # отказ до остановки сервиса — распакованное прочь (та же ловушка: update_first_exit)
    log "распаковываю новый код…"
    # --no-same-owner: архив несёт uid машины, где его собрали; код в /opt — только root
    tar xzf "$tgz" -C "$tmp" --no-same-owner || { rm -rf "$tmp"; die "архив не распаковался: $tgz"; }
    # первая строка — не конвейером в head: под pipefail head, вышедший на первой строке, роняет
    # писателя SIGPIPE (141), и конвейер «падает», когда строк больше одной (так и во всём файле)
    local main; main="$(find "$tmp" -maxdepth 3 -type f -path '*/awgbot/__main__.py')"; main="${main%%$'\n'*}"
    [[ -n "$main" ]] || { rm -rf "$tmp"; die "в архиве нет awgbot/ — не та поставка?"; }
    local src; src="$(dirname "$(dirname "$main")")"
    chown -R root:root "$src"
    # Версия совместимости — граница, ниже которой этот код архивом не
    # возвращается: копии ниже неё не применяются, а данные, которые он уже
    # переписал, прежняя версия не прочтёт. Назад — только вместе с данными на
    # момент обновления: `awg-bot rollback` по снимку (install/lib/rollback.sh).
    # То же правило — у шага схемы базы: поставка с номером схемы меньше, чем у
    # базы, переделанную базу не прочтёт, какой бы ни была её версия. Обхода у
    # правила нет ни для одного из двух условий.
    local floor newver back=""
    floor="$(compat_floor)"; newver="$(tree_version "$src")"
    UPDATE_NEWVER="$newver"                     # отметке отказа первой половины — для строки журнала агента
    # без версии поставки ни граница совместимости, ни шаг схемы, ни сторож (он сверяет версии) не решаются
    if [[ -z "$newver" ]]; then
        rm -rf "$tmp"
        die "в архиве нет версии поставки (awgbot/__version__.py) — код НЕ подменён, сервис не трогали"
    fi
    # линия стоящего кода не прочитана — не узнать, не уводит ли поставка ниже неё: отказ, а не пропуск проверки
    if [[ -z "$floor" ]]; then
        rm -rf "$tmp"
        die "линия совместимости установленного кода не прочитана ($INSTALL_DIR/awgbot/core/compat.py) — код НЕ подменён, сервис не трогали"
    fi
    if [[ -n "$floor" && -n "$newver" ]] && version_lt "$newver" "$floor"; then
        back="откат ниже $floor невозможен"
    elif declare -F schema_back_why >/dev/null 2>&1; then
        if ! schema_back_why "$src" "${newver:-?}"; then
            rm -rf "$tmp"
            die "схема базы $DATA_DIR/bot.db не прочитана ($DB_SCHEMA_WHY) — не узнать, прочтёт ли её v${newver:-?}: код НЕ подменён, сервис не трогали"
        fi
        back="$SCHEMA_BACK"
    fi
    if [[ -n "$back" ]]; then
        rm -rf "$tmp"
        # у шлюза своего пути назад нет: он возвращается только вместе с сервером AWG, а поверх понижение не встанет
        if is_gateway_role; then
            die "$back — шлюз новее поставки: сними установку (sudo awg-bot uninstall) и поставь набором с сервера AWG"
        fi
        if [[ -f "${PREV_DATA:-}/meta" ]]; then
            die "$back: путь назад — awg-bot rollback (снимок данных v$(prev_data_get PREV) от $(prev_data_when "$(prev_data_get AT)"))"
        fi
        die "$back: путь назад — awg-bot rollback, а снимка данных прежней версии здесь нет — остаётся чистая установка"
    fi
    note_installed_digest "$tgz" "$newver"     # архив из выпуска — бэкапы будут знать выпуск

    local wipe=0
    # AWG_UPDATE_KEEP=1 — установщик уже выбрал «обновить, сохранив данные»:
    # второй раз про удаление не спрашиваем
    if [[ "${AWG_UPDATE_KEEP:-0}" != "1" ]] \
       && confirm "Удалить пользовательские данные (БД в $DATA_DIR + настройки $AGENT_CONF, $BOT_CONF + токен бота)?" n; then
        confirm "Точно удалить ВСЕ данные и настройки? Это НЕОБРАТИМО." n && wipe=1 || log "данные оставлены."
    fi

    ensure_python
    ensure_resolver_sets                 # сборка dnsmasq с nftset — до подмены кода, иначе транзит не поднимется
    # программы правил хоста — до подмены кода: без них новая версия не поставит правила. Роль не прочитана —
    # пустая: не узнать, сервер ли это, — только проверка. Отказ уносит распакованное ловушкой первой половины
    local fw_role=""
    fw_role="$(install_role 2>/dev/null)" || fw_role=""
    ensure_fw_tools "$fw_role" " — код НЕ подменён, сервис не трогали"

    # ЯДРО — ДО подмены кода. Версия AmneziaWG прибита к поставке, значит её
    # надо собрать; а собирать надо ПЕРВЫМ делом, пока на диске рабочая
    # установка: не собралось (нет заголовков, апстрим переименовал цель) —
    # ничего не подменяем и сообщаем причину. Иначе хост остался бы с новым
    # кодом и старым ядром, то есть в состоянии, которого мы нигде не проверяем.
    if [[ -f "$src/install/awg.lock" ]]; then
        log "AmneziaWG: версия из поставки — собираю до подмены кода…"
        if ! SRC_CACHE="$SRC_CACHE_DIR" AWG_LOCK="$src/install/awg.lock" bash "$src/install/awg-kernel-install.sh" install; then
            rm -rf "$tmp"
            die "ядро AmneziaWG из поставки не собралось — код НЕ подменён, версия прежняя, сервис не трогали"
        fi
    fi

    # Сторож прошлого обновления, если ещё стоит, — прочь: его прежний код
    # уходит ниже, откат теперь — на версию, работающую сейчас
    update_guard_disarm
    # Старый код — в сторону, а не под нож: отказ копирования (кончилось место,
    # битый архив) возвращает его на место и поднимает сервис. Каталог под него —
    # до остановки: не завёлся — отказ, а части ещё работают. Ловушка — сразу
    # после остановки: с этого момента любой выход не по плану = откат.
    UPDATE_PREV="$INSTALL_DIR/.prev-code"; UPDATE_TMP="$tmp"
    rm -rf "$UPDATE_PREV"; mkdir -p "$UPDATE_PREV"
    log "останавливаю ${SERVICE}, ${AGENT_SERVICE} и ${CORE_SERVICE}…"; parts_stop
    core_stop
    parts_down
    trap update_rescue EXIT
    find "$INSTALL_DIR" -mindepth 1 -maxdepth 1 ! -name venv ! -name .venvs ! -name .prev-code ! -name .hold-code ! -name .drop-code \
        ! -name .prev-data ! -name .release \
        -exec mv -t "$UPDATE_PREV" {} + \
        || die "прежний код не отодвинулся — обновление отменено"
    # код читают агент и бот: каталоги, которые копия заводит, — не под унаследованным umask (sudo с 077)
    ( umask 022; cp -a "$src"/. "$INSTALL_DIR"/ ) || die "новый код не лёг целиком — возвращаю прежний"
    install_dir_open
    chmod +x "$INSTALL_DIR/awg-bot.sh" 2>/dev/null || true
    [[ -x "$INSTALL_DIR/awg-bot.sh" && -f "$INSTALL_DIR/awgbot/__main__.py" ]] || die "новый код лёг не полностью — возвращаю прежний"
    trap - EXIT
    # прежний код остаётся в .prev-code до конца второй половины: её отказ
    # вернёт и его, и окружение (post_update_rescue)
    rm -rf "$tmp"
    export AWG_UPDATE_PREV="$UPDATE_PREV"
    # архив и принятая подпись — второй половине: она сохранит пару для набора шлюза
    case "$tgz" in /*) ;; *) tgz="$PWD/$tgz" ;; esac
    export AWG_UPDATE_TGZ="$tgz" AWG_UPDATE_SIG="${SIG_KEPT:-0}"

    # Дальше — руками НОВОГО скрипта, а не этого.
    #
    # Bash держит функции в памяти процесса с момента разбора файла. Мы только
    # что подменили awg-bot.sh на диске, но install_unit/seed_conf/build_venv в
    # этом процессе — по-прежнему из СТАРОЙ версии. То есть любая их правка не
    # может применить сама себя: она доезжает до сервера и молчит ещё одно
    # обновление. Ровно так юнит однажды остался с устаревшей зависимостью
    # на сервере, уже её не требовавшем.
    #
    # exec, а не вызов: старому процессу после подмены кода делать нечего, а
    # продолжать читать с диска файл, который сменился под ним, — отдельный
    # способ получить мусор в разборе оставшегося хвоста.
    #
    # Токен подключения шлюза — второй половине только приставкой: вход update снял его с экспорта
    # (then_join_hold), и pip, apt и сборка ядра первой половины его не получили
    AWG_UPDATE_THEN_JOIN="${AWG_UPDATE_THEN_JOIN:-}" exec "$INSTALL_DIR/awg-bot.sh" __post_update "$wipe"
}

INSTALLED_DIGEST_FILE="$DATA_DIR/installed-digest"   # «<версия> <sha256>» архива из выпуска — бот перенесёт в базу

release_sha256s() {  # release_sha256s VER → sha256 ассетов выпуска vVER на GitHub (hex, по строке); пусто — нет сети или выпуска
    local repo
    repo="$(yaml_get "$AGENT_CONF/updates.yaml" repo)"
    [[ -n "$repo" ]] || repo="$(yaml_get "$INSTALL_DIR/conf/agent/updates.yaml" repo)"
    [[ -n "$repo" && -n "$1" ]] || return 0
    command -v curl >/dev/null 2>&1 || return 0
    { curl -4 -fsS --connect-timeout 5 --retry 2 --max-time 10 "https://api.github.com/repos/${repo// /}/releases/tags/v$1" 2>/dev/null \
        | grep -oE '"digest" *: *"sha256:[0-9a-f]{64}"' | grep -oE '[0-9a-f]{64}'; } || true
}

note_installed_digest() {  # note_installed_digest TGZ VER — архив совпал с выпуском vVER → installed-digest
    # Метка бэкапа берёт digest выпуска из базы (update_installed_digest), и
    # без него переход на версию бэкапа недоступен. Самообновление кнопкой
    # кладёт его само, ручной `update` — этим файлом: один запрос к GitHub,
    # sha256 архива против ассетов выпуска той же версии. Нет сети или не
    # совпало (своя сборка) — файла нет, прежний прочь: чужой версии он не нужен.
    local tgz="$1" ver="$2" have sums
    rm -f "$INSTALLED_DIGEST_FILE"
    [[ -n "$ver" && -f "$tgz" ]] || return 0
    command -v sha256sum >/dev/null 2>&1 || return 0
    have="$(sha256sum "$tgz" | awk '{print $1}')"
    if [[ -n "${AWG_BOT_VERIFIED_SHA256:-}" && "$have" == "${AWG_BOT_VERIFIED_SHA256:-}" ]]; then
        sums="$have"                       # установщик из трубы уже сверил этот архив с выпуском
    else
        sums="$(release_sha256s "$ver")"
    fi
    if [[ -n "$have" ]] && grep -qxF "$have" <<<"$sums"; then
        mkdir -p "$DATA_DIR"
        agent_mark_put "$INSTALLED_DIGEST_FILE" "$ver $have"$'\n'
        log "целостность: sha256 архива совпал с выпуском v$ver"
    else
        log "целостность: архив не сверен с выпуском v$ver (нет ответа GitHub или своя сборка)"
    fi
    return 0
}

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

update_rescue() {  # ловушка первой половины обновления: прежний код назад, сервис вверх
    local rc=$? back=1
    [[ "$rc" -eq 0 ]] && return 0
    warn "обновление прервалось (код $rc) — возвращаю прежний код и поднимаю сервис"
    if [[ -n "${UPDATE_PREV:-}" && -d "$UPDATE_PREV" ]]; then
        if [[ -z "$(ls -A "$UPDATE_PREV" 2>/dev/null)" ]]; then
            rmdir "$UPDATE_PREV" 2>/dev/null || true    # отодвинуть не успели ничего: прежний код на месте целиком
        else
            restore_prev_code "$UPDATE_PREV" || back=0
        fi
    fi
    if [[ -n "${UPDATE_TMP:-}" ]]; then rm -rf "$UPDATE_TMP"; fi
    # над деревом, где нет целого кода ни одной версии, части не поднимаются: упали бы на старте
    # или пошли бы на смеси файлов двух версий
    if [[ "$back" -eq 1 ]]; then
        parts_start || true
    else
        warn "прежний код вернуть не удалось — части не запущены: код в $INSTALL_DIR неполон, остаток прежнего — в $UPDATE_PREV"
    fi
    update_mark_clear                             # установщик кончился здесь: второй половины не будет
    update_work_drop                              # каталог службы хоста — прочь; архив человека остаётся
}
restore_prev_code() {  # restore_prev_code DIR [nounits] — прежний код из DIR на место нового (окружение не трогает); 1 — неполон
    # Единая точка всех откатов кода (ловушка второй половины, сторож, откат
    # набора, несостоявшийся переход на выпуск копии). Юниты приложения,
    # сохранённые рядом с прежним кодом (prev_units_save), возвращаются вместе с
    # ним — последним шагом, когда прежний код и обвязка уже на месте: юнит бота
    # прежней версии после daemon-reload может запуститься сразу; nounits — их
    # вернёт снимок данных, второй раз не нужно.
    # Подмена — переименованиями, двумя шагами журнала возврата (prevreturn.sh): нынешнее —
    # в .drop-code (шаг out), прежнее — на место (шаг code); шаг, уже записанный в журнал,
    # доводка не повторяет. awg-bot.sh и install уходят последними и приходят первыми:
    # окно «скрипта доводки нет на диске» — четыре переименования, а не удаление дерева.
    # Без журнала (ловушка первой половины, восстановление) .drop-code уходит здесь же.
    local prev="$1" _rc=0 _kernel=0 drop="$INSTALL_DIR/.drop-code" f n
    if ! prev_return_has step out; then
        prev_code_whole "$prev" || return 1
        # Ядро AmneziaWG и утилиты awg собраны по поставке новой версии до подмены
        # кода, и откат их не трогает — об этом строкой, а не молча (пока подмена не начиналась)
        if [[ ! -e "$drop" && -f "$prev/install/awg.lock" && -f "$INSTALL_DIR/install/awg.lock" ]] \
           && ! cmp -s "$prev/install/awg.lock" "$INSTALL_DIR/install/awg.lock"; then
            _kernel=1
        fi
        mkdir -p "$drop"
        while IFS= read -r -d '' f; do
            n="${f##*/}"
            case "$n" in venv|.venvs|.prev-code|.hold-code|.prev-data|.release|.drop-code|install|awg-bot.sh) continue ;; esac
            rm -rf "${drop:?}/$n"; mv -f "$f" "$drop/" 2>/dev/null || true
        done < <(find "$INSTALL_DIR" -mindepth 1 -maxdepth 1 -print0 2>/dev/null)
        for n in install awg-bot.sh; do
            if [[ -e "$INSTALL_DIR/$n" || -L "$INSTALL_DIR/$n" ]]; then
                rm -rf "${drop:?}/$n"; mv -f "$INSTALL_DIR/$n" "$drop/" 2>/dev/null || true
            fi
        done
        if ! prev_return_step step out; then
            # без строки out доводка не узнала бы, что источник уже можно брать по частям: подмена не идёт
            for n in awg-bot.sh install; do
                if [[ -e "$drop/$n" || -L "$drop/$n" ]]; then mv -f "$drop/$n" "$INSTALL_DIR/" 2>/dev/null || true; fi
            done
            while IFS= read -r -d '' f; do mv -f "$f" "$INSTALL_DIR/" 2>/dev/null || true
            done < <(find "$drop" -mindepth 1 -maxdepth 1 -print0 2>/dev/null)
            rmdir "$drop" 2>/dev/null || true
            warn "журнал возврата не пишется ($PREV_RETURN) — подмена кода остановлена, нынешний код на месте: освободи место и повтори"
            return 1
        fi
    fi
    if ! prev_return_has step code; then
        for n in awg-bot.sh install; do
            if [[ -e "$prev/$n" || -L "$prev/$n" ]]; then mv -f "$prev/$n" "$INSTALL_DIR/" 2>/dev/null || true; fi
        done
        while IFS= read -r -d '' f; do
            n="${f##*/}"
            case "$n" in venv|.venvs|.prev-code|.hold-code|.prev-data|.release|.drop-code) continue ;; esac
            mv -f "$f" "$INSTALL_DIR/" 2>/dev/null || true
        done < <(find "$prev" -mindepth 1 -maxdepth 1 -print0 2>/dev/null)
        prev_return_step step code || true          # без строки доводка перенесёт пустой остаток и запишет её сама
    fi
    if [[ "${PR_ON:-0}" != "1" ]]; then rm -rf "$drop" "$prev"; fi
    # пара выпуска снятой версии — прочь, пара прежней (её копия переехала с кодом) — на место
    prev_release_restore "$INSTALL_DIR"
    if [[ "$_kernel" -eq 1 ]]; then warn "ядро AmneziaWG и утилиты awg не откатываются — остаются версии новой поставки"; fi
    # Копии скриптов в /usr/local/sbin — тоже код: ensure_host_autostart уже
    # могла положить скрипты новой версии, и прежний бот остался бы при чужой
    # обвязке (её выполняют юниты при загрузке)
    local _n
    for _n in $(sbin_copies); do
        _rc=0; sbin_copy_sync "$_n" || _rc=$?
        [[ "$_rc" -eq 1 ]] && warn "не удалось вернуть прежнюю копию /usr/local/sbin/$_n"
    done
    # копия юнитов переехала вместе с кодом — отсюда на место (и прочь из каталога установки)
    prev_units_restore "$INSTALL_DIR" "${2:-}"
    return 0
}
# Копии скриптов поставки в /usr/local/sbin, которые выполняют юниты при
# загрузке и режимы --reassert, — по ролям; тот же набор снимают хвост
# uninstall и снос установщиком (wipe_previous). Кладут их сами скрипты при
# развёртывании (--apply, --up, --adopt…), здесь — освежение на обновлении и
# возврат прежних на откате. Скрипты списков шлюза (awg-lan-*) раскладывает
# обвязка шлюза сама.
sbin_copies() {  # имена копий этой роли (роль — из core.env), по строке
    if is_gateway_role; then
        printf '%s\n' routing-gw-setup.sh
    else
        printf '%s\n' routing-host-setup.sh routing-link-setup.sh
    fi
}
# Копия /usr/local/sbin/ИМЯ — по поставке в $INSTALL_DIR/install, если копия
# уже есть (нет — тут её не разворачивали, класть нечего). Содержимое то же,
# а режим сбит (без бита исполнения — юнит не запустит; 0777 — правит кто
# угодно, а выполняет root) — режим 0755, файл не переписывается.
# 0 — копия переписана, 1 — не удалось, 2 — менять нечего, 3 — исправлен режим.
sbin_copy_sync() {  # sbin_copy_sync ИМЯ
    local _dst="/usr/local/sbin/$1" _src="$INSTALL_DIR/install/$1"
    [[ -f "$_dst" && -f "$_src" ]] || return 2
    if cmp -s "$_src" "$_dst"; then
        [[ -n "$(find "$_dst" -maxdepth 0 -perm 0755 2>/dev/null)" ]] && return 2
        chmod 0755 "$_dst" || return 1
        return 3
    fi
    install -m 0755 "$_src" "$_dst" || return 1
}

# Шаблон юнита линков сервера пишет скрипт линка при развёртывании, и обновление
# его не переписывало: порядок остановки с агентом, приехавший в поставке, до
# стоящих серверов не дошёл бы. Текст шаблона — только у скрипта (режим --unit),
# здесь — вызов копией поставки, когда шаблон стоит. Шаблон нового вида прежней
# версии не мешает: откат его не возвращает.
link_unit_refresh() {  # сервер: шаблон юнита линка, отличный от поставки, — переписать и перечитать юниты
    is_gateway_role && return 0
    [[ -f "$LINK_UNIT_TEMPLATE" ]] || return 0
    local out="" rc=0 link="$INSTALL_DIR/install/routing-link-setup.sh"
    out="$(UNIT_TEMPLATE="$LINK_UNIT_TEMPLATE" sh "$link" --unit 2>&1)" || rc=$?
    if [[ "$rc" -ne 0 ]]; then
        local last="${out%$'\n'}"; last="${last##*$'\n'}"
        warn "шаблон юнита линков не переписан (код $rc: ${last:-без вывода}) — после перезагрузки сервера шлюзы" \
             "переподключатся с опозданием; повторить: sudo sh $link --unit"
        return 0
    fi
    if [[ "$out" == *"unit: rewritten"* ]]; then
        ok "шаблон юнита линков переписан: агент останавливается раньше линков"
    fi
    return 0
}

post_update_rescue() {  # ловушка второй половины обновления
    # cmd_update остановил сервис и передал управление сюда через exec. Любой
    # отказ ниже (нет сети для pip, битый конфиг, systemd) оставлял бы НОВЫЙ код
    # на диске и ОСТАНОВЛЕННЫЙ сервис, причём молча: апдейтер запущен из
    # systemd-run с выводом в /dev/null. Поэтому: поднять сервис на том, что
    # есть, и оставить агенту метку итога (update_aborted_mark) — слова о нём
    # строит тот, кто показывает.
    local rc=$? back=0 data=0
    [[ "$rc" -eq 0 ]] && return 0
    # Сбой мог случиться и после запуска частей (последние шаги второй половины): код под
    # работающими частями не меняют — и состояние службы хоста не возвращают в прежний вид, пока
    # она жива (она поставила бы свои таблицы заново поверх откаченного кода)
    parts_stop
    core_stop
    parts_down
    # Переход через версию совместимости или шаг схемы базы: этот прогон снял
    # снимок, а шаги после него могли переписать юниты, досеять настройки и
    # (после запуска) базу — прежнему коду возвращается всё, что было на момент
    # снимка. Данные ложатся рядом первыми: не легли — прежний код не
    # возвращается вовсе (над базой новой версии он не стартует), остаётся
    # новая версия со своим окружением, снимок и прежний код целы
    local keep=0 data_back=0
    if [[ -n "${AWG_UPDATE_PREV:-}" && -d "$AWG_UPDATE_PREV" && "${PREV_DATA_NEW:-0}" == "1" && -f "$PREV_DATA/meta" ]]; then
        if prev_data_stage; then
            data_back=1
        else
            keep=1
            warn "обновление прервалось (код $rc), но $(prev_data_stage_refused) — прежняя версия не возвращена, сервис поднят на новой; $(prev_back_words "вернуть прежнюю, освободив место, — awg-bot rollback")"
        fi
    fi
    if [[ "$keep" -eq 0 ]]; then
        if [[ -n "${AWG_UPDATE_PREV:-}" && -d "$AWG_UPDATE_PREV" ]]; then
            warn "обновление прервалось (код $rc) — возвращаю прежнюю версию и поднимаю сервис"
            if prev_code_whole "$AWG_UPDATE_PREV"; then
                # снимок этого прогона вернёт юниты сам; итог, отметки и метку для агента — исполнитель
                prev_return_begin rescue "$(tree_version "$INSTALL_DIR")" "$(tree_version "$AWG_UPDATE_PREV")" \
                    "$AWG_UPDATE_PREV" "$(prev_return_env)" "$data_back" ""
                prev_return_run || true
                parts_start || true
                return 0
            fi
            venv_rollback
            prev_data_unstage
        else
            venv_rollback
            warn "обновление прервалось (код $rc) — поднимаю сервис на прежнем состоянии"
        fi
    fi
    update_guard_disarm                    # сторож этого прогона, если успел встать: откат уже здесь
    rm -f "$UPDATE_RUNNING" "$UPDATE_POST"
    update_work_drop                       # каталог службы хоста — прочь; архив человека остаётся
    # метка — до запуска: агент читает и снимает её на старте
    local variant=partial
    [[ "$back" -eq 1 ]] && variant=reverted
    [[ "$data" -eq 1 ]] && variant=reverted_with_data
    update_aborted_mark "$variant"
    parts_start || true
}
update_aborted_mark() {  # update_aborted_mark ИСХОД — итог оборванной второй половины меткой для агента: partial | reverted | reverted_with_data; не легла — предупреждение
    # partial — прежняя версия не возвращена; reverted — возвращены код и
    # окружение; reverted_with_data — и данные на момент обновления. Отказ записи
    # запуск службы не отменяет.
    if agent_mark_put "$UPDATE_ABORTED" "$(printf '{"variant": "%s"}' "$1")"$'\n'; then
        return 0
    fi
    warn "метка итога обновления не записана ($UPDATE_ABORTED) — агент не узнает, что обновление прервалось"
    return 0
}
agent_mark_put() {  # agent_mark_put ПУТЬ ТЕКСТ — метка агенту в его каталог данных, целиком и его владельцем; 1 — не легла
    # Каталог данных — агента: на месте имени метки он может держать ссылку, и запись root по имени
    # (переадресацией) переписала бы её цель. Временный файл — уровнем выше, в каталоге root на той же
    # файловой системе (в каталоге агента его подменили бы ссылкой между созданием и записью), затем
    # владелец — агент (метку root 0600 он не прочёл бы) и переименование поверх имени: ссылка на
    # месте метки заменяется, её цель цела, половину метки агент не увидит
    # Пользователя агента нет (хост до заведения частей) — метка остаётся root. Переименование: GNU mv — -T,
    # BSD mv — -h; без них ссылка на каталог на месте имени приняла бы файл внутрь своей цели
    local dst="$1" up
    up="$(dirname "$(dirname "$dst")")"
    ( umask 077
      tmp="$(mktemp "$up/.awg-mark.XXXXXX")" || exit 1
      { printf '%s' "$2" > "$tmp" \
          && { ! getent passwd "$AGENT_USER" >/dev/null 2>&1 || chown -h "$AGENT_USER:$AGENT_USER" "$tmp"; } \
          && { mv -fT "$tmp" "$dst" 2>/dev/null || mv -fh "$tmp" "$dst"; }; } || { rm -f "$tmp"; exit 1; }
    ) 2>/dev/null
}
update_done() {  # обновление доведено: прежние код и окружение больше не нужны
    rm -f "$UPDATE_RUNNING"       # апдейтер отработал — pid в файле больше ничего не значит
    # Обновление со снимком данных (переход через версию совместимости, шаг
    # схемы базы): прежний код не снимается, а уходит в снимок вместе со своим
    # окружением — с этого момента идёт срок хранения, назад — `awg-bot rollback`
    if [[ -n "${AWG_UPDATE_PREV:-}" && -d "$AWG_UPDATE_PREV" ]] && declare -F prev_data_seal >/dev/null 2>&1 \
       && ! prev_data_sealed && prev_data_for "$(tree_version "$AWG_UPDATE_PREV")"; then
        prev_data_seal "$AWG_UPDATE_PREV" "$(cat "$INSTALL_DIR/.venvs/.prev" 2>/dev/null || true)"
    elif [[ -n "${AWG_UPDATE_PREV:-}" ]]; then
        rm -rf "$AWG_UPDATE_PREV"
    fi
    venv_prune
}

# ── вторая половина, прерванная перезагрузкой ────────────────────────────────
# Вторая половина до записи сторожа (снимок, сборка окружения — минуты pip, юниты)
# другого следа не оставляет, а старт службы без сторожа ничего не проверял:
# перезагрузка посреди неё поднимала новый код на прежних окружении и юнитах, без
# службы хоста и без сторожа, а шаг набора счёл бы ступень сделанной. Поэтому
# первой строкой вторая половина пишет отметку $UPDATE_POST (версии и время), а
# снимает её, когда за возврат отвечает уже кто-то другой: сторож (записан до
# старта службы), ловушка второй половины, итог по запросу wipe. Старт службы
# (ExecStartPre юнита службы хоста: `__update_guard --start`) с отметкой и без сторожа —
# возврат прежней версии тем же путём, что у ловушки: данные снимка этого прогона
# — рядом и первыми, затем код и окружение (исполнитель по журналу возврата,
# prevreturn.sh: оборванное посреди доводит следующий запуск службы хоста).
# Отметка не этой установки (версии не
# сходятся с кодом на диске) — прочь без действий. Уведомления нет: итог называет
# прежний процесс по отметке ожидания итога («не обновился до …») и шаг набора
# («сервер не применил ступень»).
UPDATE_POST="$UPDATE_ROOT_DIR/update-post"       # вторая половина идёт: VERSION=, PREV=, AT=

post_get() { local v=""; [[ -f "$UPDATE_POST" ]] && v="$(sed -nE "s/^$1=(.*)$/\1/p" "$UPDATE_POST")" || true; [[ -z "$v" ]] || printf '%s\n' "${v%%$'\n'*}"; }

update_post_mark() {  # первой строкой второй половины: отметка «вторая половина идёт» (переживает перезагрузку)
    [[ -n "${AWG_UPDATE_PREV:-}" && -d "$AWG_UPDATE_PREV" ]] || return 0
    ( umask 077; mkdir -p "$UPDATE_ROOT_DIR" ) 2>/dev/null || true
    ( umask 077
      printf 'VERSION=%s\nPREV=%s\nAT=%s\n' "$(tree_version "$INSTALL_DIR")" "$(tree_version "$AWG_UPDATE_PREV")" \
          "$(date +%s)" > "$UPDATE_POST.part" && mv -f "$UPDATE_POST.part" "$UPDATE_POST" ) \
        || { rm -f "$UPDATE_POST.part"; warn "отметка второй половины обновления не записана — перезагрузка до старта службы оставит новую версию без сторожа"; }
    return 0
}

update_post_return() {  # старт службы с отметкой второй половины и без сторожа: прежняя версия — на место (из ExecStartPre)
    local ver prev cur was with_data=0
    ver="$(post_get VERSION)"; prev="$(post_get PREV)"; cur="$(tree_version "$INSTALL_DIR")"
    AWG_UPDATE_PREV="$INSTALL_DIR/.prev-code"
    was="$(tree_version "$AWG_UPDATE_PREV")"
    if [[ -z "$ver" || "$ver" != "$cur" || -z "$was" || "$was" != "$prev" ]]; then
        rm -f "$UPDATE_POST"                # установку сменили мимо отметки — возвращать нечего
        return 0
    fi
    warn "вторую половину обновления до v$ver прервала перезагрузка — возвращаю v$prev"
    # снимок без meta — недоснятый: снимком не считается, а секреты в нём лежат
    if [[ -d "$PREV_DATA" && ! -f "$PREV_DATA/meta" ]]; then prev_data_gone; fi
    if prev_data_for "$prev" && ! prev_data_sealed; then
        with_data=1
        if ! prev_data_verify; then
            warn "снимок данных v$prev повреждён (не сошёлся с записанным sha256: $PD_BAD) — откат невозможен, новая версия оставлена"
            rm -f "$UPDATE_POST" "$UPDATE_RUNNING"
            return 0
        fi
        if ! prev_data_stage; then
            warn "$(prev_data_stage_refused) — откат невозможен, новая версия оставлена; $(prev_back_words "вернуть прежнюю, освободив место, — awg-bot rollback")"
            rm -f "$UPDATE_POST" "$UPDATE_RUNNING"
            return 0
        fi
    fi
    # из ExecStartPre: юнит, которого у прежней версии не было, — только с автозагрузки (как у сторожа)
    IN_CORE_START=1
    parts_pause
    if ! prev_code_whole "$AWG_UPDATE_PREV"; then
        venv_rollback
        prev_data_unstage
        rm -f "$UPDATE_POST" "$UPDATE_RUNNING"
        parts_resume
        return 0
    fi
    prev_return_begin post "$ver" "$was" "$AWG_UPDATE_PREV" "$(prev_return_env)" "$with_data" ""
    prev_return_run || true
    parts_resume
    return 0
}

# ── отказ первой половины: каталог службы хоста и отметка для агента ─────────
# Каталог, в который служба хоста положила архив и подпись (/tmp/awg-core-update-*),
# установщик убирает целиком на любом своём выходе (update_work_drop); архив
# человека и каталог внешнего установщика после отказа остаются, как всегда, —
# прочь только подпись рядом с архивом. Отказ первой половины
# до остановки службы службу не перезапускает: агент, записавший отметку
# ожидания итога, сам узнаёт, что ступень не встала (шаг набора, ответ шлюза
# серверу), а сама отметка дожила бы до любого следующего перезапуска и принесла
# запоздалое «не обновился до …». Поэтому такой отказ оставляет агенту отметку
# $UPDATE_EARLY_FAIL: на старте процесс снимает по ней отметку ожидания итога без
# второго итога. Её снимает и каждая новая первая половина, взявшая замок.
UPDATE_EARLY_FAIL="$DATA_DIR/update-first-failed"

update_work_drop() {  # подпись рядом с архивом из /tmp — прочь; каталог службы хоста с архивом — целиком
    # Каталог заводит служба хоста (root, 0700, случайное имя) и называет архив в нём (AWG_UPDATE_CLEANUP).
    # Убирается только прямой родитель архива с этим началом имени, свой и не ссылка: путь пришёл
    # окружением, а архив человека и чужие каталоги не трогаются
    local tgz="${AWG_UPDATE_CLEANUP:-}" dir
    case "$tgz" in
        */../*|*/..) ;;                    # «..» уводит из /tmp куда угодно, а шаблон ниже его пропустил бы
        /tmp/*) [[ ! -f "$tgz" ]] || rm -f "$tgz.sig" ;;
    esac
    dir="${tgz%/*}"
    if [[ "$tgz" == */* && "$dir" =~ ^/tmp/awg-core-update-[A-Za-z0-9_]+$ && -d "$dir" && ! -L "$dir" && -O "$dir" ]]; then
        rm -rf "$dir"
    fi
    return 0
}

# Отметка своего временного каталога: установщик кладёт её сразу после `mktemp -d`, в который
# собирает или переносит архив. После обновления убирается только каталог с ней — каталог, где
# лежал архив человека (с его же файлами рядом), её не несёт и остаётся целиком, архив в нём
# убирает сам человек. Признак — содержимое, положенное создателем, а не имя пути из окружения.
UPDATE_OWN_MARK=".awg-bot-installer-tmp"

own_tmp_marked() {  # own_tmp_marked DIR — свой временный каталог установщика: не ссылка, наш, с отметкой (не ссылкой)
    # в чужой каталог (mktemp -d — 0700, root) отметку положить некому, кроме root; каталог с битом sticky
    # (/tmp, /var/tmp — root их владелец) общий, отметку в него кладёт любой
    [[ ! -L "$1" && ! -k "$1" && -O "$1" && -f "$1/$UPDATE_OWN_MARK" && ! -L "$1/$UPDATE_OWN_MARK" ]]
}

update_cleanup_drop() {  # свой временный каталог установщика с архивом (AWG_UPDATE_CLEANUP) — прочь после обновления
    # Архив службы хоста (путь файла) здесь не трогается: он уходит вместе с её каталогом
    # (update_work_drop). Проверка «..» — та же, что у cleanup_delivery: путь пришёл окружением, а rm -rf
    local what="${AWG_UPDATE_CLEANUP:-}"
    case "$what" in
        */../*|*/..) log "каталог поставки оставлен (путь с «..»): $what"; return 0 ;;
    esac
    # только прямой потомок /tmp, как у mktemp -d: «/tmp//» прошёл бы проверку владельца (/tmp — root), а
    # отметку прямо в /tmp может положить любой
    [[ "$what" =~ ^/tmp/[^/]+$ ]] || return 0
    [[ -d "$what" ]] || return 0
    if own_tmp_marked "$what"; then
        rm -rf "$what"
    else
        # без отметки — и каталог набора шлюза (его убирает сам набор), и каталог человека
        log "каталог с архивом оставлен: $what"
    fi
    return 0
}

update_first_exit() {  # update_first_exit КОД — выход первой половины до остановки службы
    local rc="${1:-0}"
    if [[ -n "${UPDATE_TMP:-}" ]]; then rm -rf "$UPDATE_TMP"; fi
    # отказ у взявшего замок: этот установщик — последний, отметка ожидания итога — о нём
    if [[ "$rc" -ne 0 && "${UPDATE_LOCK_MINE:-0}" == "1" && -n "${UPDATE_EARLY_FAIL:-}" ]]; then
        agent_mark_put "$UPDATE_EARLY_FAIL" "${UPDATE_NEWVER:-}"$'\n' || true
    fi
    update_mark_clear
    update_work_drop
}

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
    # HOLD — id хода или команды набора (0 — не шаг набора)
    ( umask 077; printf 'VERSION=%s\nPREV=%s\nAT=%s\nHOLD=%s\n' "$ver" "$prev" "$(date +%s)" \
        "$(hold_id)" > "$UPDATE_GUARD" )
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
    if [[ "$mode" == "--start" ]]; then update_lock -n || return 0; else update_lock -w 120 || return 0; fi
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

update_env_steps() {  # окружение новой версии: вторая половина update и восстановления (без режимов)
    # Одна функция на оба пути: восстановление с переходом на выпуск бэкапа
    # раньше копировало шаги руками и теряло их (ping, резолвер, проверка conf)
    ensure_python
    ensure_ping
    build_venv
    # пользователи и каталоги частей — до юнитов (юниты их называют) и до досева (его копирует
    # пользователь части): хост, где частей ещё не заводили, получает их здесь, а не отказ запуска
    parts_users
    parts_dirs
    install_unit
    ensure_awg_module_loaded
    adopt_resolver                         # dns1 уже приватный — резолвер под опеку бота
    seed_conf                              # досеять НОВЫЕ файлы настроек этой версии
                                           # (существующие не трогаем — idempotent)
    # Автозагрузка и копии скриптов в /usr/local/sbin — последними: отказ
    # любого шага выше откатывает код, и копии новой версии раньше отказа
    # были бы лишней работой отката
    ensure_host_autostart
}

cmd_post_update() {
    # Вторая половина обновления, исполняется УЖЕ НОВЫМ скриптом (см. cmd_update).
    require_root
    trap post_update_rescue EXIT
    local wipe="${1:-0}"
    export AWG_IN_UPDATE=1                 # build_venv держит прежнее окружение до конца
    # Отметка «вторая половина идёт» — раньше первого необратимого шага: перезагрузка
    # до сторожа возвращает прежнюю версию на старте службы (update_post_return)
    update_post_mark
    # Снимок данных — первым делом: до него на хосте менялись только код и
    # (позже) ссылка venv, и ловушка возвращает их без потерь. Всё ниже
    # (юниты, досев настроек, запуск с переписью базы) прежняя версия сама
    # назад не прочтёт — поэтому отказ снимка (нет места, копирование) отменяет
    # обновление здесь. Прежний снимок следующее обновление снимает.
    # Юниты прежней версии — рядом с её кодом при любом обновлении, до
    # install_unit: откат кода без снимка данных (сторож, откат набора, эта
    # ловушка) иначе оставил бы юниты новой версии над прежним кодом. Пара
    # выпуска прежней версии — туда же и до release_keep: иначе после возврата
    # кода набор шлюза не из чего собрать.
    prev_units_save "${AWG_UPDATE_PREV:-}"
    prev_release_save "${AWG_UPDATE_PREV:-}"
    prev_data_begin "$wipe"
    ui_store_drop
    update_env_steps
    link_unit_refresh

    # удержание прошлого хода набора: ручной update, wipe, переход через
    # версию совместимости и шаг схемы базы его снимают (откатываться туда
    # больше нельзя или незачем); после перехода удержание складывается заново —
    # из версии перед ним, и держится вместе со снимком её данных
    if [[ "$(hold_id)" == "0" || "$wipe" -eq 1 || -n "${UPDATE_DATA_WHY:-}" ]] || update_crosses_floor; then
        update_hold_drop
    fi

    if [[ "$wipe" -eq 1 ]]; then
        warn "удаляю данные и настройки по твоему запросу…"
        rm -rf "$DATA_DIR"/*.db "$DATA_DIR"/*.db-* 2>/dev/null || true
        # роль и пути хоста (core.env) остаются: без них перенастройка не поставит юнит службы хоста той роли;
        # каталог данных бота уходит целиком, как и его настройки
        rm -rf "$AGENT_CONF" "$BOT_CONF" "$BOT_DATA_DIR" 2>/dev/null || true
        rm -f "$CORE_CONF"/bot.env* 2>/dev/null || true
        warn "данные удалены — потребуется reconfigure перед стартом."
        update_done
        rm -f "$UPDATE_POST"
        trap - EXIT                            # это итог по запросу, не отказ: ловушке нечего спасать
        # код уже новый и остаётся: пара выпуска — его, иначе набор шлюза собирался бы из прежней;
        # архив и каталоги поставки — прочь, как на обычном конце обновления
        release_keep || true
        update_cleanup_drop
        update_work_drop
        die "запусти: sudo awg-bot reconfigure"
    fi
    # окружение уже новое, служба ещё не стартовала: база — прежней схемы, инструмент читает её

    # Сторож — до старта: отметка жизни прошлых запусков стирается, таймер
    # взведён раньше, чем новый процесс может её написать. Не взвёлся — как
    # раньше: прежняя версия снимается сразу после старта.
    local guarded=0
    if update_guard_due; then
        update_guard_window                # окно из настроек — до таймера и до строки о сроке
        update_guard_disarm                # сторож прошлого обновления, если ещё стоит
        update_guard_write
        if update_guard_arm; then
            guarded=1
        else
            warn "сторож обновления не взведён (systemd-run) — прежняя версия снимается сразу"
            rm -f "$UPDATE_GUARD" "$UPDATE_GUARD_SEEN"
        fi
    fi

    # за возврат отвечает сторож (он уже записан) — или его нет: отметка второй половины прочь
    rm -f "$UPDATE_POST"
    # Агент не запустился — отказ второй половины: ловушка вернёт прежнюю версию. Бот — нет: обновление
    # он не решает (отметку жизни пишет агент), а его отказ виден строкой и чинится без отката
    local up=0
    parts_start || up=$?
    if [[ "$up" -eq 1 ]]; then exit 1; fi
    sleep 1
    # отметку жизни пишет агент: прежняя сборка ядра уходит, когда на связи он
    up=0; parts_check "перезапущен" || up=$?
    if [[ "$up" -ne 1 ]]; then
        [[ "$guarded" -eq 1 ]] || prune_old_kernel_builds
    fi
    if [[ "$guarded" -eq 1 ]]; then
        # прежние код, окружение и сборка ядра ждут отметку жизни нового процесса
        ok "прежняя версия хранится, пока новая не выйдет на связь: сторож посмотрит через $(minutes_ru "$UPDATE_GUARD_MIN")"
    else
        # без сторожа прежнее не ждёт: снимается сразу; при переходе через версию
        # совместимости оно уходит в снимок данных (update_done) — назад тогда
        # только `awg-bot rollback`
        update_done
    fi
    trap - EXIT
    # архив выпуска и подпись — для набора шлюза; после снятия ловушки: отказ
    # сохранить пару — не повод откатывать состоявшееся обновление
    release_keep || true
    ok "Обновление завершено."
    update_cleanup_drop
    update_work_drop                       # каталог службы хоста, где лежал архив, — тоже
    # Отметку работающего установщика ставил этот процесс (замок взят первой
    # половиной, exec сохранил pid): без сторожа её уже сняло update_done, под
    # сторожем — снять здесь, установщик кончил работу. Повторно выданный pid
    # иначе выглядел бы для бота идущей установкой до фиксации.
    if [[ "$(head -n1 "$UPDATE_RUNNING" 2>/dev/null || true)" == "$$" ]]; then
        rm -f "$UPDATE_RUNNING"
    fi
    # Шлюз, подключаемый командой поверх стоящего агента другой версии
    # (установщик --join): подключение — теперь, новым кодом; токен — окружением, не в argv.
    # Обновление к этому месту закончено — замок установки (fd 9) отпускается: сопряжение
    # идёт долго, и сторож обновления должен его получить
    if [[ -n "${AWG_UPDATE_THEN_JOIN:-}" ]]; then
        exec 9>&-
        AWG_JOIN_TOKEN="$AWG_UPDATE_THEN_JOIN" exec "$SELF_PATH" __join
    fi
}

prune_old_kernel_builds() {
    # Прежние сборки ядра — долой, но ровно тогда, когда откат уже не нужен:
    #  • совместимая смена тега — после успешного старта на новом модуле, то
    #    есть здесь;
    #  • смена поколения — только на финале переезда профилей: до него старый
    #    интерфейс ещё обслуживает людей, и путь назад должен оставаться.
    [[ -f "$AWG_LOCK_FILE" ]] || return 0
    local want applied target
    want="$(lock_get AWG_GENERATION)"; applied="$(awg_state_get AWG_GENERATION_APPLIED)"
    target="$(awg_state_get AWG_GENERATION_TARGET)"
    # числа — и только числа: в сравнении bash разбирает значение как выражение
    # (подстановка команды в нём исполнилась бы), а файл состояния пишет бот.
    # Не число — сборку оставляем: убрать путь назад по испорченному файлу нельзя
    if [[ -n "$applied" && ! "$applied" =~ ^[0-9]{1,9}$ ]] || [[ -n "$want" && ! "$want" =~ ^[0-9]{1,9}$ ]]; then
        log "прежняя сборка ядра оставлена: поколение в файле состояния не число"
        return 0
    fi
    if [[ -n "$target" ]] || { [[ -n "$want" && -n "$applied" ]] && (( want > applied )); }; then
        log "прежняя сборка ядра оставлена до финала переезда профилей"
        return 0
    fi
    SRC_CACHE="$SRC_CACHE_DIR" AWG_LOCK="$AWG_LOCK_FILE" bash "$INSTALL_DIR/install/awg-kernel-install.sh" prune \
        || log "прежние сборки ядра не убраны — уберёт следующее обновление"
}

