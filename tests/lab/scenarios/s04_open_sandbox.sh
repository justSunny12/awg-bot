#!/bin/bash
# s04_open_sandbox — процесс открытия в той же песочнице systemd-run, что у бота
# резерва (core/zone/opener.py sandbox_props — свойства ставит служба хоста): хранилище гостя смонтировано у хоста ДО
# юнита и видно хосту и юнитам гостя после него; каталоги ReadWritePaths с «-» не
# роняют юнит (код 226); из каталога данных резерва процессу виден только пакет.
#
# Проверяет:
#   1. хранилище гостя монтирует «бот» (скрипт зоны --store) в пространстве хоста;
#   2. systemd-run --wait --pipe со свойствами песочницы доводит процесс открытия до done;
#   3. после юнита на хосте есть /run/awg-bot-guest/env (tmpfs, смонтированный внутри
#      юнита со своим пространством монтирования, хосту был бы не виден);
#   4. юнит гостя (awg-bot-guest) запущен скриптом зоны;
#   5. --wipe снимает хранилище и env;
#   6. пакет-снимок журнала (часть jrn) и события основы после снимка в
#      reserve/jrn/ (как их кладёт бот резерва из jev): процесс открытия в той же
#      песочнице доходит до done шагом journal, событие после снимка — в базе гостя;
#   7. в песочнице reserve/jrn/ читается, но не пишется; из каталога данных резерва
#      видны ровно пакет и reserve/jrn/ — ни база резерва, ни стороны линков, ни
#      прочие файлы reserve/ (ничего нового сверх журнала).
#
# Отличие от боевого запуска одно: venv стенда лежит в домашнем каталоге, а
# ProtectHome=yes его скрывает; на хостах venv — в /opt/awg-bot. Здесь ProtectHome
# переопределён на tmpfs с привязкой venv только для чтения.
set -u
HERE="$(cd "$(dirname "$0")/.." && pwd)"; ROOT="$(cd "$HERE/../.." && pwd)"
Z="$ROOT/install/reserve-zone-setup.sh"
USER_="${SUDO_USER:-$(id -un)}"; HOME_="$(getent passwd "$USER_" | cut -d: -f6)"
PY="${LAB_PY:-$HOME_/venv/bin/python}"
RUN=/run/awg-bot-guest
DATA=/var/tmp/awglab-open-data
TOKEN="880000:LAB-DUMMY-token"
cleanup() {
    systemctl stop awg-bot-guest-dns-reload.path awg-bot-guest.service awg-bot-guest-dns.service 2>/dev/null
    bash "$Z" --teardown >/dev/null 2>&1; bash "$Z" --wipe >/dev/null 2>&1
    ip netns del awg-guest 2>/dev/null
    rm -rf "$DATA"
}
trap cleanup EXIT
cleanup
mkdir -p "$DATA/reserve"

# ── пакет основы: настоящие ключи AWG, база с одним профилем, точки ключа кворума ─────────────────────────────
PRIV="$(awg genkey)"; PEERPUB="$(awg genkey | awg pubkey)"
OUT="$(AWG_BOT_DATA_DIR="$DATA" LAB_PRIV="$PRIV" LAB_PEER="$PEERPUB" LAB_TOKEN="$TOKEN" "$PY" - <<'PYEOF'
import json, os, tempfile
from awgbot.common import config
from awgbot.agent.reserve.package import confparts
from awgbot.infra.db import Database
from awgbot.util import rsvkeys
from awgbot.util.rsvpkg import bot as pkgbot, seal, vpn as pkgvpn
tmp = tempfile.mkdtemp()
db = Database(os.path.join(tmp, "src.db")); db.init_schema()
cid = db.create_client("Аня", 3, "2026-01-01T00:00:00+03:00", "2099-01-01T00:00:00+03:00", "LAB-A")
db.activate_client(cid, 880002); db.admin_sync(880001); path = db.path; db.close()   # администратор — участник реплики
live = f"""[Interface]
PrivateKey = {os.environ['LAB_PRIV']}
Address = 10.8.1.1/24
ListenPort = 45877
MTU = 1376
Jc = 4
Jmin = 40
Jmax = 70
S1 = 10
S2 = 66
H1 = 5-500
H2 = 600-700
H3 = 800-900
H4 = 1000-1100

[Peer]
PublicKey = {os.environ['LAB_PEER']}
AllowedIPs = 10.8.1.2/32
"""
m = rsvkeys.new_master(); q = rsvkeys.QuorumGen.new(1, 2); k = seal.new_k()   # M и многочлен Mq кворума (порог 2)
vpn = pkgvpn.build([("awg0", live)], admin=["10.8.1.2"], dns=["10.8.1.1"], upstreams=["198.51.100.53"], tz="UTC")
conf = confparts.pack({"env": {"BOT_TOKEN": os.environ["LAB_TOKEN"]}},
                      {"app.yaml": {"network": {"server_host": "203.0.113.7", "server_port": 45877}}})
