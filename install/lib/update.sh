# install/lib/update.sh — часть awg-bot.sh: обновление (`update`, вторая
# половина `__post_update`), сторож обновления (`__update_guard`), удержание,
# фиксация и откат набора обновлений (`__update_commit`, `__update_revert`).
# Снимок данных при переходе через версию совместимости и при шаге схемы базы,
# `rollback` и архив выпуска для набора шлюза — в соседней части rollback.sh;
# приведение хоста к возвращённым данным — в prevhost.sh (конфиги AWG, юниты
# интерфейсов, порт sshd, отметки пары), prevetc.sh (файлы настроек хоста
# продукта) и prevzone.sh (гостевой экземпляр и зона резерва — пути возврата со
# снимком снимают их до подмены кода). Копию юнитов приложения в каталог
# прежнего кода (.prev-units, prev_units_save) вторая половина кладёт при
# каждом обновлении: откат кода без снимка возвращает её вместе с кодом.
#
# Пара серверов. До остановки сервиса update зовёт сторож занятости резерва
# (reserve_busy_guard, tools/rsvbusy.py) и предупреждение о паре после смены
# выпуска (reserve_after_gate, tools/rsvafter.py). Первая половина этой версии
# отмечает для второй, что предупреждение уже было (AWG_UPDATE_PAIR_SAID=1); без
# отметки вторая половина печатает его строкой до старта службы и повторяет
# последним, после «Обновление завершено» (reserve_after_late).
#
# Номер схемы базы. Маяк awgbot/core/compat.py несёт номер схемы, к которому
# приводит поставка (SCHEMA_STEP; строки нет — 0), у базы он в PRAGMA
# user_version (db_schema_read: только на чтение, Python окружения установки).
# Поставка с номером больше, чем у базы, — повод для снимка (вторая половина);
# с номером меньше — отказ `update` до остановки сервиса тем же правилом, что
# понижение ниже версии совместимости: назад — только `awg-bot rollback`.
# Из бота эти глаголы запускает core (группа update, awgbot/core/update/):
# `update` — после проверки подписи, временным юнитом awg-bot-selfupdate-*;
# `__update_guard --alive` и `__update_commit` — юнитом awg-bot-update-commit-*,
# `__update_revert` — awg-bot-update-revert-*, `__update_revert --check` —
# обычным запуском. Сам бот процессов установки не запускает.
#
# Не запускается сам: awg-bot.sh читает его при разборе
# (`. "$SELF_DIR/install/lib/update.sh"`), и пути, утилиты (log, warn, die,
# yaml_*, env_*), сборка окружения и юнита — оттуда. После подмены кода новый
# awg-bot.sh берёт и новые части (exec в cmd_update). Тесты склеивают части
# в один текст (tests/botscript.py).
#
# Шаги окружения новой версии (update_env_steps) — шаг второй половины
# update (cmd_post_update).
#
# core (юнит awg-core) останавливается везде, где под ним меняется код:
# обновление (после остановки бота), ловушка второй половины, откат сторожем,
# откат набора; поднимает его запуск бота (Wants). Откат на версию без core
# (core_state_to_legacy) возвращает его состояние в прежний вид: блокировки из
# набора inet awg_bot_drop — правилами iptables FORWARD, перехват DNS и отказ
# DoT из inet awg_bot_dns — правилами iptables, таблица VPN-транзита
# inet awg_bot_route снимается (прежняя версия ставит свою маркировку при
# сверке, наученные адреса набираются заново); таблицы — только после того, как
# правила встали; каталог состояния core — прочь целиком (как при uninstall);
# на шлюзе журнал транзакции аплинка переписывается в вид прежней версии
# (uplink_txn_to_legacy), временные копии конфигов обвязки убираются.
#
# Пока идёт проверка входа файервола прежнего выпуска (его таймер отката
# awg-bot-fw-rollback.timer), update отказывает до остановки сервиса: сначала
# awg-bot firewall confirm или дождаться отката. С 5.0.0 проверку входа держит
# core, таймера нет — проверка снимается при UPDATE_FROM ≥ 5.0.0.
#
# Окно сторожа — настройка (conf/updates.yaml в каталоге настроек установки):
# guard_minutes — за сколько минут новая версия должна выйти на связь (2…60,
# по умолчанию 10), guard_boot_minutes — не меньше стольких минут после
# перезагрузки в окне (1…30 и не больше guard_minutes, по умолчанию 5). Читает
# их одна функция (update_guard_window) там, где сторожа взводят или решают:
# вторая половина обновления и __update_guard (таймер, проверка на старте);
# ключа нет или он пуст — умолчание молча; значение не по форме или вне
# пределов — умолчание и одна строка предупреждения. Тексты о сроке называют
# прочитанное значение.
#
# Откат сторожем из ExecStartPre на загрузке ждёт конца запуска обвязки
# маршрутизации (awg-bot-routing.service, не дольше ROUTING_WAIT_S): её скрипт
# новой версии ставит таблицу перехвата DNS, и перевод состояния к прежнему
# виду, сделанный раньше, её не застал бы. Упорядочить юнит службы хоста после
# обвязки (After=) нельзя: oneshot с Restart=on-failure держит своё задание
# запуска, пока перезапускается, — отказ обвязки (нет юнита dnsmasq) держал бы
# службу хоста и бота без предела.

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
RSV_BUSY_KIND=""; RSV_BUSY_WHY=""
reserve_busy_guard() {  # reserve_busy_guard ДЕЙСТВИЕ [ask [nowait]] — отказ, пока свои пользователи у резерва, здесь пользователи резерва или ждём правки журнала (tools/rsvbusy.py: причины, AWG_RESERVE_IGNORE_WAIT)
    # ask — не отказывать, а отдать вызвавшему вид причины и её слова
    # (RSV_BUSY_KIND: away | guest | wait, RSV_BUSY_WHY; свободен — оба пусты): rollback решает сам.
    # nowait — не ждать состояния второго сервера (`rollback --force`): сторож иначе ждёт его до 20 с,
    # если агент после старта или потери связи его ещё не получил
    RSV_BUSY_KIND=""; RSV_BUSY_WHY=""
    declare -F bot_tool >/dev/null 2>&1 || return 0
    local why rc=0 err line
    err="$(mktemp 2>/dev/null)" || err=""                     # временных файлов нет — сторож без его stderr
    if [[ "${2:-}" == "ask" && "${3:-}" == "nowait" ]]; then
        why="$(bot_tool tools.rsvbusy "$1" --kind --no-wait 2>"${err:-/dev/null}")" || rc=$?
    elif [[ "${2:-}" == "ask" ]]; then
        why="$(bot_tool tools.rsvbusy "$1" --kind 2>"${err:-/dev/null}")" || rc=$?
    else
        why="$(bot_tool tools.rsvbusy "$1" 2>"${err:-/dev/null}")" || rc=$?   # прочий код (нет инструмента, упал) — не помеха
    fi
    if [[ -n "$err" ]]; then
        # stderr сторожа — человеку: «база не прочитана — проверку резерва пропускаю», обход по AWG_RESERVE_IGNORE_WAIT;
        # «состояние второго сервера не получено …» — ещё и в системный журнал: решение принято без него
        if [[ $rc -eq 0 || $rc -eq 3 ]] && [[ -s "$err" ]]; then
            cat "$err" >&2
            line="$(grep -m1 '^состояние второго сервера не получено' "$err" 2>/dev/null)" || line=""
            if [[ -n "$line" ]] && command -v logger >/dev/null 2>&1; then logger -t awg-bot "$line" 2>/dev/null || true; fi
        fi
        rm -f "$err"
    fi
    if [[ $rc -eq 3 && "${2:-}" == "ask" ]]; then
        RSV_BUSY_KIND="${why%%$'\n'*}"; RSV_BUSY_WHY="${why#*$'\n'}"
        return 0
    fi
    if [[ $rc -eq 3 ]]; then die "$1 сейчас невозможно: $why"; fi
    return 0
}
RSV_AFTER=""
reserve_after_note() {  # reserve_after_note ВЕРСИЯ ЛИНИЯ → RSV_AFTER: что перестанет работать в паре серверов после смены выпуска (tools/rsvafter.py); пусто — ничего
    # Пара после обновления или отката остаётся, а направления резерва могут
    # выключиться (выпуск принимающего не младше, линия совместимости одна).
    # Инструмента нет или упал — пусто: предупреждение действию не помеха.
    RSV_AFTER=""
    declare -F bot_tool >/dev/null 2>&1 || return 0
    [[ -n "${1:-}" ]] || return 0
    RSV_AFTER="$(bot_tool tools.rsvafter "$1" "${2:-}" 2>/dev/null)" || RSV_AFTER=""
    return 0
}
reserve_after_gate() {  # reserve_after_gate ВЕРСИЯ ЛИНИЯ — предупредить о паре и спросить человека; 1 — он отказался
    # Вопрос — только человеку за терминалом (как у --unsigned: stdin). Без
    # терминала (обновление из чата службой хоста — там об этом сказал диалог;
    # установщик из трубы) — строка в вывод и дальше.
    reserve_after_note "$@"
    [[ -n "$RSV_AFTER" ]] || return 0
    warn "$RSV_AFTER"
    update_stdin_tty || return 0
    local a=""
    read -r -p "Продолжить обновление? [y/N]: " a || a=""
    [[ "$a" == [yY] ]]
}
RSV_AFTER_LATE=""
reserve_after_late() {  # вторая половина: первая (версией без предупреждения о паре) его не дала — строкой → RSV_AFTER_LATE
    # Первая половина этой версии отмечает себя для второй (AWG_UPDATE_PAIR_SAID=1):
    # предупреждение уже прозвучало до остановки сервиса, второй раз — нет. Отметки нет —
    # первую исполнил прежний установленный код, а он о паре не говорил. Спрашивать уже
    # поздно (служба стоит, код подменён) — только строка сейчас и в конце вывода.
    # «Откуда» — прежняя версия, а не установленная: установлен уже новый код.
    RSV_AFTER_LATE=""
    [[ "${AWG_UPDATE_PAIR_SAID:-0}" != "1" ]] || return 0
    [[ -n "${AWG_UPDATE_PREV:-}" && -d "$AWG_UPDATE_PREV" ]] || return 0
    declare -F bot_tool >/dev/null 2>&1 || return 0
    if is_gateway_role; then return 0; fi             # пара — у серверов AWG
    local new prev
    new="$(tree_version "$INSTALL_DIR")"; prev="$(tree_version "$AWG_UPDATE_PREV")"
    [[ -n "$new" && -n "$prev" ]] || return 0
    RSV_AFTER_LATE="$(bot_tool tools.rsvafter "$new" "$(compat_floor)" "$prev" "$(compat_floor "$AWG_UPDATE_PREV")" 2>/dev/null)" \
        || RSV_AFTER_LATE=""
    if [[ -n "$RSV_AFTER_LATE" ]]; then warn "$RSV_AFTER_LATE"; fi
    return 0
}

