# install/lib/updpost.sh — часть awg-bot.sh: вторая половина обновления
# (`__post_update`: окружение новой версии, юниты, снимок, сторож, старт, ловушка),
# вторая половина, прерванная перезагрузкой (отметка update-post), итог
# обновления (update_done) и возврат прежнего кода на место (restore_prev_code —
# единая точка всех откатов кода). Не запускается сам: awg-bot.sh читает его при
# разборе вслед за updver.sh; общее устройство обновления — шапка update.sh.

restore_prev_code() {  # restore_prev_code DIR [nounits] — прежний код из DIR на место нового (окружение не трогает); 1 — неполон
    # Единая точка всех откатов кода (ловушка второй половины, сторож, откат
    # набора, несостоявшийся переход на выпуск копии). Юниты приложения,
    # сохранённые рядом с прежним кодом (prev_units_save), возвращаются вместе с
    # ним — последним шагом, когда прежний код и обвязка уже на месте: юнит бота
    # прежней версии после daemon-reload может запуститься сразу; nounits — их
    # вернёт снимок данных, второй раз не нужно.
    # Подмена — переименованиями, двумя шагами журнала возврата (prevreturn.sh): нынешнее —
    # в .drop-code (шаг out), прежнее — на место (шаг code); шаг, уже записанный в журнал,
    # доводка не повторяет. install уходит последним и приходит первым; awg-bot.sh не уходит
    # вовсе — в .drop-code идёт его копия, прежний ложится поверх одним переименованием: по
    # пути юнита в любой момент лежит целый скрипт одной из двух версий, а его частей в
    # install/lib — не всегда. Поэтому скрипт отдаёт исполнение копии рядом с журналом до
    # чтения частей (блок передачи в awg-bot.sh).
    # Шаги повторяемы: строка шага — только после шага целиком. Нынешнее ушло не всё — ушедшее обратно,
    # код 1 без строки out; прежнее встало не всё — код 1 без строки code, следующий проход доносит остаток.
    # Без журнала (ловушка первой половины, восстановление) .drop-code уходит здесь же.
    local prev="$1" _rc=0 _kernel=0 drop="$INSTALL_DIR/.drop-code" f n bad=""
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
            rm -rf "${drop:?}/$n"; mv -f "$f" "$drop/" 2>/dev/null || bad="${bad:-$f}"
        done < <(find "$INSTALL_DIR" -mindepth 1 -maxdepth 1 -print0 2>/dev/null)
        if [[ -z "$bad" ]] && [[ -e "$INSTALL_DIR/install" || -L "$INSTALL_DIR/install" ]]; then
            rm -rf "${drop:?}/install"; mv -f "$INSTALL_DIR/install" "$drop/" 2>/dev/null || bad="$INSTALL_DIR/install"
        fi
        if [[ -z "$bad" && -e "$INSTALL_DIR/awg-bot.sh" ]]; then
            rm -rf "${drop:?}/awg-bot.sh"; cp -p "$INSTALL_DIR/awg-bot.sh" "$drop/" 2>/dev/null || bad="$INSTALL_DIR/awg-bot.sh"
        fi
        if [[ -n "$bad" ]] || ! prev_return_step step out; then
            # без строки out доводка не узнала бы, что источник уже можно брать по частям: подмена не идёт;
            # скрипт не уходил — его копия прочь
            rm -f "$drop/awg-bot.sh"
            if [[ -e "$drop/install" || -L "$drop/install" ]]; then mv -f "$drop/install" "$INSTALL_DIR/" 2>/dev/null || true; fi
            while IFS= read -r -d '' f; do mv -f "$f" "$INSTALL_DIR/" 2>/dev/null || true
            done < <(find "$drop" -mindepth 1 -maxdepth 1 -print0 2>/dev/null)
            rmdir "$drop" 2>/dev/null || true
            if [[ -n "$bad" ]]; then
                warn "нынешний код не уходит с места ($bad не переносится в $drop) — подмена кода остановлена, нынешний код на месте"
            else
                warn "журнал возврата не пишется ($PREV_RETURN) — подмена кода остановлена, нынешний код на месте: освободи место и повтори"
            fi
            return 1
        fi
    fi
    if ! prev_return_has step code; then
        for n in awg-bot.sh install; do
            if [[ -e "$prev/$n" || -L "$prev/$n" ]]; then mv -f "$prev/$n" "$INSTALL_DIR/" 2>/dev/null || bad="${bad:-$prev/$n}"; fi
        done
        while IFS= read -r -d '' f; do
            n="${f##*/}"
            case "$n" in venv|.venvs|.prev-code|.hold-code|.prev-data|.release|.drop-code) continue ;; esac
            mv -f "$f" "$INSTALL_DIR/" 2>/dev/null || bad="${bad:-$f}"
        done < <(find "$prev" -mindepth 1 -maxdepth 1 -print0 2>/dev/null)
        if [[ -n "$bad" ]]; then
            # строки code нет: следующий проход донесёт остаток (встало — из $prev уже ушло)
            warn "прежний код встаёт не целиком ($bad не переносится в $INSTALL_DIR) — остаток прежнего — в $prev"
            return 1
        fi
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
    # Взведённая ловушка — всегда обрыв: успешный путь снимает её сам, `$?` — только словам. Сигналы — мимо
    # первой строкой: второй Ctrl-C оборвал бы возврат посреди. Закрытый терминал (обрыв сеанса) отказывает
    # записи — до ловушки или посреди неё: строки (log, ok, warn) уводят вывод в /dev/null (OUT_SOFT), ловушка
    # идёт дальше
    local rc=$? back=0 data=0
    trap '' INT TERM HUP PIPE
    OUT_SOFT=1
    warn "обновление прервалось (код $rc)"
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
            warn "$(prev_data_stage_refused) — прежняя версия не возвращена, сервис поднят на новой; $(prev_back_words "вернуть прежнюю, освободив место, — awg-bot rollback")"
        fi
    fi
    if [[ "$keep" -eq 0 ]]; then
        if [[ -n "${AWG_UPDATE_PREV:-}" && -d "$AWG_UPDATE_PREV" ]]; then
            warn "возвращаю прежнюю версию и поднимаю сервис"
            if prev_code_whole "$AWG_UPDATE_PREV"; then
                # снимок этого прогона вернёт юниты сам; итог, отметки и метку для агента — исполнитель.
                # Сигналы мимо и после снятия журнала — до запуска частей: иначе прерванный здесь
                # отказ оставил бы службы стоять
                PR_KEEP_SIGNALS=1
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
            warn "поднимаю сервис на прежнем состоянии"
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
# отметку $UPDATE_POST (версии и время) кладёт ещё первая половина, пока лежит её
# план возврата (снимает его, когда отметка на диске), вторая первой строкой
# переписывает её тем же содержимым, а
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
UPDATE_POST="$UPDATE_ROOT_DIR/update-post"       # вторая половина идёт: VERSION=, PREV=, AT=, SNAP= (AT снимка, лежавшего до прогона)

