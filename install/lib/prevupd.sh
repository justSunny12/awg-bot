# install/lib/prevupd.sh — часть awg-bot.sh: что возвращённая база знает об
# обновлении, с которого её сняли.
#
# Не запускается сам: awg-bot.sh читает его при разборе вслед за prevzone.sh;
# зовут его пути возврата со снимком данных (prev_data_put в rollback.sh и
# откат набора в update.sh).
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
# Пишет вход возвращённого кода — его хранилище состояния (у кода с агентом — шов
# состояния ядра агента, у кода до него — запись состояния слияния резервной
# копии): таблицы и их вид — его, ключи — те же у всех выпусков. Ход нынешней базы
# читает нынешний код до подмены кода (prev_data_carry_take), причины — его словами:
# слова прежний код показывает как есть, код с агентом отдаёт их договору кодом по
# тем же словам. Не вышло — строка предупреждения, возврат идёт дальше.

PD_CARRY=""                                      # ход набора нынешней базы — для возвращённой (prev_data_carry_take)

prev_data_carry_take() {  # откат набора, до подмены кода: ход набора нынешней базы → PD_CARRY (JSON, причины словами); нет — пусто
    PD_CARRY=""
    [[ -f "$DATA_DIR/bot.db" ]] || return 0
    local out rc=0
    out="$(prev_code_py -c 'import json, os, pathlib, sqlite3, sys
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
from awgbot.domain.fleet.words import Words
words = Words()
for key in ("reason", "reason_main"):
    if isinstance(run.get(key), dict):
        run[key] = words.stored(run[key])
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
    out="$(prev_code_py -c 'import json, sqlite3, sys
how, carry = sys.argv[2], sys.argv[3]
con = sqlite3.connect(sys.argv[1], timeout=5)
try:
    try:
        from awgbot.agent.kernel import state
        get = lambda key: state.get(con, key)
        put = lambda key, value: state.put(con, key, value)
    except ImportError:
        from awgbot.domain.backup.merge import data
        get = lambda key: data._state_get(con, key)
        put = lambda key, value: data._state_put(con, key, value)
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
finally:
    con.close()' "$DATA_DIR/bot.db" "$how" "$PD_CARRY" 2>/dev/null)" || rc=$?
    if [[ "$rc" -ne 0 ]]; then
        warn "отметки обновления в возвращённой базе не сняты — после запуска прежняя версия может назвать итогом этого обновления «не обновился»"
    fi
    return 0
}