# ── подпись выпуска ──────────────────────────────────────────────────────────
# Архив принимает код УСТАНОВЛЕННОЙ поставки (awgbot/core/verify.py и ключи
# awgbot/core/keys/*.pub), а не то, что лежит в самом архиве: проверяемое не
# может ручаться за себя. Модуль запускается файлом, в изолированном режиме
# (-I: ни PYTHONPATH, ни текущий каталог в поиск модулей не попадают), Python —
# окружения установки (PyNaCl стоит там). Всё это — до распаковки архива и до
# остановки сервиса: отказ ничего не меняет.
update_stdin_tty() { [[ -t 0 ]]; }   # вопрос «без подписи» — только человеку за терминалом
release_verify_run() {  # release_verify_run АРГУМЕНТЫ… — verify.py установленной поставки; stdout и stderr — одним текстом; пути — абсолютные
    ( cd "$INSTALL_DIR" && "$INSTALL_DIR/venv/bin/python" -I "$INSTALL_DIR/awgbot/core/verify.py" "$@" ) 2>&1
}
release_describe() {  # release_describe TGZ → SIG_VER, SIG_SHA (версия и sha256 архива, без проверки); отказ — die
    local out rc=0
    out="$(release_verify_run --describe "$1")" || rc=$?
    if [[ $rc -eq 0 && "$out" =~ ^([0-9][0-9.]*)\ ([0-9a-f]{64})$ ]]; then
        SIG_VER="${BASH_REMATCH[1]}"; SIG_SHA="${BASH_REMATCH[2]}"; return 0
    fi
    case "$out" in
        "подпись выпуска не "*) die "$out — код НЕ подменён, сервис не трогали" ;;
    esac
    die "подпись не проверить: модуль проверки установленной поставки не запустился — код НЕ подменён, сервис не трогали"
}
release_key_note() {  # release_key_note РОЛЬ → SIG_KEY (роль ключа словами); запасной — заметно
    SIG_KEY="основной"
    [[ "$1" == "spare" ]] || return 0
    SIG_KEY="запасной"
    # запасным подписывается только выпуск со сменой утраченного основного ключа
    warn "ВНИМАНИЕ: выпуск подписан ЗАПАСНЫМ ключом. Так подписывается только выпуск со сменой утраченного основного ключа — если о смене ключа не объявлялось, не продолжай (Ctrl+C) и разберись"
}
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
        die "у архива нет подписи — код НЕ подменён, сервис не трогали. Положи рядом $tgz.sig из выпуска или запусти с --unsigned: awg-bot update --unsigned $tgz"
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
    [[ -z "${UPDATE_EARLY_FAIL:-}" ]] || rm -f "$UPDATE_EARLY_FAIL"   # отказ прошлого установщика — ему на смену пришёл этот
    local tgz; tgz="$(locate_tgz "awg-bot.tgz" "$arg")"
    [[ -n "$tgz" ]] || die "не найден awg-bot.tgz (в текущем каталоге или рядом со скриптом); укажи путь: awg-bot update <tgz>"
    log "обновление из: $tgz"

    # Подпись выпуска — первой, до распаковки: архив, который не принят, не
    # читает даже tar. Ключей в установленной поставке нет (или нет самого
    # модуля проверки) — переходное состояние: проверять нечем, всё как прежде.
    SIG_KEPT=0
    if [[ -f "$INSTALL_DIR/awgbot/core/keys/main.pub" && -f "$INSTALL_DIR/awgbot/core/verify.py" ]]; then
        update_signature_gate "$tgz" "$unsigned"
    else
        log "подпись выпуска не проверяется: в установленной поставке нет ключей"
    fi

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
        if [[ -f "${PREV_DATA:-}/meta" ]]; then
            die "$back: путь назад — awg-bot rollback (снимок данных v$(prev_data_get PREV) от $(prev_data_when "$(prev_data_get AT)"))"
        fi
        die "$back: путь назад — awg-bot rollback, а снимка данных прежней версии здесь нет — остаётся чистая установка"
    fi
    # Минимум обновления новой поставки (UPDATE_FROM там же): установка ниже
    # сначала идёт на него — шагов перехода с версий ниже в поставке нет, и
    # прыжок через минимум оставил бы conf и обвязку прежней раскладки без
    # единой ошибки. Сторож — здесь, прежним скриптом: вторая половина
    # исполняется уже новым кодом, когда прежний уже отодвинут.
    local have from
    have="$(tree_version "$INSTALL_DIR")"; from="$(update_from "$src")"
    if [[ -n "$have" && -n "$from" ]] && version_lt "$have" "$from"; then
        rm -rf "$tmp"
        local repo; repo="$(yaml_get "$CONF_DIR/updates.yaml" repo)"
        [[ -n "$repo" ]] || repo="$(yaml_get "$INSTALL_DIR/conf/updates.yaml" repo)"
        [[ -n "$repo" ]] || repo="justSunny12/awg-bot"
        # Подпись выпуска — рядом с архивом: установка с ключами подписи без неё
        # откажет. У выпуска без подписи файла нет — тогда прежний
        # /tmp/awg-bot.tgz.sig прочь, чтобы он не лёг рядом с чужим архивом.
        local rel="https://github.com/${repo// /}/releases/download/v$from"
        die "обновиться с v$have сразу до v$newver нельзя — сначала обнови до v$from, архивом с подписью awg-bot.tgz.sig рядом:
curl -4 -fL --connect-timeout 5 --retry 3 --speed-time 10 --speed-limit 1024 -o /tmp/awg-bot.tgz $rel/awg-bot.tgz && { curl -4 -fsL --connect-timeout 5 --retry 3 --max-time 10 -o /tmp/awg-bot.tgz.sig $rel/awg-bot.tgz.sig || rm -f /tmp/awg-bot.tgz.sig; } && sudo awg-bot update /tmp/awg-bot.tgz"
    fi
    note_installed_digest "$tgz" "$newver"     # архив из выпуска — бэкапы будут знать выпуск
    if declare -F reserve_busy_guard >/dev/null 2>&1; then reserve_busy_guard "обновление"; fi
    # Пара серверов: после обновления она останется, а резерв может перестать работать
    if declare -F reserve_after_gate >/dev/null 2>&1 && ! reserve_after_gate "$newver" "$(compat_floor "$src")"; then
        log "обновление отменено: код не подменён, сервис не трогали"
        exit 0                                  # распакованное убирает ловушка
    fi

    local wipe=0
    # AWG_UPDATE_KEEP=1 — установщик уже выбрал «обновить, сохранив данные»:
    # второй раз про удаление не спрашиваем
    if [[ "${AWG_UPDATE_KEEP:-0}" != "1" ]] \
       && confirm "Удалить пользовательские данные (БД в $DATA_DIR + секреты $ENV_FILE + конфиг)?" n; then
        confirm "Точно удалить ВСЕ данные и настройки? Это НЕОБРАТИМО." n && wipe=1 || log "данные оставлены."
    fi

    ensure_python
    ensure_resolver_sets                 # сборка dnsmasq с nftset — до подмены кода, иначе транзит не поднимется

    # ЯДРО — ДО подмены кода. Версия AmneziaWG прибита к поставке, значит её
    # надо собрать; а собирать надо ПЕРВЫМ делом, пока на диске рабочая
    # установка: не собралось (нет заголовков, апстрим переименовал цель) —
    # ничего не подменяем и сообщаем причину. Иначе хост остался бы с новым
    # кодом и старым ядром, то есть в состоянии, которого мы нигде не проверяем.
    if [[ -f "$src/install/awg.lock" ]]; then
        log "AmneziaWG: версия из поставки — собираю до подмены кода…"
        if ! AWG_LOCK="$src/install/awg.lock" bash "$src/install/awg-kernel-install.sh" install; then
            rm -rf "$tmp"
            die "ядро AmneziaWG из поставки не собралось — код НЕ подменён, версия прежняя, сервис не трогали"
        fi
    fi

    # Проверка входа файервола прежней версии ещё идёт (её таймер отката): после смены кода
    # его команда позвала бы уже новую версию, а та об этой проверке не знает — и
    # неподтверждённая таблица осталась бы принятой. Сначала её закончить.
    # (Проверку входа этой версии обновление заканчивает само: срок держит core, его
    # остановка ниже возвращает принятую таблицу, в чат приходит «прервано другим действием».)
    if systemctl is-active --quiet awg-bot-fw-rollback.timer 2>/dev/null; then
        rm -rf "$tmp"
        die "идёт проверка входа файервола — подтверди её (awg-bot firewall confirm) или дождись отката, затем повтори обновление"
    fi

    # Сторож прошлого обновления, если ещё стоит, — прочь: его прежний код
    # уходит ниже, откат теперь — на версию, работающую сейчас
    update_guard_disarm
    log "останавливаю ${SERVICE}…"; systemctl stop "$SERVICE" 2>/dev/null || true
    core_stop
    # Старый код — в сторону, а не под нож: отказ копирования (кончилось место,
    # битый архив) возвращает его на место и поднимает сервис. Ловушка — сразу
    # после остановки: с этого момента любой выход не по плану = откат.
    UPDATE_PREV="$INSTALL_DIR/.prev-code"; UPDATE_TMP="$tmp"
    rm -rf "$UPDATE_PREV"; mkdir -p "$UPDATE_PREV"
    trap update_rescue EXIT
    find "$INSTALL_DIR" -mindepth 1 -maxdepth 1 ! -name venv ! -name .venvs ! -name .prev-code ! -name .hold-code \
        ! -name .prev-data ! -name .release \
        -exec mv -t "$UPDATE_PREV" {} + \
        || die "прежний код не отодвинулся — обновление отменено"
    cp -a "$src"/. "$INSTALL_DIR"/ || die "новый код не лёг целиком — возвращаю прежний"
    install_dir_open
    chmod +x "$INSTALL_DIR/awg-bot.sh" 2>/dev/null || true
    [[ -x "$INSTALL_DIR/awg-bot.sh" && -f "$INSTALL_DIR/awgbot/__main__.py" ]] || die "новый код лёг не полностью — возвращаю прежний"
    trap - EXIT
    # Поставлена версия без core (понижение): его таблицы и принятое состояние ей
    # незнакомы — блокировки она не сняла бы, транзит метил бы выключенных. В прежний
    # вид — здесь: дальше работает скрипт той версии, а он о core не знает.
    [[ -f "$INSTALL_DIR/$CORE_MARK" ]] || core_state_to_legacy
    # прежний код остаётся в .prev-code до конца второй половины: её отказ
    # вернёт и его, и окружение (post_update_rescue)
    rm -rf "$tmp"
    export AWG_UPDATE_PREV="$UPDATE_PREV"
    # архив и принятая подпись — второй половине: она сохранит пару для набора шлюза
    case "$tgz" in /*) ;; *) tgz="$PWD/$tgz" ;; esac
    export AWG_UPDATE_TGZ="$tgz" AWG_UPDATE_SIG="${SIG_KEPT:-0}"
    # предупреждение о паре прозвучало здесь (reserve_after_gate): второй половине его не повторять
    export AWG_UPDATE_PAIR_SAID=1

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
    exec "$INSTALL_DIR/awg-bot.sh" __post_update "$wipe"
}

INSTALLED_DIGEST_FILE="$DATA_DIR/installed-digest"   # «<версия> <sha256>» архива из выпуска — бот перенесёт в базу

release_sha256s() {  # release_sha256s VER → sha256 ассетов выпуска vVER на GitHub (hex, по строке); пусто — нет сети или выпуска
    local repo
    repo="$(yaml_get "$CONF_DIR/updates.yaml" repo)"
    [[ -n "$repo" ]] || repo="$(yaml_get "$INSTALL_DIR/conf/updates.yaml" repo)"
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
        ( umask 077; printf '%s %s\n' "$ver" "$have" > "$INSTALLED_DIGEST_FILE" )
        log "целостность: sha256 архива совпал с выпуском v$ver"
    else
        log "целостность: архив не сверен с выпуском v$ver (нет ответа GitHub или своя сборка)"
    fi
    return 0
}

compat_floor() {  # compat_floor [DIR] — версия совместимости кода в DIR (по умолчанию — установленного); пусто — не прочитана
    local v rc=0                           # код — как у sed (файла нет — не ноль), строка — первая
    v="$(sed -n 's/^COMPAT_FLOOR *= *"\([0-9][0-9.]*\)".*/\1/p' "${1:-$INSTALL_DIR}/awgbot/core/compat.py" 2>/dev/null)" || rc=$?
    [[ -z "$v" ]] || printf '%s\n' "${v%%$'\n'*}"
    return "$rc"
}

