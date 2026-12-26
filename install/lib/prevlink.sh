# install/lib/prevlink.sh — часть awg-bot.sh: связь сервера со шлюзами, которую
# возврат на прежнюю версию не трогает.
#
# Не запускается сам: awg-bot.sh читает его при разборе вслед за prevupd.sh; зовут
# его журнал возврата (prev_return_begin в prevreturn.sh), возврат данных
# (prev_data_put в rollback.sh), снимок (prev_data_copy) и `awg-bot rollback`.
#
# Возврат со снимком данных кладёт базу, настройки и конфиги AWG на момент
# обновления. Связь со шлюзами при этом остаётся нынешней — и на сервере, и на
# шлюзе: ключи, PSK, Endpoint, обфускация линков, порт канала и адрес сервера.
# Иначе после смены ключей линка, порта канала или адреса сервера откат отрезал бы
# шлюзы от управления (их конфиги — нынешние, а сервер вернулся бы к прежним).
#
#   файлы    конфиг линка (awglink*.conf с хвостами .next/.prev/.join-prev; на шлюзе —
#            и линк по строке LINK_IF юнита обвязки) и выданная сторона шлюза
#            ($GW_SIDES_DIR/gw-<линк>.conf*), у которых есть и нынешний конфиг, и его
#            двойник в снимке, не кладутся и не числятся «вернувшимися другими»: юнит
#            линка не перезапускается, обвязка шлюза не останавливается, хвосты —
#            нынешние. Нынешнего нет (слот сняли после снимка) — кладётся снимковый;
#            снимкового нет (шлюз подключили после снимка) — убирается, как прочие
#            конфиги: возвращённая база слот не знает (перед словом `rollback` такие
#            шлюзы названы — prev_link_after_words);
#   запись   нынешний код до подмены кода читает запись связи (сервер — вход
#            awgbot.agent.slots.store.linkkeep: строки линков слотов, ключи состояния
#            `rollback = "current"` реестра владения, порт канала и адреса сервера;
#            шлюз — те же ключи шовом состояния и строки LINK_IF, LINK_CHANNEL_PORT
#            юнита обвязки) → строка `link` журнала возврата (оборванный возврат
#            доводится с ней — нынешней базы к тому времени уже нет) → после возврата
#            базы и настроек возвращённый код пишет её (prev_link_put), строки юнита
#            шлюза — сразу после возврата файлов настроек хоста, до запуска обвязки.
#
# Либо вся связь нынешняя, либо вся из снимка: запись не снялась (нынешний код
# сломан — путь сторожа) — файлы линков тоже из снимка, строкой предупреждения.
#
# Форма связи — вид записи, конфига линка и выведения ключа канала — номером:
# PREV_LINK_FORM (форма этого скрипта, = FORM входа слотов) и LINKFORM= в meta снимка
# (форма прежнего кода, по его файлу). Разошлись — перевода нет: `awg-bot rollback`
# отказывает до подмены кода; сторож, откат набора и ловушка отказать не могут — связь
# возвращается из снимка, строкой предупреждения. Формы в meta нет — у прежнего кода нет
# входа переноса (сборка до него): связь из снимка, строкой журнала. Выпуск, меняющий форму, поднимает
# номер и несёт перевод вниз сюда.

PREV_LINK_FORM=1                                 # форма связи этого скрипта (awgbot/agent/slots/store/linkkeep.py, FORM)
PD_LINK=""                                       # запись связи нынешней базы и настроек — для возвращённой (prev_link_take)
PL_KEEP=" "                                      # линки, которые возврат оставляет нынешними (prev_link_keep_set)
PL_GW_UNIT_KEYS="LINK_IF LINK_CHANNEL_PORT"      # строки юнита обвязки шлюза, которые возврат оставляет нынешними
PL_BACK=""                                       # линки, вернувшиеся из снимка после отказа записи (prev_link_back)

prev_link_form_of() {  # prev_link_form_of КАТАЛОГ_КОДА → форма связи этого кода (по его файлу, без запуска); не названа — пусто
    local f="$1/awgbot/agent/slots/store/linkkeep.py"
    [[ -f "$f" ]] || return 0
    sed -n 's/^FORM: Final = \([0-9]\{1,3\}\)$/\1/p' "$f" 2>/dev/null | sed -n 1p
}

prev_link_same() {  # 0 — форма связи прежней версии (LINKFORM в meta снимка) та же, что у этого скрипта
    [[ "$(prev_data_get LINKFORM)" == "$PREV_LINK_FORM" ]]
}