blob = seal.seal({"vpn": vpn, **conf, "lists": {}}, k=k, m=m, pkg_gen=1, m_gen=1, blobs={seal.DB_PART: pkgbot.replica(path)})
open(os.path.join(config.DATA_DIR, "reserve", "guest.pkg"), "wb").write(blob)
x1, y1 = q.reserve_point(); x2, y2 = q.gateway_point(1)
print(json.dumps({"qpoints": [[x1, y1.hex()], [x2, y2.hex()]], "qbox": q.qbox(m).hex()}))
PYEOF
)" || { echo "пакет не собрался: $OUT"; exit 1; }
QPOINTS="$(printf '%s' "$OUT" | "$PY" -c 'import json,sys; print(json.dumps(json.load(sys.stdin)["qpoints"]))')"
QBOX="$(printf '%s' "$OUT" | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["qbox"])')"

# ── 1. оболочка и хранилище — у хоста, до юнита ──────────────────────────────────────────────────
bash "$Z" --shell >/dev/null || { echo "оболочка не поднялась"; exit 1; }
bash "$Z" --store >/dev/null || { echo "хранилище гостя не смонтировалось"; exit 1; }
mountpoint -q "$RUN" || { echo "хранилище гостя не смонтировано у хоста"; exit 1; }
mkdir -p /var/lib/awg-bot-guest /run/awg-bot/rsv

# ── 2. процесс открытия в песочнице бота ─────────────────────────────────────────────────────────
mapfile -t PROPS < <(cd "$ROOT" && AWG_BOT_DATA_DIR="$DATA" "$PY" -m tests.lab.openprops --lab-core "$ROOT")
[ "${#PROPS[@]}" -gt 10 ] || { echo "свойств песочницы нет: ${PROPS[*]}"; exit 1; }
printf '%s\n' "${PROPS[@]}" | grep -qx 'ProtectSystem=strict' || { echo "песочница не strict: ${PROPS[*]}"; exit 1; }
LAB_PROPS=(-p ProtectHome=tmpfs -p "BindReadOnlyPaths=$HOME_/venv"       # venv стенда — в домашнем каталоге
    -p "ReadWritePaths=-/etc/systemd -/run/netns")                           # core в процессе открытия сам ведёт зону
# хранилище, клон и юниты гостя процесс открытия просит у core: на хосте — сокет core (класс `open`),
# на стенде core живёт в процессе — модуль запускается обёрткой стенда (tests/lab/rsvopen_lab.py)
OPEN=(--setenv=PYTHONPATH="$ROOT" "$PY" -m tests.lab.rsvopen_lab)
res="$(printf '{"qpoints": %s, "qbox": "%s", "set_record": false, "webhook_port": 443, "self_host": "198.51.100.7"}' "$QPOINTS" "$QBOX" \
    | systemd-run --wait --pipe --collect --quiet --unit=awg-bot-rsvopen-lab "${PROPS[@]}" "${LAB_PROPS[@]}" \
        --setenv=AWG_BOT_DATA_DIR="$DATA" --setenv=AWG_BOT_ENV=/dev/null "${OPEN[@]}" 2>&1)"
rc=$?
[ "$rc" -eq 0 ] || { echo "юнит открытия завершился с кодом $rc (226 — путь ReadWritePaths без «-»): $res"; exit 1; }
echo "$res" | tail -n1 | grep -qx done || { echo "последняя строка хода не done: $res"; exit 1; }

# ── 3. хранилище с env видно хосту ───────────────────────────────────────────────────────────────
[ -s "$RUN/env" ] || { echo "после юнита на хосте нет $RUN/env — хранилище смонтировано внутри юнита"; exit 1; }
[ "$(stat -c %a "$RUN/env")" = "600" ] || { echo "права env гостя не 0600"; exit 1; }
grep -q "$TOKEN" "$RUN/env" || { echo "env гостя без токена основы"; exit 1; }