update_from() {  # update_from [DIR] — минимум обновления кода в DIR (UPDATE_FROM: с какой версии на него прыгают); пусто — не прочитан
    local v rc=0                           # код — как у sed (файла нет — не ноль), строка — первая
    v="$(sed -n 's/^UPDATE_FROM *= *"\([0-9][0-9.]*\)".*/\1/p' "${1:-$INSTALL_DIR}/awgbot/core/compat.py" 2>/dev/null)" || rc=$?
    [[ -z "$v" ]] || printf '%s\n' "${v%%$'\n'*}"
    return "$rc"
}

schema_step() {  # schema_step [DIR] — номер схемы базы, к которому приводит код в DIR (SCHEMA_STEP); строки нет — 0
    # Поставка без строки — до первого шага схемы: её код базу не переделывает
    local n
    n="$(sed -n 's/^SCHEMA_STEP *= *\([0-9][0-9]*\) *$/\1/p' "${1:-$INSTALL_DIR}/awgbot/core/compat.py" 2>/dev/null)" || n=""
    n="${n%%$'\n'*}"
    [[ "$n" =~ ^[0-9]{1,9}$ ]] || n=0
    printf '%s' "$((10#$n))"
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
    out="$("$py" -I -c 'import os, pathlib, sqlite3, sys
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
schema_back_why() {  # schema_back_why DIR ВЕРСИЯ — поставка в DIR не прочтёт базу (её схема новее) → SCHEMA_BACK; база не прочитана — 1
    # Половина правила понижения (вторая — версия совместимости, в cmd_update):
    # шаги схемы односторонние, и код с меньшим номером переделанную базу не
    # прочтёт — назад только вместе с данными на момент обновления.
    local step
    SCHEMA_BACK=""
    db_schema_read || return 1
    step="$(schema_step "$1")"
    if (( step < DB_SCHEMA )); then
        SCHEMA_BACK="откат на v$2 невозможен, база новее поставки (схема базы $DB_SCHEMA, поставка знает $step)"
    fi
    return 0
}

tree_version() {  # tree_version DIR — версия поставки в каталоге (awgbot/__version__.py); пусто — не прочитана
    local v rc=0                           # код — как у sed (файла нет — не ноль), строка — первая
    v="$(sed -n 's/^__version__ *= *"\([0-9][0-9.]*\)".*/\1/p' "$1/awgbot/__version__.py" 2>/dev/null)" || rc=$?
    [[ -z "$v" ]] || printf '%s\n' "${v%%$'\n'*}"
    return "$rc"
}

version_lt() {  # version_lt A B — A строго старше B (X.Y.Z или X.Y.Z.P)
    [[ -n "$1" && -n "$2" && "$1" != "$2" ]] || return 1
    local low; low="$(printf '%s\n%s\n' "$1" "$2" | sort -V)"
    [[ "${low%%$'\n'*}" == "$1" ]]
}

update_rescue() {  # ловушка первой половины обновления: прежний код назад, сервис вверх
    local rc=$?
    [[ "$rc" -eq 0 ]] && return 0
    warn "обновление прервалось (код $rc) — возвращаю прежний код и поднимаю сервис"
    if [[ -n "${UPDATE_PREV:-}" && -d "$UPDATE_PREV" ]]; then
        restore_prev_code "$UPDATE_PREV"
    fi
    [[ -n "${UPDATE_TMP:-}" ]] && rm -rf "$UPDATE_TMP"
    systemctl start "$SERVICE" 2>/dev/null || true
    update_mark_clear                             # установщик кончился здесь: второй половины не будет
    update_sig_drop                               # подпись рядом с архивом — прочь; архив остаётся, как прежде
}
core_state_to_legacy() {  # откат на версию без core: её состояние — в прежний вид
    # Блокировки устройств core держит набором nft; прежняя версия знает только
    # правила iptables и набор не снимет: адрес, разблокированный после отката,
    # остался бы закрыт. Поэтому адреса набора — правилами в начало FORWARD (как
    # ставила прежняя версия), и только потом таблица снимается: окна без
    # блокировок нет. Принятое состояние core — прочь: к следующему обновлению
    # оно устареет, а core, не найдя его, примет исходным то, что стоит в ядре.
    # core к этому моменту остановлен (core_stop) либо ещё не запущен.
    local a
    if command -v nft >/dev/null 2>&1 && nft list table $CORE_DROP_TABLE >/dev/null 2>&1; then
        for a in $(nft list set $CORE_DROP_TABLE blocked4 2>/dev/null | grep -oE '([0-9]{1,3}\.){3}[0-9]{1,3}' | sort -u); do
            iptables -w 5 -C FORWARD -s "$a/32" -j DROP 2>/dev/null \
                || iptables -w 5 -I FORWARD 1 -s "$a/32" -j DROP 2>/dev/null \
                || warn "блокировка $a не вернулась правилом iptables — проверьте после отката"
        done
        nft delete table $CORE_DROP_TABLE 2>/dev/null || true
        log "блокировки устройств возвращены правилами iptables"
    fi
    # Маркировка VPN-транзита: прежняя версия ставит свою (ipset и iptables) с нуля при
    # первой же сверке, а таблицу core не знает — оставшись, та метила бы трафик устройств,
    # у которых транзит с тех пор выключили. Наученные адреса с ней теряются: прежняя версия
    # учит свои наборы заново по мере запросов (первое время часть сайтов идёт мимо шлюза).
    if command -v nft >/dev/null 2>&1 && nft list table $CORE_ROUTE_TABLE >/dev/null 2>&1; then
        nft delete table $CORE_ROUTE_TABLE 2>/dev/null || true
        log "таблица VPN-транзита снята — прежняя версия поставит свою маркировку при сверке"
    fi
    # Перехват DNS пользователей: прежние правила iptables сняты, когда встала таблица, а
    # прежняя версия таблицу не знает — не поправит её при смене адреса резолвера и не снимет
    # при откате обвязки (запросы уходили бы на адрес, где никто не слушает). Поэтому перехват
    # возвращается правилами в том же виде, что ставила прежняя версия, — по тому, что стоит
    # в таблице, — и только потом таблица снимается.
    if command -v nft >/dev/null 2>&1 && nft list table $CORE_DNS_TABLE >/dev/null 2>&1; then
        local dns_text net adm to p
        dns_text="$(nft list table $CORE_DNS_TABLE 2>/dev/null || true)"
        net="$(sed -nE 's/^[[:space:]]*ip saddr ([0-9./]+) .* dnat ip to ([0-9.]+):53.*$/\1/p' <<<"$dns_text")"; net="${net%%$'\n'*}"
        to="$(sed -nE 's/^[[:space:]]*ip saddr ([0-9./]+) .* dnat ip to ([0-9.]+):53.*$/\2/p' <<<"$dns_text")"; to="${to%%$'\n'*}"
        adm="$(sed -nE 's/^[[:space:]]*ip saddr [0-9./]+ ip daddr ([0-9.]+) return.*$/\1/p' <<<"$dns_text")"; adm="${adm%%$'\n'*}"
        if [[ "$net" =~ ^[0-9.]+/[0-9]+$ && "$to" =~ ^[0-9.]+$ ]]; then
            for p in udp tcp; do
                iptables -w 5 -t nat -C PREROUTING -s "$net" -p "$p" --dport 53 -j DNAT --to-destination "$to:53" 2>/dev/null \
                    || iptables -w 5 -t nat -I PREROUTING -s "$net" -p "$p" --dport 53 -j DNAT --to-destination "$to:53" 2>/dev/null \
                    || warn "перехват DNS ($p) не вернулся правилом iptables — проверьте после отката"
            done
            if [[ "$adm" =~ ^[0-9.]+$ ]]; then          # исключение резолвера админа — выше перехвата: вставляется позже
                for p in udp tcp; do
                    iptables -w 5 -t nat -C PREROUTING -s "$net" -d "$adm" -p "$p" --dport 53 -j RETURN 2>/dev/null \
                        || iptables -w 5 -t nat -I PREROUTING -s "$net" -d "$adm" -p "$p" --dport 53 -j RETURN 2>/dev/null || true
                done
            fi
            iptables -w 5 -C FORWARD -s "$net" -p tcp --dport 853 -j REJECT --reject-with tcp-reset 2>/dev/null \
                || iptables -w 5 -I FORWARD 1 -s "$net" -p tcp --dport 853 -j REJECT --reject-with tcp-reset 2>/dev/null || true
            log "перехват DNS пользователей возвращён правилами iptables"
        else
            warn "таблица перехвата DNS не разобрана — снимаю её; перехват вернёт обвязка при загрузке"
        fi
        nft delete table $CORE_DNS_TABLE 2>/dev/null || true
    fi
    # Каталог состояния — целиком, как при uninstall: прежняя версия его не знает, а к
    # следующему обновлению всё в нём (принятое состояние, наученные адреса, задания) устареет
    rm -rf "$CORE_STATE_DIR"
    # Шлюз: журнал транзакции аплинка — в вид прежней версии; временные копии конфигов
    # обвязки (в них ключи) убирала служба хоста при старте — больше некому
    uplink_txn_to_legacy
    rm -f "$GW_ETC_DIR"/.conf-in.* 2>/dev/null || true
}

uplink_txn_to_legacy() {  # журнал транзакции аплинка шлюза — в вид версии без службы хоста; не разобран — прочь
    # Новая версия пишет в поле unit журнала прежние значения двух строк юнита
    # обвязки (словарь; строки не было — null), прежняя ждёт там текст юнита и
    # возвращает его целиком: на словаре она падала бы каждый такт. Поэтому в
    # журнал кладётся текст юнита, каким он был бы до транзакции: нынешний текст
    # с прежними значениями этих строк (строки не было — её нет). Прежняя версия
    # на старте сама доведёт откат транзакции. Сломанный журнал хуже
    # отсутствующего: не разобран — убирается.
    local txn="$GW_ETC_DIR/uplink.txn" name unit py rc=0
    [[ -f "$txn" ]] || return 0
    name="$(yaml_get_in "$CONF_DIR/app.yaml" gateway unit)"
    [[ "$name" =~ ^[A-Za-z0-9@_.-]+\.service$ ]] || name="awg-link-gw.service"
    unit="$(dirname "$UNIT_PATH")/$name"
    # только стандартная библиотека: годится Python любого окружения установки
    py="$(command -v python3 2>/dev/null || true)"
    if [[ -x "$INSTALL_DIR/venv/bin/python" ]]; then py="$INSTALL_DIR/venv/bin/python"; fi
    if [[ -z "$py" ]]; then
        rc=1
    else
        "$py" -I - "$txn" "$unit" <<'UPLINK_TXN_PY' || rc=$?
import json, os, re, sys

txn, unit = sys.argv[1], sys.argv[2]
try:
    with open(txn, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError("journal")
    before = data.get("unit")
    if isinstance(before, str):
        sys.exit(3)                                   # уже вид прежней версии
    if not isinstance(before, dict):
        raise ValueError("unit")
    with open(unit, encoding="utf-8") as f:
        text = f.read()
    for key in ("GATEWAY_PUBKEY", "GATEWAY_PREV_PUBKEY"):
        if key not in before:
            continue
        val = before[key]
        line_re = re.compile(r'^Environment="?%s=[^\n]*(\n|$)' % key, re.M)
        if val is None:
            text = line_re.sub("", text)
            continue
        if not isinstance(val, str) or not re.fullmatch(r"(?:[A-Za-z0-9+/]{43}=)?", val):
            raise ValueError(key)
        line = 'Environment="%s=%s"\n' % (key, val)
        if line_re.search(text):
            text = line_re.sub(lambda m: line, text, count=1)
        else:
            anchor = re.search(r"^(EnvironmentFile=|ExecStart=)", text, re.M)
            if anchor is None:
                raise ValueError("anchor")
            text = text[:anchor.start()] + line + text[anchor.start():]
    out = {"iface": str(data.get("iface") or ""), "unit": text, "at": data.get("at")}
    tmp = txn + ".legacy"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    os.replace(tmp, txn)
except (OSError, ValueError):
    sys.exit(1)
UPLINK_TXN_PY
    fi
    case "$rc" in
        0) log "журнал транзакции аплинка переписан в вид прежней версии — она доведёт откат транзакции на старте" ;;
        3) ;;
        *) rm -f "$txn" "$txn.legacy"
           warn "журнал транзакции аплинка не разобран — убран: проверь после запуска, что аплинк шлюза поднят" ;;
    esac
    return 0
}