prev_link_other() {  # 0 — форма связи прежней версии названа и другая: перевода нет (`awg-bot rollback` отказывает)
    local f
    f="$(prev_data_get LINKFORM)"
    [[ -n "$f" && "$f" != "$PREV_LINK_FORM" ]]
}

pl_gw_unit() { printf '%s' "${UNIT_PATH%/*}/awg-link-gw.service"; }   # юнит обвязки шлюза (раздел gw-unit, prevetc.sh)

pl_unit_line() {  # pl_unit_line ФАЙЛ КЛЮЧ → значение строки Environment= ключа (как читает её скрипт обвязки); нет — пусто
    [[ -f "$1" ]] || return 0
    sed -n "s/^Environment=\"\{0,1\}$2=\([^\"]*\)\"\{0,1\}\$/\1/p" "$1" 2>/dev/null | sed -n 1p
}

pl_json_unit() {  # pl_json_unit КЛЮЧ → значение строки юнита из PD_LINK (только знаки имени и порта)
    sed -n "s/.*\"$1\": \"\([A-Za-z0-9_.-]\{1,15\}\)\".*/\1/p" <<< "$PD_LINK" | sed -n 1p
}

pl_json_keep() {  # линки слотов обеих баз из PD_LINK (сервер, поле keep), через пробел; поля нет — пусто
    sed -n 's/.*"keep": \[\([^]]*\)\].*/\1/p' <<< "$PD_LINK" | tr -d '"' | tr ',' ' ' | tr -cd 'A-Za-z0-9_. -'
}

prev_link_take() {  # до подмены кода (prev_return_begin, возврат с данными): запись связи → PD_LINK; не вышло — пусто, строка
    PD_LINK=""
    if prev_link_other; then
        warn "форма связи со шлюзами у v$(prev_data_get PREV) другая, а перевода нет — ключи, порты линков, порт канала и адрес сервера вернутся из снимка: шлюзы, где их меняли после обновления, придётся подключить заново"
        return 0
    fi
    # форма не названа — у прежнего кода нет входа переноса (сборка до него): записать связь ему нечем
    prev_link_same || return 0
    [[ -f "$DATA_DIR/bot.db" ]] || return 0
    local out="" rc=0 unit
    if is_gateway_role; then
        unit="$(pl_gw_unit)"
        out="$(prev_code_py_agent -c 'import json, os, pathlib, sqlite3, sys
from awgbot.agent.kernel import state
con = sqlite3.connect(pathlib.Path(os.path.abspath(sys.argv[1])).as_uri() + "?mode=ro", uri=True, timeout=5)
try:
    kept = state.kept(con)
finally:
    con.close()
unit = {k: v for k, v in zip(("LINK_IF", "LINK_CHANNEL_PORT"), sys.argv[2:4]) if v}
print(json.dumps({"form": int(sys.argv[4]), "state": kept, "unit": unit}, ensure_ascii=False, sort_keys=True))' \
            "$DATA_DIR/bot.db" "$(pl_unit_line "$unit" LINK_IF)" "$(pl_unit_line "$unit" LINK_CHANNEL_PORT)" \
            "$PREV_LINK_FORM" 2>/dev/null)" || rc=$?
    else
        local snaprows
        if ! snaprows="$(pl_snap_rows)"; then
            warn "база снимка не прочитана — ключи, порты линков, порт канала и адрес сервера вернутся из снимка"
            return 0
        fi
        out="$(prev_code_py_agent -m awgbot.agent.slots.store.linkkeep take "$DATA_DIR/bot.db" "$ETC_DIR" \
            "$snaprows" 2>/dev/null)" || rc=$?
    fi
    if [[ "$rc" -eq 0 && "$out" == "{"* && "$out" != *$'\n'* ]]; then
        PD_LINK="$out"
    else
        warn "связь со шлюзами не прочитана из нынешней базы — ключи, порты линков, порт канала и адрес сервера вернутся из снимка"
    fi
    return 0
}

pl_snap_rows() {  # строки слотов базы снимка (JSON) — от root: каталог снимка закрыт для пользователя агента; не прочитаны — rc 1
    # Агентская часть входа (take, after) получает их готовыми: от агента база снимка не открывается (root 0700), и
    # отказ чтения выглядел бы как «в снимке слотов нет»
    local out
    out="$(cd "$INSTALL_DIR" && AWG_BOT_ETC_DIR="$ETC_DIR" AWG_BOT_DATA_DIR="$DATA_DIR" \
        timeout 30 ./venv/bin/python -m awgbot.agent.slots.store.linkkeep rows "$PREV_DATA/db/bot.db" 2>/dev/null)" \
        || return 1
    [[ "$out" == "{"* && "$out" != *$'\n'* ]] || return 1
    printf '%s' "$out"
}