post_get() { local v=""; [[ -f "$UPDATE_POST" ]] && v="$(sed -nE "s/^$1=(.*)$/\1/p" "$UPDATE_POST")" || true; [[ -z "$v" ]] || printf '%s\n' "${v%%$'\n'*}"; }

update_post_mark() {  # отметка «вторая половина идёт» (переживает перезагрузку); 1 — не легла
    # Пишет её первая половина, пока лежит её план возврата (план снимается, только когда отметка на
    # диске), и вторая — первой строкой, тем же содержимым. Сброс на диск — до переименования: после
    # обрыва питания под этим именем не бывает пустого или обрезанного файла
    [[ -n "${AWG_UPDATE_PREV:-}" && -d "$AWG_UPDATE_PREV" ]] || return 0
    ( umask 077; mkdir -p "$UPDATE_ROOT_DIR" ) 2>/dev/null || true
    if ( umask 077
         printf 'VERSION=%s\nPREV=%s\nAT=%s\nSNAP=%s\n' "$(tree_version "$INSTALL_DIR")" "$(tree_version "$AWG_UPDATE_PREV")" \
             "$(date +%s)" "$(prev_data_get AT)" > "$UPDATE_POST.part" ) 2>/dev/null \
       && restore_sync -- "$UPDATE_POST.part" && mv -f "$UPDATE_POST.part" "$UPDATE_POST" 2>/dev/null; then
        return 0
    fi
    rm -f "$UPDATE_POST.part"
    return 1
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
    warn "вторая половина обновления до v$ver прервана — возвращаю v$prev"
    # из ExecStartPre: работающие агент и бот — стоп до подмены кода; юнит, которого у прежней версии не
    # было, — только с автозагрузки (как у сторожа). Затем признак частей при любом исходе ниже: вторую
    # половину мог оборвать и убитый установщик без перезагрузки — тогда агент и бот стоят, а их запуска
    # никто не ждёт; конец запуска службы хоста поднимет их (parts_resume, parts_paused_left). После
    # загрузки они не работают и не останавливаются — их запуск и так ждёт службу хоста
    IN_CORE_START=1
    parts_pause
    ( umask 077; : > "$PARTS_PAUSE_FILE" ) 2>/dev/null || true
    # снимок без meta — недоснятый: снимком не считается, а секреты в нём лежат
    if [[ -d "$PREV_DATA" && ! -f "$PREV_DATA/meta" ]]; then prev_data_gone; fi
    # снимок, лежавший до этого прогона (SNAP= отметки), — чужой: его данные старше нынешних
    if prev_data_for "$prev" && ! prev_data_sealed && [[ "$(prev_data_get AT)" != "$(post_get SNAP)" ]]; then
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

update_env_steps() {  # окружение новой версии: вторая половина update и восстановления (без режимов)
    # Одна функция на оба пути: восстановление с переходом на выпуск бэкапа
    # раньше копировало шаги руками и теряло их (ping, резолвер, проверка conf).
    # Окружение Python — раньше, до снимка данных (cmd_post_update)
    ensure_ping
    ensure_time_sync                       # до сторожа: он помнит время, а включённая служба может его перевести
    # пользователи и каталоги частей — до юнитов (юниты их называют) и до досева (его копирует
    # пользователь части): хост, где частей ещё не заводили, получает их здесь, а не отказ запуска
    local role
    role="$(install_role 2>/dev/null)" \
        || die "роль установки не прочитана: AWG_CORE_ROLE в $CORE_ENV нет или не по форме (server или gateway) — части не приведены"
    parts_users "$role"
    parts_dirs "$role"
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
    # обработчики сигналов первой половины exec сбросил — заново, вместе с ловушкой
    rescue_arm post_update_rescue
    local wipe="${1:-0}"
    export AWG_IN_UPDATE=1                 # build_venv держит прежнее окружение до конца
    # Отметка «вторая половина идёт» — раньше первого необратимого шага: перезагрузка
    # до сторожа возвращает прежнюю версию на старте службы (update_post_return)
    update_post_mark || warn "отметка второй половины обновления не записана — перезагрузка до старта службы оставит новую версию без сторожа"
    # Снимок данных — первым после окружения: до него на хосте менялись только код и
    # ссылка venv, и ловушка возвращает их без потерь. Всё ниже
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
    # Окружение — раньше, чем уходит снимок прошлого обновления (prev_data_begin): его готовит первая
    # половина до останова частей, и здесь оно только встаёт ссылкой; не готово — собирается тут, и отказ
    # сборки (PyPI) возвращает прежнюю версию при целом прежнем снимке
    ensure_python
    build_venv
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