restore_prev_code() {  # restore_prev_code DIR [nounits] — прежний код из DIR на место нового (окружение не трогает); 1 — неполон
    # Единая точка всех откатов кода (ловушка второй половины, сторож, откат
    # набора, несостоявшийся переход на выпуск копии). Юниты приложения,
    # сохранённые рядом с прежним кодом (prev_units_save), возвращаются вместе с
    # ним — последним шагом, когда прежний код и обвязка уже на месте: юнит бота
    # прежней версии после daemon-reload может запуститься сразу; nounits — их
    # вернёт снимок данных, второй раз не нужно.
    local prev="$1" _rc=0 _kernel=0
    # текущий код удаляется только под полный прежний: иначе хост остался бы без кода
    if [[ ! -f "$prev/awg-bot.sh" || ! -f "$prev/awgbot/__main__.py" ]]; then
        warn "прежний код в $prev неполон — текущий оставлен на месте"
        return 1
    fi
    # Ядро AmneziaWG и утилиты awg собраны по поставке новой версии до подмены
    # кода, и откат их не трогает — об этом строкой, а не молча
    if [[ -f "$prev/install/awg.lock" && -f "$INSTALL_DIR/install/awg.lock" ]] \
       && ! cmp -s "$prev/install/awg.lock" "$INSTALL_DIR/install/awg.lock"; then
        _kernel=1
    fi
    find "$INSTALL_DIR" -mindepth 1 -maxdepth 1 ! -name venv ! -name .venvs ! -name .prev-code ! -name .hold-code \
        ! -name .prev-data ! -name .release \
        -exec rm -rf {} + 2>/dev/null || true
    ( shopt -s dotglob; mv "$prev"/* "$INSTALL_DIR"/ 2>/dev/null ) || true
    rm -rf "$prev"
    # сохранённый архив выпуска — версии, которую только что сняли: набору шлюза он не годится
    local back_ver
    back_ver="$(sed -n 's/^__version__ *= *"\([0-9][0-9.]*\)".*/\1/p' "$INSTALL_DIR/awgbot/__version__.py" 2>/dev/null)" || back_ver=""
    if [[ -f "$INSTALL_DIR/.release/version" \
          && "$(head -n1 "$INSTALL_DIR/.release/version" 2>/dev/null)" != "${back_ver%%$'\n'*}" ]]; then
        rm -rf "$INSTALL_DIR/.release"
    fi
    [[ "$_kernel" -eq 1 ]] && warn "ядро AmneziaWG и утилиты awg не откатываются — остаются версии новой поставки"
    # Вернулась версия без core — то, что core держал в ядре, ей незнакомо
    [[ -f "$INSTALL_DIR/$CORE_MARK" ]] || core_state_to_legacy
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
sbin_copies() {  # имена копий этой роли (роль — из app.yaml), по строке
    if is_gateway_role; then
        printf '%s\n' routing-gw-setup.sh reserve-gw-setup.sh
    else
        printf '%s\n' routing-host-setup.sh routing-link-setup.sh reserve-pair-setup.sh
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

post_update_rescue() {  # ловушка второй половины обновления
    # cmd_update остановил сервис и передал управление сюда через exec. Любой
    # отказ ниже (нет сети для pip, битый конфиг, systemd) оставлял бы НОВЫЙ код
    # на диске и ОСТАНОВЛЕННЫЙ сервис, причём молча: апдейтер запущен из
    # systemd-run с выводом в /dev/null. Поэтому: поднять сервис на том, что
    # есть, и сказать админу в чат.
    local rc=$? back=0 data=0
    [[ "$rc" -eq 0 ]] && return 0
    # Сбой мог случиться и после запуска сервиса (последние шаги второй половины): код под
    # работающими ботом и core не меняют — и состояние core не возвращают в прежний вид, пока
    # он жив (он поставил бы свои таблицы заново поверх откаченного кода)
    systemctl stop "$SERVICE" 2>/dev/null || true
    core_stop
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
            warn "обновление прервалось (код $rc), но $(prev_data_stage_refused) — прежняя версия не возвращена, сервис поднят на новой; вернуть прежнюю, освободив место, — awg-bot rollback"
        fi
    fi
    if [[ "$keep" -eq 0 ]]; then
        venv_rollback
        if [[ -n "${AWG_UPDATE_PREV:-}" && -d "$AWG_UPDATE_PREV" ]]; then
            warn "обновление прервалось (код $rc) — возвращаю прежнюю версию и поднимаю сервис"
            local units=""                 # снимок этого прогона вернёт юниты сам (ниже)
            if [[ "$data_back" -eq 1 ]]; then
                units="nounits"
                prev_zone_drop "$AWG_UPDATE_PREV"   # данные вернутся на момент обновления — без гостя
            fi
            if restore_prev_code "$AWG_UPDATE_PREV" "$units"; then back=1; else prev_data_unstage; fi
        else
            warn "обновление прервалось (код $rc) — поднимаю сервис на прежнем состоянии"
        fi
    fi
    if [[ "$back" -eq 1 && "$data_back" -eq 1 ]]; then
        if prev_data_put; then
            data=1; rm -rf "$PREV_DATA"
        else
            warn "данные из снимка легли не полностью — снимок оставлен в $PREV_DATA: проверь $ETC_DIR и $DATA_DIR"
        fi
    fi
    update_guard_disarm                    # сторож этого прогона, если успел встать: откат уже здесь
    rm -f "$DATA_DIR/update-running" "$UPDATE_POST"
    update_sig_drop                        # подпись рядом с архивом — прочь; архив остаётся, как прежде
    systemctl start "$SERVICE" 2>/dev/null || true
    local what='Код уже подменён, но довести установку не удалось. Сервис поднят на том, что есть.'
    [[ "$back" -eq 1 ]] && what='Довести установку не удалось — вернул прежнюю версию: и код, и окружение. Сервис поднят.'
    [[ "$data" -eq 1 ]] && what='Довести установку не удалось — вернул прежнюю версию: код, окружение, юниты и данные на момент обновления. Сервис поднят.'
    ( cd "$INSTALL_DIR" 2>/dev/null \
        && export AWG_BOT_ENV="$ENV_FILE" AWG_BOT_CONF_DIR="$CONF_DIR" AWG_BOT_DATA_DIR="$DATA_DIR" AWG_WHAT="$what" \
        && ./venv/bin/python -c "
import os
from awgbot.infra import tgsend
tgsend.send('⚠️ <b>Обновление прервалось.</b>\n\n' + os.environ['AWG_WHAT'] + '\n\n'
            'Посмотреть причину: <code>journalctl -u awg-bot -e -o short-iso</code>, '
            'повторить: <code>sudo awg-bot update &lt;архив&gt;</code>.')
" >/dev/null 2>&1 ) || true
}
update_done() {  # обновление доведено: прежние код и окружение больше не нужны
    rm -f "$DATA_DIR/update-running"       # апдейтер отработал — pid в файле больше ничего не значит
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
# (ExecStartPre обоих юнитов: `__update_guard --start`) с отметкой и без сторожа —
# возврат прежней версии тем же путём, что у ловушки: данные снимка этого прогона
# — рядом и первыми, затем окружение и код. Отметка не этой установки (версии не
# сходятся с кодом на диске) — прочь без действий. Уведомления нет: итог называет
# прежний процесс по отметке ожидания итога («не обновился до …») и шаг набора
# («сервер не применил ступень»).
UPDATE_POST="$DATA_DIR/update-post"              # вторая половина идёт: VERSION=, PREV=, AT=

post_get() { local v=""; [[ -f "$UPDATE_POST" ]] && v="$(sed -nE "s/^$1=(.*)$/\1/p" "$UPDATE_POST")" || true; [[ -z "$v" ]] || printf '%s\n' "${v%%$'\n'*}"; }

update_post_mark() {  # первой строкой второй половины: отметка «вторая половина идёт» (переживает перезагрузку)
    [[ -n "${AWG_UPDATE_PREV:-}" && -d "$AWG_UPDATE_PREV" ]] || return 0
    mkdir -p "$DATA_DIR"
    ( umask 077
      printf 'VERSION=%s\nPREV=%s\nAT=%s\n' "$(tree_version "$INSTALL_DIR")" "$(tree_version "$AWG_UPDATE_PREV")" \
          "$(date +%s)" > "$UPDATE_POST.part" && mv -f "$UPDATE_POST.part" "$UPDATE_POST" ) \
        || { rm -f "$UPDATE_POST.part"; warn "отметка второй половины обновления не записана — перезагрузка до старта службы оставит новую версию без сторожа"; }
    return 0
}

update_post_return() {  # старт службы с отметкой второй половины и без сторожа: прежняя версия — на место (из ExecStartPre)
    local ver prev cur was with_data=0 units="" core_was=0
    ver="$(post_get VERSION)"; prev="$(post_get PREV)"; cur="$(tree_version "$INSTALL_DIR")"
    AWG_UPDATE_PREV="$INSTALL_DIR/.prev-code"
    was="$(tree_version "$AWG_UPDATE_PREV")"
    if [[ -z "$ver" || "$ver" != "$cur" || -z "$was" || "$was" != "$prev" ]]; then
        rm -f "$UPDATE_POST"                # установку сменили мимо отметки — возвращать нечего
        return 0
    fi
    warn "вторую половину обновления до v$ver прервала перезагрузка — возвращаю v$prev"
    # снимок без meta — недоснятый: снимком не считается, а секреты в нём лежат
    if [[ -d "$PREV_DATA" && ! -f "$PREV_DATA/meta" ]]; then rm -rf "$PREV_DATA"; fi
    if prev_data_for "$prev" && ! prev_data_sealed; then
        with_data=1; units="nounits"
        if ! prev_data_verify; then
            warn "снимок данных v$prev повреждён (не сошёлся с записанным sha256: $PD_BAD) — откат невозможен, новая версия оставлена"
            rm -f "$UPDATE_POST" "$DATA_DIR/update-running"
            return 0
        fi
        if ! prev_data_stage; then
            warn "$(prev_data_stage_refused) — откат невозможен, новая версия оставлена; вернуть прежнюю, освободив место, — awg-bot rollback"
            rm -f "$UPDATE_POST" "$DATA_DIR/update-running"
            return 0
        fi
    fi
    # из ExecStartPre: юнит, которого у прежней версии не было, — только с автозагрузки (как у сторожа)
    PREV_UNITS_KEEP=1
    if [[ "$with_data" -eq 1 ]]; then prev_zone_drop "$AWG_UPDATE_PREV"; fi
    if systemctl is-active --quiet "$CORE_SERVICE" 2>/dev/null; then core_was=1; core_stop; fi
    routing_start_wait                     # до перевода состояния к прежнему виду (restore_prev_code)
    venv_rollback
    if ! restore_prev_code "$AWG_UPDATE_PREV" "$units"; then
        prev_data_unstage
        rm -f "$UPDATE_POST" "$DATA_DIR/update-running"
        core_back "$core_was"
        return 0
    fi
    if [[ "$with_data" -eq 1 ]]; then
        if prev_data_put; then
            log "данные и юниты v$prev возвращены из снимка"
            rm -rf "$PREV_DATA"
        else
            warn "данные из снимка легли не полностью — снимок оставлен в $PREV_DATA: проверь $ETC_DIR и $DATA_DIR"
        fi
    fi
    rm -f "$UPDATE_POST" "$DATA_DIR/update-running"
    core_back "$core_was"
    return 0
}

# ── отказ первой половины: подпись и отметка для агента ──────────────────────
# Архив в /tmp после отказа установщика остаётся, как всегда; подпись рядом с ним
# (её кладёт служба хоста) — прочь на каждом пути отказа. Отказ первой половины
# до остановки службы службу не перезапускает: агент, записавший отметку
# ожидания итога, сам узнаёт, что ступень не встала (шаг набора, ответ шлюза
# серверу), а сама отметка дожила бы до любого следующего перезапуска и принесла
# запоздалое «не обновился до …». Поэтому такой отказ оставляет агенту отметку
# $UPDATE_EARLY_FAIL: на старте процесс снимает по ней отметку ожидания итога без
# второго итога. Её снимает и каждая новая первая половина, взявшая замок.
UPDATE_EARLY_FAIL="$DATA_DIR/update-first-failed"

update_sig_drop() {  # подпись рядом с архивом из /tmp (самообновление службой хоста) — прочь
    local tgz="${AWG_UPDATE_CLEANUP:-}"
    case "$tgz" in
        /tmp/*) [[ ! -f "$tgz" ]] || rm -f "$tgz.sig" ;;
    esac
    return 0
}

update_first_exit() {  # update_first_exit КОД — выход первой половины до остановки службы
    local rc="${1:-0}"
    if [[ -n "${UPDATE_TMP:-}" ]]; then rm -rf "$UPDATE_TMP"; fi
    # отказ у взявшего замок: этот установщик — последний, отметка ожидания итога — о нём
    if [[ "$rc" -ne 0 && "${UPDATE_LOCK_MINE:-0}" == "1" && -n "${UPDATE_EARLY_FAIL:-}" ]]; then
        ( umask 077; printf '%s\n' "${UPDATE_NEWVER:-}" > "$UPDATE_EARLY_FAIL" ) 2>/dev/null || true
    fi
    update_mark_clear
    update_sig_drop
}

# ── вторая половина прежнего выпуска: снимок и пара — не код ─────────────────
prev_nested_pull() {  # снимок и пара выпуска, унесённые первой половиной в каталог прежнего кода, — на место
    # Первая половина выпуска, не знавшего снимков (4.2.0), отодвигает в
    # .prev-code всё, кроме окружений и кода удержания, — и снимок данных, и
    # пару выпуска. Внутри прежнего кода они уехали бы в следующий снимок (место
    # вдвое, секреты прошлого снимка — в новом) и мешали бы возврату кода.
    local code="${AWG_UPDATE_PREV:-}" n
    [[ -n "$code" && -d "$code" ]] || return 0
    for n in .prev-data .release; do
        [[ -e "$code/$n" ]] || continue
        if [[ -e "$INSTALL_DIR/$n" ]]; then rm -rf "${code:?}/$n"; else mv "$code/$n" "$INSTALL_DIR/$n"; fi
    done
    return 0
}

# ── сторож обновления: прежняя версия живёт, пока новая не вышла на связь ─────
# После старта нового сервиса прежние код (.prev-code), окружение (.venvs/.prev)
# и сборка ядра не снимаются сразу: сторож —
# таймер systemd через окно (UPDATE_GUARD_MIN минут, update_guard_window) — смотрит отметку жизни, которую
# пишет новый процесс бота (основной бот — первый ответ Telegram на getUpdates,
# агент — он же или первое подписанное слово сервера AWG в сессии канала).
# Отметка этой версии — фиксация (update_done, prune ядра); нет — откат в той
# же установке: прежние код и окружение на место, перезапуск, метка отката
# для прежнего процесса. Переход через COMPAT_FLOOR (прежняя версия ниже
# версии совместимости нового кода) и шаг схемы базы (номер схемы нового кода
# больше, чем у базы) сторож прикрывает только со снимком данных прежней версии
# (install/lib/rollback.sh): откат возвращает и данные с юнитами из снимка;
# снимка нет — сторожа нет, прежнее снимается сразу после старта.
# Сервер, занятый резервом, сторож не откатывает: взводится заново, пока резерв
# не освободится (update_guard_held); откат набора в том же случае отказывает.
UPDATE_GUARD="$DATA_DIR/update-guard"            # сторож взведён: VERSION= и PREV= (пишет post_update)
UPDATE_OK="$DATA_DIR/update-ok"                  # отметка жизни «<версия> <время>» (пишет бот)
UPDATE_ROLLED="$DATA_DIR/update-rolled-back"     # метка отката (JSON) — прочтёт прежний процесс
UPDATE_GUARD_UNIT="awg-bot-update-guard"
UPDATE_GUARD_UNIT_AGAIN="awg-bot-update-guard-again"   # второе имя таймера: перевзвод из самого сторожа (update_guard_arm)
UPDATE_GUARD_MIN_DEF=10                         # окно сторожа по умолчанию, минут (guard_minutes)
UPDATE_GUARD_BOOT_MIN_DEF=5                     # после загрузки в окне — не меньше (guard_boot_minutes)
UPDATE_GUARD_MIN=$UPDATE_GUARD_MIN_DEF          # действующие значения — update_guard_window
UPDATE_GUARD_BOOT_MIN=$UPDATE_GUARD_BOOT_MIN_DEF
UPDATE_LOCK="$UPDATE_GUARD.lock"                 # update, сторож, фиксация и откат набора — по одному

update_guard_window() {  # окно сторожа из $CONF_DIR/updates.yaml → UPDATE_GUARD_MIN, UPDATE_GUARD_BOOT_MIN; ключа нет — умолчание молча; негодное значение — умолчание и одна строка предупреждения
    # Единственное место чтения: таймер, остаток после загрузки и все тексты о
    # сроке берут одно и то же. Цифру человека, которую не приняли, он должен
    # увидеть — поэтому умолчание вместо его значения не молчит.
    local f="$CONF_DIR/updates.yaml" v b bad=""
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
    mkdir -p "$DATA_DIR" 2>/dev/null || true
    if command -v flock >/dev/null 2>&1; then
        exec 9>"$UPDATE_LOCK"
        flock "$@" 9 || return 1
    fi
    printf '%s\n' "$$" > "$DATA_DIR/update-running" 2>/dev/null || true
    UPDATE_LOCK_MINE=1
    return 0
}
UPDATE_LOCK_MINE=0                               # замок взят этим процессом: pid в update-running — его
update_mark_clear() {  # отметку работающего установщика снимает только тот, кто её поставил
    # Служебная команда, которая замка не брала (__update_revert --check, сторож
    # без состояния, --start при занятом замке), чужую отметку не трогает: по
    # ней бот видит, что установщик ещё жив.
    if [[ "${UPDATE_LOCK_MINE:-0}" == "1" ]]; then rm -f "$DATA_DIR/update-running"; fi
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
        # прогона): назад — только вместе с данными из снимка
        prev_data_for "$prev" || return 1
    fi
    return 0
}

update_guard_write() {  # update_guard_write — до старта сервиса: что сторожить
    local ver prev
    ver="$(tree_version "$INSTALL_DIR")"; prev="$(tree_version "$AWG_UPDATE_PREV")"
    rm -f "$UPDATE_OK"                     # отметка прошлых запусков не в счёт — только новый процесс
    mkdir -p "$DATA_DIR"
    # AT — секунды эпохи: по ним проверка на старте сервиса считает, истекло ли окно
    # HOLD — id хода или команды набора (0 — не шаг набора)
    ( umask 077; printf 'VERSION=%s\nPREV=%s\nAT=%s\nHOLD=%s\n' "$ver" "$prev" "$(date +%s)" \
        "$(hold_id)" > "$UPDATE_GUARD" )
}

update_guard_arm() {  # update_guard_arm [МИНУТ] — таймер сторожа; отказ systemd-run — 1
    # RemainAfterElapse=no и --collect: отработавший таймер и его служба
    # выгружаются — следующее обновление взводит сторожа под тем же именем.
    # Второе имя — для перевзвода из самого сторожа (сервер занят резервом,
    # update_guard_held): пока его служба исполняется, юнит с её именем занят и
    # systemd-run под ним отказывает; следующий перевзвод вернётся к первому.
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
    rm -f "$UPDATE_GUARD"
}

update_guard_held() {  # update_guard_held VERSION [nostart] — 0: сервер занят резервом, возврат отложен; 1 — свободен, решать как обычно
    # Автоматический возврат занятого резервом сервера никто не решал: со
    # снимком данных он снял бы гостевой экземпляр и зону (пользователи второго
    # сервера остались бы без связи), без снимка — подменил бы код под
    # работающим гостем; при своих пользователях у второго сервера возвращённая
    # база считала бы их здешними. Человеку `awg-bot rollback` в этих случаях
    # отказывает без --force и отдельной фразы — сторож за него не решает, а
    # ждёт: перевзводится на следующее окно, пока резерв не освободится, и тогда
    # решает как обычно (отметка жизни — фиксация, нет — откат). Ожидание правок
    # журнала (wait) возврату не мешает: оно про обновление вперёд.
    # Уведомления нет: доставить его мог бы только бот, который и молчит.
    # Сторож не ответил (нет инструмента, упал) — свободен: версия, на которой
    # не исполняется и он, гостя не обслуживает.
    local ver="$1" how="${2:-}" n hint line
    reserve_busy_guard "откат" ask
    [[ "$RSV_BUSY_KIND" == "away" || "$RSV_BUSY_KIND" == "guest" ]] || return 1
    n="$(guard_get DEFER)"; [[ "$n" =~ ^[0-9]+$ ]] || n=0
    n=$(( n + 1 ))
    # счёт отложенных решений — в состоянии сторожа: переживает перезагрузку
    ( umask 077
      { grep -v '^DEFER=' "$UPDATE_GUARD" || true; printf 'DEFER=%s\n' "$n"; } > "$UPDATE_GUARD.tmp" ) \
        && mv -f "$UPDATE_GUARD.tmp" "$UPDATE_GUARD" || rm -f "$UPDATE_GUARD.tmp"
    if [[ -f "$PREV_DATA/meta" ]]; then
        hint="вернуть прежнюю версию, не дожидаясь, — awg-bot rollback --force (скажет, что при этом сломается)"
    else
        hint="прежняя версия вернётся сама, когда резерв освободится"
    fi
    line="v$ver не вышла на связь за $(minutes_ru "$UPDATE_GUARD_MIN"), но сервер занят резервом: $RSV_BUSY_WHY. Откат отложен (раз подряд: $n)"
    if [[ "$how" == "nostart" ]]; then
        # таймер взвести нечем (поэтому решали на старте): состояние сторожа
        # остаётся — проверит следующий старт службы
        warn "$line — сторож проверит снова при следующем старте службы; $hint"
        return 0
    fi
    if update_guard_arm; then
        line="$line — сторож проверит снова через $(minutes_ru "$UPDATE_GUARD_MIN"); $hint"
    else
        line="$line, а таймер сторожа не взведён заново (systemd-run) — проверит следующий старт службы; $hint"
        n=0                                # без таймера — всегда предупреждением
    fi
    # каждое пятое подряд — предупреждением: сервер давно на версии, которая молчит
    if (( n % 5 == 0 )); then warn "$line"; else log "$line"; fi
    return 0
}

core_back() {  # core_back 0|1 — поднять core, остановленный откатом до старта бота (если он в коде есть); не ждём
    [[ "${1:-0}" == "1" && -f "$INSTALL_DIR/$CORE_MARK" ]] || return 0
    systemctl start --no-block "$CORE_SERVICE" 2>/dev/null || true
}

ROUTING_UNIT="awg-bot-routing.service"          # обвязка маршрутизации сервера (routing-host-setup.sh)
ROUTING_WAIT_S=30                               # откат на старте ждёт конца её запуска не дольше (срок старта юнита — 90 с)
routing_starting() {  # 0 — запуск обвязки маршрутизации ещё идёт: юнит запускается (и перезапускается) или его запуск ждёт в очереди
    local st
    st="$(systemctl show -p ActiveState --value "$ROUTING_UNIT" 2>/dev/null)" || st=""
    [[ "$st" == "activating" ]] && return 0
    systemctl list-jobs --no-legend 2>/dev/null | awk -v u="$ROUTING_UNIT" '$2 == u { f = 1 } END { exit !f }'
}
routing_start_wait() {  # откат из ExecStartPre: дождаться конца запуска обвязки маршрутизации; предел вышел — дальше со строкой предупреждения
    # На загрузке обвязка стартует параллельно с юнитами приложения, и её
    # скрипт новой версии ставит таблицу перехвата DNS (inet awg_bot_dns):
    # перевод к прежнему виду раньше неё таблицы не застал бы, и она осталась
    # бы над версией, которая её не знает. Обвязка службу хоста не зовёт —
    # ожидание взаимной блокировки не даёт. Нет её юнита — ждать нечего.
    [[ -f "$(dirname "$UNIT_PATH")/$ROUTING_UNIT" ]] || return 0
    local n=0
    while routing_starting; do
        if (( n >= ROUTING_WAIT_S )); then
            warn "обвязка маршрутизации ($ROUTING_UNIT) не закончила запуск за $ROUTING_WAIT_S с — возвращаю прежнюю версию, не дождавшись: после запуска проверь nft list table $CORE_DNS_TABLE — у прежней версии этой таблицы быть не должно"
            return 0
        fi
        if (( n == 0 )); then log "жду конца запуска обвязки маршрутизации ($ROUTING_UNIT): её таблицы возврат переводит к прежнему виду"; fi
        sleep 1
        n=$(( n + 1 ))
    done
    return 0
}

update_guard_rollback() {  # update_guard_rollback VERSION PREV [nostart] — новая не вышла на связь: прежняя на место
    # nostart — из ExecStartPre юнита: сервис ещё не запущен, а systemctl для
    # него из его же запуска ждал бы сам себя; запустится он сам, уже прежним кодом.
    # Сторож стоит в ExecStartPre обоих юнитов. Из юнита core — core ещё не
    # работает (он «запускается», а не «активен»). Из юнита бота core может уже
    # работать: тогда код сменится и под ним — его останавливаем (это другой
    # юнит, ждать себя не придётся) и после отката поднимаем заново, если в
    # прежнем коде core есть.
    # Из ExecStartPre юнит, которого у прежней версии не было, только снимается с
    # автозагрузки (PREV_UNITS_KEEP): его файл убирать нельзя, пока сам юнит
    # исполняет ExecStartPre, — systemd оставил бы его в failed («not-found»);
    # запуск без его кода выходит сам (код 78).
    local ver="$1" prev="$2" how="${3:-}" core_was=0 with_data=0 was silent
    silent="v$ver не вышла на связь за $(minutes_ru "$UPDATE_GUARD_MIN")"
    if [[ ! -d "$AWG_UPDATE_PREV" ]]; then
        warn "$silent, но прежнего кода нет — откатывать некуда"
        rm -f "$UPDATE_GUARD"
        return 1
    fi
    # Переход через версию совместимости или шаг схемы базы: прежний код без
    # данных на момент обновления не возвращается — новый уже мог переписать
    # базу и настройки.
    # Снимок проверяется ДО остановки сервиса: не сошёлся — новая версия остаётся.
    was="$(tree_version "$AWG_UPDATE_PREV")"
    if prev_data_for "$was" && ! prev_data_sealed; then
        with_data=1
        if ! prev_data_verify; then
            warn "$silent, но снимок данных v$was повреждён (не сошёлся с записанным sha256: $PD_BAD) — откат невозможен, новая версия оставлена"
            rm -f "$UPDATE_GUARD"
            return 1
        fi
        # данные — рядом с нынешними до остановки и подмены кода: не легли — новая версия остаётся над своей базой
        if ! prev_data_stage; then
            warn "$silent, но $(prev_data_stage_refused) — откат невозможен, новая версия оставлена; вернуть прежнюю, освободив место, — awg-bot rollback"
            rm -f "$UPDATE_GUARD"
            return 1
        fi
    elif version_lt "$was" "$(compat_floor)"; then
        warn "$silent, но снимка данных v$was нет — откат ниже версии совместимости невозможен, новая версия оставлена"
        rm -f "$UPDATE_GUARD"
        return 1
    fi
    warn "$silent — возвращаю v$prev"
    # Со снимком данных база вернётся на момент обновления, гостей в ней нет —
    # гость и зона резерва снимаются до подмены кода, пока служба хоста жива
    if [[ "$how" == "nostart" ]]; then
        PREV_UNITS_KEEP=1
        if [[ "$with_data" -eq 1 ]]; then prev_zone_drop "$AWG_UPDATE_PREV"; fi
        if systemctl is-active --quiet "$CORE_SERVICE" 2>/dev/null; then core_was=1; core_stop; fi
        routing_start_wait                 # до перевода состояния к прежнему виду (restore_prev_code)
    else
        systemctl stop "$SERVICE" 2>/dev/null || true
        if [[ "$with_data" -eq 1 ]]; then prev_zone_drop "$AWG_UPDATE_PREV"; fi
        core_stop
    fi
    local units=""                         # со снимком юниты вернёт он (prev_data_put ниже)
    if [[ "$with_data" -eq 1 ]]; then units="nounits"; fi
    if ! restore_prev_code "$AWG_UPDATE_PREV" "$units"; then
        prev_data_unstage
        rm -f "$UPDATE_GUARD"
        [[ "$how" == "nostart" ]] || systemctl start "$SERVICE" 2>/dev/null || true
        core_back "$core_was"
        return 1
    fi
    venv_rollback
    # Метка отката — сразу за кодом: из ExecStartPre (таймаут 90 с) до
    # удаления окружения дело может не дойти, а прежнему процессу она нужна. Окно, за
    # которое новая версия не вышла на связь, — в метке: уведомление пишет вернувшийся
    # код, и своё умолчание он назвал бы вместо настроенного окна
    ( umask 077; printf '{"version": %s, "prev": %s, "at": %s, "minutes": %d}\n' "$(json_str "$ver")" "$(json_str "$prev")" \
        "$(json_str "$(date -Iseconds)")" "$UPDATE_GUARD_MIN" > "$UPDATE_ROLLED" ) || true
    if [[ "$with_data" -eq 1 ]]; then
        # исход называет метка отката: отметка ожидания итога в возвращённой базе — прочь
        if prev_data_put pending; then
            log "данные и юниты v$was возвращены из снимка"
            rm -rf "$PREV_DATA"
        else
            warn "данные из снимка легли не полностью — снимок оставлен в $PREV_DATA: проверь $ETC_DIR и $DATA_DIR"
        fi
    fi
    rm -f "$UPDATE_GUARD" "$UPDATE_OK"
    # окружение новой версии — прочь; из ExecStartPre — потом (следующая уборка)
    if [[ "$how" == "nostart" ]]; then core_back "$core_was"; return 0; fi
    venv_prune
    systemctl start "$SERVICE" || warn "$SERVICE не запустился — journalctl -u $SERVICE -e -o short-iso"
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
    [[ -f "$UPDATE_GUARD" ]] || return 0
    rm -f "$UPDATE_POST"                   # вторая половина дошла до сторожа: решает он
    local ver prev at cur mark left
    ver="$(guard_get VERSION)"; prev="$(guard_get PREV)"; at="$(guard_get AT)"; cur="$(tree_version "$INSTALL_DIR")"
    if [[ -z "$ver" || "$ver" != "$cur" ]]; then
        # установку сменили мимо сторожа (новое обновление, чистая установка) — сторожить нечего
        rm -f "$UPDATE_GUARD"
        return 0
    fi
    AWG_UPDATE_PREV="$INSTALL_DIR/.prev-code"
    mark="$(awk 'NR == 1 { print $1 }' "$UPDATE_OK" 2>/dev/null || true)"
    if [[ "$mark" == "$ver" ]]; then
        update_guard_timer_stop
        local hold; hold="$(guard_get HOLD)"
        if [[ -n "$hold" && "$hold" != "0" ]]; then
            # шаг набора: прежнее ждёт фиксации или отката всего набора
            log "v$ver вышла на связь — прежняя версия держится до фиксации набора"
            update_hold_take "$hold"
            rm -f "$UPDATE_GUARD" "$UPDATE_OK"
            return 0
        fi
        log "v$ver вышла на связь — прежняя версия v$prev больше не нужна"
        rm -f "$UPDATE_GUARD" "$UPDATE_OK"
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
            update_guard_held "$ver" nostart && return 0
            update_guard_rollback "$ver" "$prev" nostart || true
            return 0 ;;
    esac
    update_guard_held "$ver" && return 0
    update_guard_rollback "$ver" "$prev"
}

# ── шаг набора: прежнее держится до фиксации или отката всего набора ──────────
# Шаг (сервер или шлюз под командой набора) вышел на связь — прежние код
# (.hold-code) и окружение (ENV в update-hold) не снимаются: откат набора
# (__update_revert) — переименованием на месте, без
# сети. Цепочка ступеней под той же командой держит самое первое прежнее:
# промежуточные ступени снимаются, когда следующая вышла на связь. Фиксация
# набора (__update_commit) — прежнее и сборки ядра прочь.
UPDATE_HOLD_FILE="$DATA_DIR/update-hold"         # PREV= (версия), ENV= (окружение), AT=, RUN= (id хода/команды)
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
revert_source() {  # источник отката набора → REV_*; нет (или он ниже версии совместимости без снимка данных) — 1
    # Удержанное шагом набора (.hold-code) или прежнее ещё не подтверждённого
    # шага (.prev-code под сторожем). Ниже COMPAT_FLOOR назад — только со
    # снимком данных этой версии (REV_DATA=1: откат вернёт и данные с юнитами).
    REV_SRC=""; REV_ENV=""; REV_PREV=""; REV_DATA=0
    if [[ -f "$UPDATE_HOLD_FILE" && -d "$UPDATE_HOLD_CODE" ]]; then
        REV_SRC="$UPDATE_HOLD_CODE"; REV_ENV="$(hold_get ENV)"; REV_PREV="$(hold_get PREV)"
    elif [[ -f "$UPDATE_GUARD" && -d "$INSTALL_DIR/.prev-code" ]]; then
        REV_SRC="$INSTALL_DIR/.prev-code"; REV_ENV="$(cat "$INSTALL_DIR/.venvs/.prev" 2>/dev/null || true)"
        REV_PREV="$(guard_get PREV)"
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

cmd_update_revert() {  # __update_revert [--check] — откат набора: прежние код и окружение на место
    # Источника нет — код 2: откатываться не на что, понижение — с GitHub.
    # --check — только ответ. Сам откат — под замком установки, источник
    # выбирается заново после остановки сервиса (сторож или --alive могли
    # решить, пока ждали замок).
    require_root
    if ! revert_source; then
        [[ "${1:-}" == "--check" ]] || warn "прежней версии нет — откатывать некуда"
        return 2
    fi
    [[ "${1:-}" == "--check" ]] && return 0
    update_lock -w 120 || { warn "замок установки занят — откат набора не выполнен"; return 1; }
    # Сервер занят резервом — отказ до остановки сервиса, по той же причине, что
    # у сторожа (update_guard_held): откат набора никто из людей на этом сервере
    # не подтверждал фразой. Бот отказывает раньше и называет причину в итоге
    # набора (fleet_server_act) — здесь второй рубеж на случай, если состояние
    # пары сменилось, пока команда шла.
    reserve_busy_guard "откат" ask
    if [[ "$RSV_BUSY_KIND" == "away" || "$RSV_BUSY_KIND" == "guest" ]]; then
        warn "откат набора не выполнен — сервер занят резервом: $RSV_BUSY_WHY. Ничего не менялось"
        return 3
    fi
    update_guard_timer_stop
    systemctl stop "$SERVICE" 2>/dev/null || true
    core_stop
    if ! revert_source; then
        warn "прежней версии нет — откатывать некуда"
        systemctl start "$SERVICE" 2>/dev/null || true
        return 2
    fi
    local src="$REV_SRC" env="$REV_ENV" prev="$REV_PREV" data="$REV_DATA"
    # путь окружения — из файла каталога данных: только каталог окружений самой установки
    if [[ -n "$env" ]] && ! venv_path_ok "$env"; then
        warn "окружение прежней версии ($env) — не из каталога окружений установки ($INSTALL_DIR/.venvs) — откат набора не выполнен"
        systemctl start "$SERVICE" 2>/dev/null || true
        return 1
    fi
    # снимок данных проверяется до подмены кода: прежний код без своих данных не возвращается
    if [[ "$data" -eq 1 ]] && ! prev_data_verify; then
        warn "снимок данных v${prev:-?} повреждён (не сошёлся с записанным sha256: $PD_BAD) — откат набора не выполнен"
        systemctl start "$SERVICE" 2>/dev/null || true
        return 1
    fi
    # данные — рядом с нынешними до подмены кода: не легли — новая версия поднимается над своей базой
    if [[ "$data" -eq 1 ]] && ! prev_data_stage; then
        warn "$(prev_data_stage_refused) — откат набора не выполнен"
        systemctl start "$SERVICE" 2>/dev/null || true
        return 1
    fi
    # ход набора нынешней базы — нынешним кодом, пока он на месте: возвращённая база доведёт его до итога
    if [[ "$data" -eq 1 ]]; then prev_data_carry_take; fi
    warn "откат набора — возвращаю v${prev:-?}"
    local units=""                         # со снимком юниты вернёт он (prev_data_put ниже)
    if [[ "$data" -eq 1 ]]; then
        units="nounits"
        prev_zone_drop "$src"              # служба хоста уже стоит — скриптом зоны
    fi
    if ! restore_prev_code "$src" "$units"; then
        prev_data_unstage
        systemctl start "$SERVICE" 2>/dev/null || true
        return 1
    fi
    rm -rf "$INSTALL_DIR/.prev-code" "$UPDATE_HOLD_CODE"     # источник перенесён — второй (если был) прочь
    [[ -n "$env" ]] && printf '%s\n' "$env" > "$INSTALL_DIR/.venvs/.prev"
    venv_rollback
    if [[ "$data" -eq 1 ]]; then
        if prev_data_put carry; then
            log "данные и юниты v${prev:-?} возвращены из снимка"
            rm -rf "$PREV_DATA"
        else
            warn "данные из снимка легли не полностью — снимок оставлен в $PREV_DATA: проверь $ETC_DIR и $DATA_DIR"
        fi
    fi
    rm -f "$UPDATE_HOLD_FILE"
    venv_prune
    rm -f "$UPDATE_GUARD" "$UPDATE_OK"
    systemctl start "$SERVICE" || warn "$SERVICE не запустился — journalctl -u $SERVICE -e -o short-iso"
    return 0
}

update_env_steps() {  # окружение новой версии: вторая половина update и восстановления (без режимов)
    # Одна функция на оба пути: восстановление с переходом на выпуск бэкапа
    # раньше копировало шаги руками и теряло их (ping, резолвер, проверка conf)
    ensure_python
    ensure_ping
    build_venv
    install_unit
    ensure_awg_module_loaded
    ensure_awg_generation
    adopt_resolver                         # dns1 уже приватный — резолвер под опеку бота
    seed_conf                              # досеять НОВЫЕ conf-файлы этой версии
                                           # (существующие не трогаем — idempotent)
    validate_config
    # Автозагрузка и копии скриптов в /usr/local/sbin — после проверки
    # конфигурации: её отказ откатывает код, и копии новой версии раньше
    # отказа были бы лишней работой отката
    ensure_host_autostart
}

# Копия раздела reserve в app.yaml — след выпуска 4.2.0: он перенёс раздел в
# reserve.yaml, а в app.yaml оставил копию для отката на выпуск ниже (тот читал
# только app.yaml). Код её больше не читает, а откат ниже версии совместимости
# идёт только со снимком данных, снятым до этого шага, — снимок вернёт app.yaml
# целиком. Сама копия с хостов не уйдёт: её снимает этот шаг — модулем настроек
# нового кода (файл остаётся таким, каким его пишет он сам) вместе с
# комментарием, который 4.2.0 поставил над разделом.
conf_drop_moved_copy() {  # копия раздела reserve — прочь из живого app.yaml; отказ — предупреждение, обновление идёт дальше
    # правило — общее с восстановлением копии 4.x (awgbot/common/movedconf.py): раздел и комментарий 4.2.0 над ним
    local app="$CONF_DIR/app.yaml" out="" rc=0
    { [[ -f "$app" ]] && grep -q '^reserve:' "$app" 2>/dev/null; } || return 0
    out="$(prev_code_py -c 'import sys
from pathlib import Path
from awgbot.common import movedconf
if movedconf.drop_reserve_copy(Path(sys.argv[1]) / "app.yaml"):
    print("dropped")' "$CONF_DIR" 2>/dev/null)" || rc=$?
    if [[ "$rc" -ne 0 ]]; then
        warn "копия раздела reserve в $app не убрана — она ни на что не влияет (настройки резерва читаются из reserve.yaml), убрать её можно руками"
    elif [[ "$out" == "dropped" ]]; then
        log "копия раздела reserve убрана из $app — настройки резерва читаются из reserve.yaml"
    fi
    return 0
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
    prev_nested_pull                       # снимок и пара, унесённые первой половиной 4.2.0, — на место
    # Снимок данных — первым делом: до него на хосте менялись только код и
    # (позже) ссылка venv, и ловушка возвращает их без потерь. Всё ниже
    # (юниты, досев настроек, запуск с переписью базы) прежняя версия сама
    # назад не прочтёт — поэтому отказ снимка (нет места, копирование) отменяет
    # обновление здесь. Прежний снимок следующее обновление снимает.
    # Юниты прежней версии — рядом с её кодом при любом обновлении, до
    # install_unit: откат кода без снимка данных (сторож, откат набора, эта
    # ловушка) иначе оставил бы юниты новой версии над прежним кодом.
    prev_units_save "${AWG_UPDATE_PREV:-}"
    prev_data_begin "$wipe"
    update_env_steps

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
        rm -f "$ENV_FILE" 2>/dev/null || true
        rm -rf "$CONF_DIR" 2>/dev/null || true
        warn "данные удалены — потребуется reconfigure перед стартом."
        update_done
        rm -f "$UPDATE_POST"
        trap - EXIT                            # это итог по запросу, не отказ: ловушке нечего спасать
        die "запусти: sudo awg-bot reconfigure"
    fi
    conf_drop_moved_copy                   # после снимка: откат через него вернёт и копию
    # окружение уже новое, служба ещё не стартовала: база — прежней схемы, инструмент читает её
    if declare -F reserve_after_late >/dev/null 2>&1; then reserve_after_late; fi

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
            rm -f "$UPDATE_GUARD"
        fi
    fi

    # за возврат отвечает сторож (он уже записан) — или его нет: отметка второй половины прочь
    rm -f "$UPDATE_POST"
    systemctl start "$SERVICE"; sleep 1
    if systemctl is-active --quiet "$SERVICE"; then
        ok "$SERVICE перезапущен."
        [[ "$guarded" -eq 1 ]] || prune_old_kernel_builds
    else
        warn "$SERVICE не активен — journalctl -u $SERVICE -e -o short-iso"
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
    # итог, который человек видит последним: предупреждение второй половины — ещё раз
    if [[ -n "${RSV_AFTER_LATE:-}" ]]; then warn "$RSV_AFTER_LATE"; fi
    # временный каталог с архивом от установщика — только из /tmp, чужое не трогаем;
    # архив файлом (самообновление из чата) — вместе с принятой подписью рядом
    case "${AWG_UPDATE_CLEANUP:-}" in
        /tmp/*) if [[ -f "$AWG_UPDATE_CLEANUP" ]]; then rm -f "$AWG_UPDATE_CLEANUP.sig"; fi
                rm -rf "$AWG_UPDATE_CLEANUP" ;;
    esac
    # Отметку работающего установщика ставил этот процесс (замок взят первой
    # половиной, exec сохранил pid): без сторожа её уже сняло update_done, под
    # сторожем — снять здесь, установщик кончил работу. Повторно выданный pid
    # иначе выглядел бы для бота идущей установкой до фиксации.
    if [[ "$(head -n1 "$DATA_DIR/update-running" 2>/dev/null || true)" == "$$" ]]; then
        rm -f "$DATA_DIR/update-running"
    fi
    # Шлюз, подключаемый командой поверх стоящего агента другой версии
    # (установщик --join): подключение — теперь, новым кодом
    if [[ -n "${AWG_UPDATE_THEN_JOIN:-}" ]]; then
        AWG_JOIN_TOKEN="$AWG_UPDATE_THEN_JOIN" exec "$SELF_PATH" join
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
    AWG_LOCK="$AWG_LOCK_FILE" bash "$INSTALL_DIR/install/awg-kernel-install.sh" prune \
        || log "прежние сборки ядра не убраны — позже: awg-bot awg prune"
}