pl_link_of() {  # pl_link_of ИМЯ_ФАЙЛА → линк, к которому он относится (awglink2.conf.next → awglink2; gw-awglink2.conf → awglink2); не линк — пусто
    local n="${1#gw-}"
    n="${n%%.conf*}"
    [[ "$n" =~ ^[A-Za-z0-9_.-]{1,15}$ ]] || return 0
    case " $PL_KEEP " in *" $n "*) printf '%s' "$n" ;; esac
}

pl_kept() { [[ -n "$(pl_link_of "$1")" ]]; }   # pl_kept ИМЯ_ФАЙЛА — 0: файл линка, который возврат оставляет нынешним

prev_link_keep_set() {  # prev_link_keep_set КАТАЛОГ_AWG — до замены файлов: линки с нынешним конфигом и двойником в снимке → PL_KEEP
    # сервер — и только линки слотов, которые есть в обеих базах с тем же устройством (поле keep записи): номер
    # снятого слота, занятый после обновления другим шлюзом, возвращается из снимка вместе со своей строкой
    PL_KEEP=" "
    if [[ -n "$(prev_return_lines linkback)" ]]; then PD_LINK=""; fi   # первый проход уже вернул связь из снимка
    [[ -n "$PD_LINK" && -n "$1" ]] || return 0
    local f n gwif keep=""
    gwif="$(pl_json_unit LINK_IF)"
    is_gateway_role || keep=" $(pl_json_keep) "
    for f in "$1"/*.conf; do
        [[ -f "$f" && ! -L "$f" ]] || continue
        n="${f##*/}"; n="${n%.conf}"
        [[ "$n" == awglink* || ( -n "$gwif" && "$n" == "$gwif" ) ]] || continue
        if [[ -n "$keep" && "$keep" != *" $n "* ]]; then continue; fi
        if [[ -f "$PREV_DATA/awg/$n.conf" ]]; then PL_KEEP="$PL_KEEP$n "; fi
    done
    return 0
}

prev_link_unchanged() {  # prev_link_unchanged «ИЗМЕНЁННЫЕ» → те же строки «имя peers|full» без линков PL_KEEP
    local n how
    while read -r n how; do
        [[ -n "$n" ]] || continue
        case "$PL_KEEP" in *" $n "*) continue ;; esac
        printf '%s %s\n' "$n" "$how"
    done <<< "$1"
}

prev_link_unit_put() {  # шлюз, после возврата файлов настроек хоста: строки LINK_IF, LINK_CHANNEL_PORT юнита обвязки — нынешними
    is_gateway_role && [[ -n "$PD_LINK" ]] || return 0
    local unit k v tmp sedx=""
    unit="$(pl_gw_unit)"
    [[ -f "$unit" && ! -L "$unit" ]] || return 0
    for k in $PL_GW_UNIT_KEYS; do
        v="$(pl_json_unit "$k")"
        [[ -n "$v" ]] || continue
        # линк — только оставшийся нынешним: конфиг линка, подключённого после снимка, возврат убрал
        if [[ "$k" == LINK_IF ]] && ! pl_kept "$v.conf"; then continue; fi
        grep -q "^Environment=\"\{0,1\}$k=" "$unit" || continue
        sedx="$sedx;s|^Environment=\"\{0,1\}$k=.*|Environment=$k=$v|"
    done
    [[ -n "$sedx" ]] || return 0
    # копия рядом cp -p (режим и владелец — как у юнита), замена — одним mv
    tmp="${unit%/*}/.${unit##*/}.link-keep"
    if cp -p "$unit" "$tmp" 2>/dev/null && sed "${sedx#;}" "$unit" > "$tmp" && mv -f "$tmp" "$unit"; then
        return 0
    fi
    rm -f "$tmp"
    warn "строки LINK_IF и LINK_CHANNEL_PORT юнита обвязки шлюза не заменены нынешними ($unit) — обвязка встанет на линке и порту канала из снимка"
    return 0
}

