# install/lib/prevupd.sh — часть awg-bot.sh: что возвращённая база знает об
# обновлении, с которого её сняли.
#
# Не запускается сам: awg-bot.sh читает его при разборе вслед за prevetc.sh;
# зовут его пути возврата со снимком данных (prev_data_put в rollback.sh и
# откат набора в updhold.sh).
#
# Снимок снимается во второй половине обновления, когда агент уже записал в базу
# состояние идущего обновления: отметку ожидания итога (update_pending — тег, на
# который шли) и ход набора (fleet_target) с отметкой шага сервера. Возвращённый
# код прочёл бы их как своё текущее обновление и назвал бы чужой исход: после
# намеренного `awg-bot rollback` — «не обновился до …» и «набор откатился: сервер
# не обновился» с «🔁 Повторить», после отката набора — «сервер не применил
# ступень» вместо причины, по которой набор откатывался. Поэтому возврат приводит
# их к тому, что было на деле:
#
#   none    `awg-bot rollback`: обновления нет — отметки ожидания итога нет, идущий
#           ход набора снят (законченный остаётся историей);
#   pending сторож: отметки ожидания итога нет — исход («не вышла на связь»)
#           называет метка отката, а ход прежний процесс разбирает по ней же;
#   carry   откат набора: отметки ожидания итога нет, ход — нынешний (с причиной
#           отката и откаченными шагами шлюзов): прежний процесс доводит его до
#           итога сам, как без снимка.
#
# Там же — отметка сказанной загрузки (host_boot_id): в снимке она прежняя, и
# возвращённый агент объявил бы «перезагрузился» о загрузке, о которой уже сказано,
# или о той, которой не было. Возврат ставит нынешнюю.
#
# Пишет вход возвращённого кода — шов состояния ядра агента
# (awgbot.agent.kernel.state): таблицы и их вид — его, ключи — те же у всех
# выпусков 5.x. Ход нынешней базы читает нынешний код до подмены кода
# (prev_data_carry_take) и переносит в возвращённую базу таким, как он хранится:
# причины у 5.x — кодом с данными, слова строит показывающий. Не вышло — строка
# предупреждения, возврат идёт дальше. Ход, взятый до подмены кода, лежит и в журнале
# возврата (строка carry, prevreturn.sh): возврат, оборванный посреди, доводка кладёт
# в базу с ним же — нынешней базы к тому времени уже нет.
#
# Шлюз тем же приёмом переносит команду сервера (ключ cmd модуля обновлений шлюза):
# откат по слову сервера (__update_revert) с возвратом данных кладёт базу, снятую во
# второй половине обновления, — в ней команда ещё «ставится». Возвращённый процесс
# ответил бы серверу «не обновился»; с нынешней записью («возвращаю на …») он отвечает
# «возвращён» с номером сервера. Строка журнала — gwcmd.

PD_CARRY=""                                      # ход набора нынешней базы — для возвращённой (prev_data_carry_take)
PD_GWCMD=""                                      # шлюз: команда сервера нынешней базы — для возвращённой (prev_data_gwcmd_take)

prev_data_carry_take() {  # откат набора, до подмены кода: ход набора нынешней базы → PD_CARRY (JSON, как хранится); нет — пусто
    PD_CARRY=""
    [[ -f "$DATA_DIR/bot.db" ]] || return 0
    local out rc=0
    out="$(prev_code_py_agent -c 'import json, os, pathlib, sqlite3, sys
from awgbot.agent.kernel import state
uri = pathlib.Path(os.path.abspath(sys.argv[1])).as_uri() + "?mode=ro"
con = sqlite3.connect(uri, uri=True, timeout=5)
try:
    raw = state.get(con, "fleet_target") or ""
finally:
    con.close()
run = json.loads(raw) if raw else None
if not isinstance(run, dict) or not run:
    sys.exit(3)
print(json.dumps(run, ensure_ascii=False))' "$DATA_DIR/bot.db" 2>/dev/null)" || rc=$?
    if [[ "$rc" -eq 0 && "$out" == "{"* ]]; then
        PD_CARRY="$out"
    elif [[ "$rc" -ne 3 ]]; then
        warn "ход набора не прочитан из нынешней базы — после отката набора его итог назовёт причину по возвращённой базе"
    fi
    return 0
}