# ── 4. юнит гостя запущен ───────────────────────────────────────────────────────
state="$(systemctl is-active awg-bot-guest.service 2>/dev/null)"
case "$state" in active|activating) ;; *) echo "юнит гостя не запущен: $state"; exit 1 ;; esac
systemctl stop awg-bot-guest.service 2>/dev/null

# ── 5. стирание ──────────────────────────────────────────────────────────────────────────────────
bash "$Z" --teardown >/dev/null; bash "$Z" --wipe >/dev/null || { echo "--wipe отказал"; exit 1; }
[ ! -e "$RUN/env" ] || { echo "после --wipe env гостя на месте"; exit 1; }
mountpoint -q "$RUN" && { echo "после --wipe хранилище гостя смонтировано"; exit 1; }

# ── 6. пакет-снимок журнала и события после снимка ───────────────────────────────────────────────
rm -rf "$DATA"; mkdir -p "$DATA/reserve/links"
bash "$Z" --shell >/dev/null || { echo "оболочка не поднялась (журнал)"; exit 1; }
bash "$Z" --store >/dev/null || { echo "хранилище гостя не смонтировалось (журнал)"; exit 1; }
mkdir -p /var/lib/awg-bot-guest /run/awg-bot/rsv
# прочее содержимое каталога данных резерва — песочнице не видно ни одно
printf 'SENTINEL-reserve-db\n' > "$DATA/bot.db"
printf 'SENTINEL-link-side\n' > "$DATA/reserve/links/side1.conf"
printf 'SENTINEL-other\n' > "$DATA/reserve/other.bin"
OUT="$(AWG_BOT_DATA_DIR="$DATA" LAB_PRIV="$PRIV" LAB_PEER="$PEERPUB" LAB_TOKEN="$TOKEN" "$PY" - <<'PYEOF'
import json, os, tempfile
from awgbot.common import config
from awgbot.infra.db import Database
from awgbot.util import rsvkeys
from awgbot.util.rsvjrn import event
from awgbot.util.rsvjrn.segments import Store
from awgbot.util.rsvpkg import bot as pkgbot, seal, vpn as pkgvpn
from awgbot.agent.reserve.package import confparts
tmp = tempfile.mkdtemp()
db = Database(os.path.join(tmp, "src.db")); db.init_schema()
db.jrn_capture_set(True)
cid = db.create_client("Аня", 3, "2026-01-01T00:00:00+03:00", "2099-01-01T00:00:00+03:00", "LAB-A")
db.activate_client(cid, 880002)
db.admin_sync(880001)                                  # администратор — участник реплики, номер гостю — из неё
rep, marks = pkgbot.replica_marked(db.path)
marks["cb"] = db.jrn_counts_bn()
# правка после снимка — только событием в хранилище резерва
db.create_client("Борис-после-снимка", 2, "2026-01-01T00:00:00+03:00", "2099-01-01T00:00:00+03:00", "LAB-B")
k = seal.new_k(); line = db.jrn_line()
evs = db.jrn_events_after(int(marks["i"]), 1000)
assert evs, "правка после снимка не дала событий"
by_e = {}
for ev in evs:
    by_e.setdefault(ev.e, []).append(event.seal_event(k, line, ev))
keep = Store(os.path.join(config.DATA_DIR, "reserve", "jrn"))
for e in sorted(by_e):
    keep.append_events(by_e[e])
db.close()
live = f"""[Interface]
PrivateKey = {os.environ['LAB_PRIV']}
Address = 10.8.1.1/24
ListenPort = 45877
MTU = 1376
Jc = 4
Jmin = 40
Jmax = 70
S1 = 10
S2 = 66
H1 = 5-500
H2 = 600-700
H3 = 800-900
H4 = 1000-1100

[Peer]
PublicKey = {os.environ['LAB_PEER']}
AllowedIPs = 10.8.1.2/32
"""
m = rsvkeys.new_master(); q = rsvkeys.QuorumGen.new(1, 2)   # M и многочлен Mq кворума (порог 2)
vpn = pkgvpn.build([("awg0", live)], admin=["10.8.1.2"], dns=["10.8.1.1"], upstreams=["198.51.100.53"], tz="UTC")
conf = confparts.pack({"env": {"BOT_TOKEN": os.environ["LAB_TOKEN"]}},
                      {"app.yaml": {"network": {"server_host": "203.0.113.7", "server_port": 45877}}})