prev_link_put() {  # после возврата базы и настроек: запись связи (PD_LINK) — возвращённым кодом; не легла — 1 (prev_link_back)
    [[ -n "$PD_LINK" && -f "$DATA_DIR/bot.db" ]] || return 0
    local out="" rc=0
    if is_gateway_role; then
        # в записи шлюза — ключи линка: окружением, а не аргументом (аргументы видны всем в ps)
        AWG_PREV_LINK="$PD_LINK" prev_code_py_agent -c 'import json, os, sqlite3, sys
from awgbot.agent.kernel import state
rec = json.loads(os.environ.pop("AWG_PREV_LINK"))
con = sqlite3.connect(sys.argv[1], timeout=5)
try:
    state.keep_put(con, rec.get("state") or {})
    con.commit()
finally:
    con.close()' "$DATA_DIR/bot.db" >/dev/null 2>&1 || rc=$?
    else
        out="$(prev_code_py_agent -m awgbot.agent.slots.store.linkkeep put "$DATA_DIR/bot.db" "$ETC_DIR" "$PD_LINK" 2>/dev/null)" || rc=$?
    fi
    if [[ "$rc" -ne 0 ]]; then
        warn "связь со шлюзами не перенесена в возвращённую базу${out:+ ($out)} — она вернётся из снимка целиком, вместе с конфигами линков: шлюзы, где ключи, порты или адрес сервера меняли после обновления, придётся подключить заново"
        return 1
    fi
    if [[ -n "$out" ]]; then warn "связь со шлюзами перенесена в возвращённую базу не целиком: $out"; fi
    return 0
}

prev_link_back() {  # prev_link_back КАТАЛОГ_AWG — запись связи не легла: линки PL_KEEP — из снимка, как вернувшиеся другими → PL_BACK («имя full»)
    PL_BACK=""
    local awg="$1" n f h="$IFACE_HALTED" idle="$IFACE_IDLE" e
    # отметка — первой: доводка оборванного прохода не оставит файлы нынешними над базой снимка
    prev_return_note linkback 1 || true
    for n in $PL_KEEP; do PL_BACK="$PL_BACK$n full"$'\n'; done
    PL_BACK="${PL_BACK%$'\n'}"
    PD_LINK=""
    [[ -n "$PL_BACK" ]] || { PL_KEEP=" "; return 0; }
    iface_fixed_halt "$awg" "$PL_BACK"               # обвязка шлюза — стоп, пока конфиг её линка нынешний
    for e in $IFACE_HALTED; do prev_return_note halted "$e"; done
    IFACE_HALTED="$h$IFACE_HALTED"; IFACE_IDLE="$idle$IFACE_IDLE"
    for n in $PL_KEEP; do
        prev_return_step changed "$n" full || true
        for f in "$awg/$n".conf*; do
            if [[ -f "$f" && ! -e "$PREV_DATA/awg/${f##*/}" ]]; then rm -f "$f"; fi
        done
        for f in "$PREV_DATA/awg/$n".conf*; do
            if [[ -f "$f" ]]; then cp -p "$f" "$awg/" || warn "конфиг ${f##*/} из снимка не лёг в $awg"; fi
        done
        is_gateway_role && continue
        for f in "$GW_SIDES_DIR/gw-$n".conf*; do
            if [[ -f "$f" && ! -e "$PREV_DATA/gw/${f##*/}" ]]; then rm -f "$f"; fi
        done
        for f in "$PREV_DATA/gw/gw-$n".conf*; do
            if [[ -f "$f" ]]; then cp -p "$f" "$GW_SIDES_DIR/" || warn "сторона ${f##*/} из снимка не легла в $GW_SIDES_DIR"; fi
        done
    done
    PL_KEEP=" "
    return 0
}

prev_link_after_words() {  # сервер, перед словом rollback: шлюзы, подключённые после обновления, — строка предупреждения
    # слоты нынешней базы, которых в снимке нет или там на этом номере другое устройство
    is_gateway_role && return 0
    [[ -f "$DATA_DIR/bot.db" ]] || return 0
    local names snaprows
    if ! snaprows="$(pl_snap_rows)"; then
        # слоты нынешней базы (снимок пуст — все): шлюзов нет — и сказать нечего
        names="$(prev_code_py_agent -m awgbot.agent.slots.store.linkkeep after "$DATA_DIR/bot.db" '{}' \
            2>/dev/null)" || names=""
        names="$(printf '%s' "$names" | paste -sd, - | sed 's/,/, /g')"
        [[ -n "$names" ]] || return 0
        warn "база снимка не прочитана — не узнать, какие из шлюзов ($names) подключены после обновления: таких возвращённая версия знать не будет, их придётся подключить заново"
        return 0
    fi
    names="$(prev_code_py_agent -m awgbot.agent.slots.store.linkkeep after "$DATA_DIR/bot.db" "$snaprows" \
        2>/dev/null)" || names=""
    names="$(printf '%s' "$names" | paste -sd, - | sed 's/,/, /g')"
    [[ -n "$names" ]] || return 0
    warn "шлюзы, подключённые после обновления ($names), возвращённая версия знать не будет — их придётся подключить заново: на шлюзе снять установку и поставить набором с сервера"
}