prev_data_updates_settle() {  # prev_data_updates_settle none|pending|carry — отметки обновления в возвращённой базе (после её возврата); пусто — как есть
    local how="${1:-}" out rc=0
    [[ -n "$how" && -f "$DATA_DIR/bot.db" ]] || return 0
    out="$(prev_code_py_agent -c 'import json, sqlite3, sys
how, carry = sys.argv[2], sys.argv[3]
con = sqlite3.connect(sys.argv[1], timeout=5)
try:
    from awgbot.agent.kernel import state
    get = lambda key: state.get(con, key)
    put = lambda key, value: state.put(con, key, value)
    done = []
    if get("update_pending"):
        put("update_pending", "")
        done.append("pending")
    if how == "none":
        try:
            run = json.loads(get("fleet_target") or "null")
        except ValueError:
            run = None
        if isinstance(run, dict) and run.get("state") in ("running", "rolling_back"):
            put("fleet_target", "")
            done.append("run")
    elif how == "carry" and carry:
        put("fleet_target", carry)
        done.append("run")
    con.commit()
    print(" ".join(done))
    # после главного и отдельно: сбой здесь стоит лишнего «перезагрузился», а не отметок обновления
    try:
        with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as f:
            boot = f.read().strip()
        if boot and get("host_boot_id"):
            put("host_boot_id", boot)
            con.commit()
    except Exception:
        pass
finally:
    con.close()' "$DATA_DIR/bot.db" "$how" "$PD_CARRY" 2>/dev/null)" || rc=$?
    if [[ "$rc" -ne 0 ]]; then
        warn "отметки обновления в возвращённой базе не сняты — после запуска прежняя версия может назвать итогом этого обновления «не обновился»"
    fi
    if [[ "$how" == "carry" ]]; then prev_data_gwcmd_put; fi
    return 0
}

prev_data_gwcmd_take() {  # шлюз, откат по слову сервера, до подмены кода: команда сервера нынешней базы → PD_GWCMD (JSON, как хранится); нет — пусто
    PD_GWCMD=""
    is_gateway_role && [[ -f "$DATA_DIR/bot.db" ]] || return 0
    local out rc=0
    out="$(prev_code_py_agent -c 'import json, os, pathlib, sqlite3, sys
from awgbot.agent.kernel import state
uri = pathlib.Path(os.path.abspath(sys.argv[1])).as_uri() + "?mode=ro"
con = sqlite3.connect(uri, uri=True, timeout=5)
try:
    raw = state.get(con, "cmd") or ""
finally:
    con.close()
cmd = json.loads(raw) if raw else None
if not isinstance(cmd, dict) or not cmd:
    sys.exit(3)
print(json.dumps(cmd, ensure_ascii=False, sort_keys=True))' "$DATA_DIR/bot.db" 2>/dev/null)" || rc=$?
    if [[ "$rc" -eq 0 && "$out" == "{"* ]]; then
        PD_GWCMD="$out"
    elif [[ "$rc" -ne 3 ]]; then
        warn "команда сервера не прочитана из нынешней базы — после возврата шлюз ответит серверу по возвращённой базе"
    fi
    return 0
}

prev_data_gwcmd_put() {  # после возврата базы: команда сервера (PD_GWCMD) — в возвращённую базу её кодом; нет — ничего
    [[ -n "$PD_GWCMD" && -f "$DATA_DIR/bot.db" ]] || return 0
    prev_code_py_agent -c 'import sqlite3, sys
from awgbot.agent.kernel import state
con = sqlite3.connect(sys.argv[1], timeout=5)
try:
    state.put(con, "cmd", sys.argv[2])
    con.commit()
finally:
    con.close()' "$DATA_DIR/bot.db" "$PD_GWCMD" >/dev/null 2>&1 \
        || warn "команда сервера не перенесена в возвращённую базу — после возврата шлюз ответит серверу по возвращённой базе"
    return 0
}