blob = seal.seal({"vpn": vpn, **conf, "lists": {}, "jrn": {"v": 1, **marks}}, k=k, m=m, pkg_gen=2, m_gen=1,
                 blobs={seal.DB_PART: rep})
open(os.path.join(config.DATA_DIR, "reserve", "guest.pkg"), "wb").write(blob)
x1, y1 = q.reserve_point(); x2, y2 = q.gateway_point(1)
print(json.dumps({"qpoints": [[x1, y1.hex()], [x2, y2.hex()]], "qbox": q.qbox(m).hex(), "events": len(evs)}))
PYEOF
)" || { echo "пакет-снимок журнала не собрался: $OUT"; exit 1; }
QPOINTS="$(printf '%s' "$OUT" | "$PY" -c 'import json,sys; print(json.dumps(json.load(sys.stdin)["qpoints"]))')"
QBOX="$(printf '%s' "$OUT" | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["qbox"])')"
NEV="$(printf '%s' "$OUT" | "$PY" -c 'import json,sys; print(json.load(sys.stdin)["events"])')"
ls "$DATA/reserve/jrn/"ev-*.seg >/dev/null 2>&1 || { echo "сегмента событий в reserve/jrn нет — сценарий не собрал журнал"; exit 1; }
mapfile -t PROPS < <(cd "$ROOT" && AWG_BOT_DATA_DIR="$DATA" "$PY" -m tests.lab.openprops --lab-core "$ROOT")
res="$(printf '{"qpoints": %s, "qbox": "%s", "set_record": false, "webhook_port": 443, "self_host": "198.51.100.7"}' "$QPOINTS" "$QBOX" \
    | systemd-run --wait --pipe --collect --quiet --unit=awg-bot-rsvopen-lab "${PROPS[@]}" "${LAB_PROPS[@]}" \
        --setenv=AWG_BOT_DATA_DIR="$DATA" --setenv=AWG_BOT_ENV=/dev/null "${OPEN[@]}" 2>&1)"
rc=$?
[ "$rc" -eq 0 ] || { echo "юнит открытия по журналу завершился с кодом $rc: $res"; exit 1; }
echo "$res" | grep -qx journal || { echo "открытие пошло мимо журнала (нет шага journal): $res"; exit 1; }
echo "$res" | tail -n1 | grep -qx done || { echo "последняя строка хода по журналу не done: $res"; exit 1; }
systemctl stop awg-bot-guest.service 2>/dev/null
got="$("$PY" - "$RUN/data/bot.db" <<'PYEOF'
import sqlite3, sys
con = sqlite3.connect(sys.argv[1])
print(con.execute("SELECT count(*) FROM clients WHERE name = 'Борис-после-снимка'").fetchone()[0])
PYEOF
)"
[ "$got" = "1" ] || { echo "событие после снимка ($NEV шт.) из reserve/jrn не попало в базу гостя: $got"; exit 1; }

# ── 7. что видно процессу открытия ───────────────────────────────────────────────────────────────
sand() { systemd-run --wait --pipe --collect --quiet "${PROPS[@]}" "${LAB_PROPS[@]}" "$@" 2>&1; }
sand /bin/sh -c "cat '$DATA'/reserve/jrn/ev-*.seg >/dev/null" \
    || { echo "песочнице не читается reserve/jrn"; exit 1; }
sand /bin/sh -c "touch '$DATA/reserve/jrn/probe'" >/dev/null && { echo "песочница пишет в reserve/jrn"; exit 1; }
[ ! -e "$DATA/reserve/jrn/probe" ] || { echo "запись песочницы в reserve/jrn дошла до диска резерва"; exit 1; }
seen="$(sand /bin/ls -A "$DATA" | tr '\n' ' ')"
[ "$seen" = "reserve " ] || { echo "в каталоге данных резерва песочнице видно лишнее: $seen"; exit 1; }
seen="$(sand /bin/ls -A "$DATA/reserve" | sort | tr '\n' ' ')"
[ "$seen" = "guest.pkg jrn " ] || { echo "в reserve/ песочнице видно не только пакет и журнал: $seen"; exit 1; }
out="$(sand /bin/cat "$DATA/bot.db")"
echo "$out" | grep -q SENTINEL && { echo "песочнице видна база резерва"; exit 1; }
bash "$Z" --teardown >/dev/null; bash "$Z" --wipe >/dev/null
echo ok
