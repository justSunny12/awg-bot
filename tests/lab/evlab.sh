#!/bin/bash
# evlab.sh — события очереди узлов пары для проверок сценариев: по строкам журнала узла и по
# таблице очереди (ev_outbox) в его базе. Подключается сценарием после pairlab.sh (`. evlab.sh`),
# сам не запускается.
#
# Сценарий проверяет, что и кому сказано, по имени события каталога (awgbot/proto/events.toml) —
# не по словам сообщения в макете Bot API: слова шаблона правит вычитка, имя события и его поля —
# договор. Несрочное после простоя уходит сводкой (одно сообщение на много событий), а строка
# доставки в журнале узла — у каждого события своя: «ровно одно сообщение» — это «ровно одна строка
# доставки».
#
# Узел: A, B — журнал $PL/<узел>/node.log, база $PL/<узел>/data/bot.db; G — гость: журнал
# $PL/G/guest.log, база $GUEST_DB (хранилище гостя). Имя — `kind` или `kind.variant`: без варианта
# подходит любой вариант этого вида; `*` в конце — начало имени (`evt_regionalRouting_*`).
# Момент `с ts` — секунды эпохи (date +%s); 0 или пусто — с начала журнала.
#
#   ev_count <узел> <имя> [с ts] [роль]   строк «<имя> → <роль>: доставлено (…)» в журнале узла
#                                         (роль не названа — любая)
#   ev_issued <узел> <имя> [с ts]         строк выпуска «событие <имя> → …» в журнале узла
#   ev_row <узел> <имя> [с ts] <выражение>   сколько строк очереди узла с этим именем выпущено с ts
#                                         и подходит под выражение Python над строкой `r` (колонки
#                                         ev_outbox; `f` — поля события словарём, `name` — имя с
#                                         вариантом, `re` — модуль); «True» — все строки этого имени
#   ev_fields <узел> <имя> [с ts]         поля последней строки очереди с этим именем (JSON) — в разбор провала
#   ev_wait <узел> <имя> <срок> [с ts] [роль]   ждать первой строки доставки не дольше срока (с); код 0 — дождался
#
# Базу узла помощник читает только на чтение (mode=ro): узел работает, его состояние не трогается.
GUEST_DB="${GUEST_DB:-/run/awg-bot-guest/data/bot.db}"

ev_log() {      # ev_log <узел> — путь журнала узла
    case "$1" in G) printf '%s\n' "$PL/G/guest.log" ;; *) printf '%s\n' "$PL/$1/node.log" ;; esac
}

ev_db() {       # ev_db <узел> — путь базы узла
    case "$1" in G) printf '%s\n' "$GUEST_DB" ;; *) printf '%s\n' "$PL/$1/data/bot.db" ;; esac
}

# разбор строк журнала: время в начале строки — ISO со смещением (журнал гостя, сборка с поясом) или
# местное время asctime (журнал узла стенда); строки без времени (продолжение трассировки) — не в счёт
_EV_LOG_PY='import re, sys, time
from datetime import datetime
path, pat, since, role, what = sys.argv[1], sys.argv[2], float(sys.argv[3] or 0), sys.argv[4], sys.argv[5]
TS = re.compile(r"^(\d{4}-\d\d-\d\d)[ T](\d\d:\d\d:\d\d)(?:[.,]\d+)?([+-]\d\d:?\d\d|Z)?")
NAME = r"(evt_[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)?)"
if what == "delivered":
    LINE = re.compile(NAME + r" → ([a-z_]+): доставлено \(")
else:
    LINE = re.compile(r"событие " + NAME + r" → ")
def fits(name):
    if pat.endswith("*"):
        return name.startswith(pat[:-1])
    return name == pat or ("." not in pat and name.startswith(pat + "."))
def moment(m):
    if m.group(3):
        return datetime.fromisoformat(m.group(1) + "T" + m.group(2) + m.group(3).replace("Z", "+00:00")).timestamp()
    return time.mktime(time.strptime(m.group(1) + " " + m.group(2), "%Y-%m-%d %H:%M:%S"))
n = 0
try:
    lines = open(path, encoding="utf-8", errors="replace")
except OSError:
    lines = []
for line in lines:
    t = TS.match(line)
    if not t or (since and moment(t) < since):
        continue
    got = LINE.search(line)
    if not got or not fits(got.group(1)):
        continue
    if what == "delivered" and role and got.group(2) != role:
        continue
    n += 1
print(n)'

ev_count() {
    "$PY" -c "$_EV_LOG_PY" "$(ev_log "$1")" "$2" "${3:-0}" "${4:-}" delivered
}

ev_issued() {
    "$PY" -c "$_EV_LOG_PY" "$(ev_log "$1")" "$2" "${3:-0}" "" issued
}

_EV_ROW_PY='import json, re, sqlite3, sys
from datetime import datetime
path, pat, since, expr, last = sys.argv[1], sys.argv[2], float(sys.argv[3] or 0), sys.argv[4], sys.argv[5] == "last"
def fits(name):
    if pat.endswith("*"):
        return name.startswith(pat[:-1])
    return name == pat or ("." not in pat and name.startswith(pat + "."))
try:
    con = sqlite3.connect("file:" + path + "?mode=ro", uri=True, timeout=5)
    con.row_factory = sqlite3.Row
    rows = [dict(r) for r in con.execute("SELECT * FROM ev_outbox ORDER BY seq")]
except sqlite3.Error:
    rows = []
n, tail = 0, None
for r in rows:
    name = r["kind"] + ("." + r["variant"] if r["variant"] else "")
    if not fits(name) or (since and datetime.fromisoformat(r["at"]).timestamp() < since):
        continue
    f = json.loads(r["fields"] or "{}")
    if last:
        tail = {"seq": r["seq"], "name": name, "role": r["role"], "urgency": r["urgency"], "state": r["state"],
                "acked_by": r["acked_by"], "mailed": r["mailed"], "fields": f}
    elif eval(expr, {"r": r, "f": f, "name": name, "re": re, "len": len, "any": any, "all": all, "str": str, "int": int}):
        n += 1
print(json.dumps(tail, ensure_ascii=False) if last else n)'

ev_row() {
    local since="${3:-0}" expr="${4:-True}"
    [ $# -eq 3 ] && { since=0; expr="$3"; }
    "$PY" -c "$_EV_ROW_PY" "$(ev_db "$1")" "$2" "$since" "$expr" count
}

ev_fields() {
    "$PY" -c "$_EV_ROW_PY" "$(ev_db "$1")" "$2" "${3:-0}" True last
}

ev_wait() {
    local i
    for i in $(seq 1 "$3"); do
        [ "$(ev_count "$1" "$2" "${4:-0}" "${5:-}")" -ge 1 ] && return 0
        sleep 1
    done
    return 1
}
