# install/lib/restore.sh — часть awg-bot.sh: восстановление сервера AWG из резервной копии.
#
# Не запускается сам: awg-bot.sh читает его при разборе вслед за prevhost.sh; пути, part_run, замок
# установки (update_lock), метки агенту (agent_mark_put), окружение и песочница агента (agent_env,
# agent_sandbox), жизненный цикл частей (parts_stop, parts_down, parts_start, core_stop) и интерфейсы
# (iface_conf_changed, iface_units_settle) — оттуда.
#
# `awg-bot restore <файл>` — человек за терминалом: копию осматривает агент (tools/restore.py — фраза,
# план, слово restore), запуск ставит служба хоста временным юнитом; здесь — только ход этого юнита до
# его выхода и итог. `awg-bot restore --yes <копия>` — сам юнит: копия и план с одноразовым ключом — в
# каталоге службы хоста под /tmp (AWG_RESTORE_CLEANUP: каталог убирается по окончании; и юнит по выходе
# убирает его сам, ExecStopPost=, — даже если сценарий не дошёл до своей ловушки; перед этим тот же
# ExecStopPost= доводит прерванное по журналу замены: `awg-bot restore --settle`).
#
# Граница доверия: всё, что отдаёт вход слияния (он идёт от пользователя агента), root не открывает в
# каталогах частей и разбирает только кодом с пределами (tools/restorefiles.py): цели замены у файлов
# агента — закрытый перечень, а не поиск в его каталоге; архив файлов хоста — только обычные файлы с
# именами раскладки; конфиг с хуками awg-quick (их исполняет root) — отказ.
#
# Порядок сценария:
#   1. замок установки; каталог конфигов AWG; бот и агент — стоп (вход слияния при живом агенте откажет);
#   2. вход слияния агента (python -m awgbot agent restore) — временным юнитом в песочнице юнита агента:
#      копия и план — дескрипторами, файлы агента он кладёт рядом с живыми под .restore-new, на stdout —
#      архив файлов службы хоста с итогом слияния (restore-merge.json) последним;
#   3. файлы хоста — рядом с местом (.restore-new); что сейчас работает из юнитов интерфейсов;
#   4. стоп службы хоста; замена: прежнее уходит в .restore-old (база — со спутниками -wal/-shm, модели
#      службы хоста у интерфейсов с новыми конфигами — тоже), новое встаёт на место; файлы агента и бота
#      переносят их пользователи — root их не открывает;
#   5. старт службы хоста → запрет на закрытые устройства восстановленной базы (tools/fwdrop.py, класс
#      cli) → точка невозврата: .restore-old прочь, маркер restore-done.json → интерфейсы с новыми
#      конфигами (по правилу снимка данных) → агент и бот.
# Отказ — restore-failed.json с кодом по месту (RestoreCode) и подъём частей при любом исходе; отказ на
# замене или на запрете — прежнее из .restore-old.
# Замена, её журнал и возврат по нему (из ловушки, из ExecStopPost= после KILL и из ExecStartPre= службы
# хоста после обрыва питания) — restoreswap.sh.

RESTORE_COPY_NAME="restore-pending.tgz.enc"        # копия, которую приготовил агент (служба хоста берёт только её)
RESTORE_PLAN_NAME="restore-pending.plan.json"      # план вопроса с одноразовым ключом копии — рядом с ней
RESTORE_TMP_DIR="/tmp"                             # каталог службы хоста с копией — только отсюда
RESTORE_WORK_PREFIX="awg-core-restore-"
RESTORE_NEW=".restore-new"
RESTORE_OLD=".restore-old"
RESTORE_ENTRY_UNIT="awg-bot-restore-entry"         # вход слияния: один на хост (восстановление — под замком установки)
RESTORE_KNOWN=" busy open decrypt unpack not_backup label newer plan old_os awg_dir stop copy_lost merge prepare blocks swap aborted "
RESTORE_RESULT="$UPDATE_ROOT_DIR/restore-result"   # итог для хода в терминале: «<юнит> <код|ok>»
RESTORE_SWAP="$UPDATE_ROOT_DIR/restore-swap"       # журнал восстановления (формат — у restore_journal_load)
RESTORE_KEEP="$UPDATE_ROOT_DIR/restore-data"       # данные довершения у журнала: итог слияния, now/ — состояние интерфейсов до замены
RESTORE_UNIT="${AWG_RESTORE_UNIT:-}"               # имя своего юнита: его ставит служба хоста, по нему итог узнаёт ход в терминале

RESTORE_PHASE=""          # "" — ничего не остановлено; stopped — бот и агент стоят; swapping — идёт замена; done — замена принята
RESTORE_CODE=""           # причина отказа кодом (RestoreCode) — в маркер
RESTORE_DETAIL=""         # текст системы при отказе
RESTORE_WORK=""           # каталог службы хоста с копией
RESTORE_ERR=""
RESTORE_AGENT=()          # файлы агента, которые вход может положить под .restore-new (закрытый перечень)
RESTORE_TARGETS=()        # цели замены по порядку
RESTORE_AS=()             # чей файл (пользователь части; пусто — root)
RESTORE_U=""              # чей файл — ответ restore_as

restore_fail() {  # restore_fail КОД СЛОВА [ТЕКСТ_СИСТЕМЫ] — отказ с причиной для маркера
    RESTORE_CODE="$1"; RESTORE_DETAIL="${3:-}"
    die "$2"
}

restore_owner() {  # restore_owner ПУТЬ → пользователь части, чей каталог держит путь (и вложенные); не каталог части — пусто
    local u=""
    case "$1" in
        "$AGENT_CONF"/*|"$DATA_DIR"/*) u="$AGENT_USER" ;;
        "$BOT_CONF"/*) u="$BOT_USER" ;;
    esac
    [[ -n "$u" ]] && getent passwd "$u" >/dev/null 2>&1 && printf '%s' "$u"
    return 0
}

restore_as() {  # restore_as ПУТЬ → RESTORE_U: чей файл; в каталоге части без её пользователя — отказ (root файлов частей не трогает)
    [[ "$1" != *$'\n'* ]] || restore_fail prepare "путь файла копии не по форме — ничего не изменилось"
    RESTORE_U="$(restore_owner "$1")"
    [[ -z "$RESTORE_U" ]] || return 0
    case "$1" in
        "$AGENT_CONF"/*|"$DATA_DIR"/*|"$BOT_CONF"/*)
            restore_fail prepare "у файла $1 нет пользователя его части — ничего не изменилось" ;;
    esac
}

restore_note() {  # restore_note t|n ПУТЬ — в журнал: t — цель замены, n — только уборка её .restore-new
    restore_as "$2"
    if [[ "$1" == t ]]; then RESTORE_TARGETS+=("$2"); RESTORE_AS+=("$RESTORE_U"); fi
    printf '%s %s %s\n' "$1" "${RESTORE_U:--}" "$2" >> "$RESTORE_SWAP" \
        || restore_fail prepare "журнал восстановления не записан — ничего не изменилось"
}

restore_add() { restore_note t "$1"; }

restore_work_ok() {  # restore_work_ok КАТАЛОГ — каталог службы хоста с копией: только под /tmp, своим префиксом
    case "$1" in "$RESTORE_TMP_DIR/$RESTORE_WORK_PREFIX"*) ;; *) return 1 ;; esac
    [[ "$1" =~ ^[A-Za-z0-9/._-]+$ && "$1" != *..* ]]
}

restore_take() {  # restore_take КОПИЯ — копия и план в каталоге службы хоста → RESTORE_WORK; отказ — restore_fail
    local copy="$1" dir
    dir="$(dirname "$copy")"
    # копии или плана нет там, где их положила служба хоста, — потерялись по дороге (не «копия не та»)
    restore_work_ok "$dir" || restore_fail copy_lost "копия восстановления не из каталога службы хоста: $copy"
    RESTORE_WORK="$dir"
    [[ "$(basename "$copy")" == "$RESTORE_COPY_NAME" && -f "$copy" && ! -L "$copy" ]] \
        || restore_fail copy_lost "нет копии, которую приготовил агент: $copy"
    [[ -f "$dir/$RESTORE_PLAN_NAME" && ! -L "$dir/$RESTORE_PLAN_NAME" ]] \
        || restore_fail copy_lost "нет плана восстановления рядом с копией"
    # без одноразового ключа в плане копию не открыть: отказ до остановки частей
    grep -q '"copy_key": *"[A-Za-z0-9+/=]\{16,\}"' "$dir/$RESTORE_PLAN_NAME" \
        || restore_fail plan "в плане восстановления нет ключа копии"
}

restore_cleanup() {  # каталог службы хоста с копией — прочь (путь — только тот, что проверил restore_take)
    [[ -n "$RESTORE_WORK" && -d "$RESTORE_WORK" ]] && rm -rf -- "$RESTORE_WORK"
    RESTORE_WORK=""
}

restore_files_tool() { cli_tool restorefiles "$@"; }

restore_words() {  # restore_words КОД [ТЕКСТ_СИСТЕМЫ] — причина отказа словами (те же, что в чате)
    local got
    got="$(restore_files_tool why "$@" 2>/dev/null)" || got=""
    printf '%s' "${got:-слияние копии не прошло — ничего не изменилось}"
}

restore_names() {  # закрытый перечень файлов агента, которые вход может положить рядом с живыми → RESTORE_AGENT
    local list name
    list="$(restore_files_tool names)" || restore_fail prepare "перечень файлов агента не прочитан — ничего не изменилось"
    RESTORE_AGENT=()
    while IFS= read -r name; do
        [[ -n "$name" ]] || continue
        [[ "$name" =~ ^agent/[A-Za-z0-9_.-]+$ && "$name" != *..* ]] \
            || restore_fail prepare "перечень файлов агента не по форме — ничего не изменилось" "$name"
        RESTORE_AGENT+=("$AGENT_CONF/${name#agent/}")
    done <<< "$list"
}

restore_journal_open() {  # restore_journal_open КАТАЛОГ_AWG — журнал и каталог данных довершения до первой остановки частей
    # Данные довершения — не в каталоге копии под /tmp: после обрыва питания его нет, а доводке на старте
    # службы хоста они нужны. Каталог без журнала — от оборванной уборки прежнего: прочь
    ( umask 077; rm -rf -- "$RESTORE_KEEP" && mkdir -m 700 "$RESTORE_KEEP" \
        && printf 'work %s\nawg %s\n' "$RESTORE_WORK" "$1" > "$RESTORE_SWAP" ) 2>/dev/null \
        || restore_fail prepare "журнал восстановления не записан — ничего не изменилось"
}

restore_merge_run() {  # вход слияния в песочнице агента: архив файлов хоста → $RESTORE_WORK/merge.tar; отказ — restore_fail
    local out="$RESTORE_WORK/merge.tar" err="$RESTORE_WORK/merge.err" role rc=0 line code detail f
    local -a props=() envs=()
    [[ -n "$(restore_owner "$DATA_DIR/bot.db")" ]] \
        || restore_fail merge "нет пользователя агента $AGENT_USER — файлы агента root не пишет"
    # что вход может оставить, убирается при любом отказе — и при сигнале посреди входа
    for f in "${RESTORE_AGENT[@]}" "$DATA_DIR/bot.db" "$DATA_DIR/restore-ui.json"; do restore_note n "$f"; done
    # роль не прочитана — вход откажет сам, и отказ ляжет в маркер его кодом
    role="$(install_role)" || role=""
    while IFS= read -r line; do props+=("--property=$line"); done < <(agent_sandbox "$role")
    while IFS= read -r line; do envs+=("--setenv=$line"); done < <(agent_env "$role")
    # Копия из чата — недоверенное: вход получает ровно права юнита агента (каталог запуска — его
    # WorkingDirectory=). Копию и план открывает systemd (каталог службы хоста агенту закрыт) и отдаёт
    # дескрипторами 3 и 4 по порядку
    props+=("--property=OpenFile=$RESTORE_WORK/$RESTORE_COPY_NAME:copy:read-only"
            "--property=OpenFile=$RESTORE_WORK/$RESTORE_PLAN_NAME:plan:read-only")
    # oneshot: у простой службы смерть от SIGTERM (и HUP, INT, PIPE) для systemd — чистый выход, и
    # systemd-run --wait отдал бы 0, как удача входа; у oneshot сигнал — отказ, код 255. Сам вход по TERM
    # и HUP выходит кодом 128+N, но сигнал, пришедший до его обработчика (пока грузится код), убил бы молча
    systemd-run --pipe --wait --collect --quiet --service-type=oneshot --unit="$RESTORE_ENTRY_UNIT" "${props[@]}" "${envs[@]}" \
        -- "$INSTALL_DIR/venv/bin/python" -m awgbot agent restore --copy-fd 3 --plan-fd 4 </dev/null >"$out" 2>"$err" || rc=$?
    if [[ "$rc" -eq 0 ]]; then
        [[ -f "$DATA_DIR/bot.db$RESTORE_NEW" ]] || restore_fail merge "слияние не оставило базы — ничего не изменилось" "bot.db"
        # цели — сразу: отказ распаковки или сигнал до раскладки уберёт их по журналу
        for f in "${RESTORE_AGENT[@]}"; do
            [[ -e "$f$RESTORE_NEW" || -L "$f$RESTORE_NEW" ]] && restore_add "$f"
        done
        # Спутники прежней базы — её: рядом с новой базой непустой журнал убитого агента накатился бы на
        # результат. Уходят в дубль вместе с ней и возвращаются с ней при откате
        for f in -wal -shm -journal; do restore_add "$DATA_DIR/bot.db$f"; done
        restore_add "$DATA_DIR/bot.db"
        restore_add "$DATA_DIR/restore-ui.json"
        return 0
    fi
    line="$(tail -n 1 "$err" 2>/dev/null)" || line=""
    # журнал входа — в журнал юнита сценария (последняя строка — отказ кодом — ниже словами)
    sed '$d' "$err" >&2 2>/dev/null || true
    code="" detail=""
    if [[ "$rc" -eq 1 ]]; then
        code="$(printf '%s' "$line" | sed -n 's/^{"code": *"\([a-z_]*\)".*$/\1/p')"
        detail="$(printf '%s' "$line" | sed -n 's/^.*"detail": *"\(.*\)"}$/\1/p')"
        detail="${detail//\\/}"                      # экранирование JSON входа — json_str маркера поставит своё
    elif [[ "$rc" -eq 255 ]]; then
        detail="signal"                              # systemd-run --wait: вход убит сигналом (номер он не отдаёт)
    elif [[ "$rc" -gt 128 ]]; then
        detail="signal $(( rc - 128 ))"
    else
        detail="$line"
    fi
    [[ -n "$code" && "$RESTORE_KNOWN" == *" $code "* ]] || code="aborted"
    restore_fail "$code" "$(restore_words "$code" "$detail")" "$detail"
}

restore_unpack() {  # архив входа → $RESTORE_WORK/host кодом с пределами; не по форме — merge, конфиг с хуками — prepare
    local errf="$RESTORE_WORK/unpack.err" rc=0 why
    restore_files_tool unpack --tar "$RESTORE_WORK/merge.tar" --into "$RESTORE_WORK/host" 2>"$errf" || rc=$?
    [[ "$rc" -eq 0 ]] && return 0
    why="$(tail -n 1 "$errf" 2>/dev/null)" || why=""
    # хуки Pre/Post awg-quick исполняет root при подъёме интерфейса — такой конфиг из копии не кладётся вовсе
    [[ "$rc" -ne 3 ]] || restore_fail prepare "в копии конфиг AWG с хуками PreUp/PostUp/PreDown/PostDown или SaveConfig — ничего не изменилось" "$why"
    restore_fail merge "итог слияния не по форме — ничего не изменилось" "$why"
}

restore_stage_root() {  # restore_stage_root ИСТОЧНИК ЦЕЛЬ — файл хоста рядом с целью (0600), если отличается
    cmp -s "$1" "$2" 2>/dev/null && return 0
    mkdir -p "$(dirname "$2")" || return 1
    # umask 077: конфиги AWG и стороны шлюзов несут закрытые ключи — 0644 между cp и chmod они не лежат
    ( umask 077; cp "$1" "$2$RESTORE_NEW" ) && chmod 600 "$2$RESTORE_NEW" || { rm -f "$2$RESTORE_NEW"; return 1; }
    restore_sync -- "$2$RESTORE_NEW"
    restore_add "$2"
}

restore_stage_part() {  # restore_stage_part ИСТОЧНИК ЦЕЛЬ — файл каталога части рядом с целью, её пользователем
    restore_as "$2"
    # источник открывает root (каталог службы хоста), а файл в каталоге части пишет её пользователь
    part_run "$RESTORE_U" sh -c 'umask 077; cat > "$1"' sh "$2$RESTORE_NEW" < "$1" || return 1
    restore_add "$2"
}

restore_stage() {  # restore_stage КАТАЛОГ_AWG — всё заменяемое рядом с местом; отказ — restore_fail prepare
    local awg="$1" host="$RESTORE_WORK/host" f n prep=0 changed fresh=""
    changed="$(iface_conf_changed "$awg" "$host/awg" 2>/dev/null)" || changed=""
    for f in "$host"/awg/*.conf; do
        [[ -f "$f" ]] || continue
        n="$(basename "$f" .conf)"
        # живого двойника нет — юнита интерфейса тоже: правило снимка его не поднимет, скажем человеку
        [[ -f "$awg/$n.conf" ]] || fresh+="$n"$'\n'
        cmp -s "$f" "$awg/$n.conf" 2>/dev/null && continue
        restore_stage_root "$f" "$awg/$n.conf" || prep=1
        # модель интерфейса у службы хоста — прочь, пока она стоит: на старте она примет новый файл целиком
        restore_add "$CORE_STATE_DIR/iface/$n.json"
    done
    for f in "$host"/root/gw-awglink*.conf; do
        [[ -f "$f" ]] || continue
        restore_stage_root "$f" "$GW_SIDES_DIR/$(basename "$f")" || prep=1
    done
    if [[ -f "$host/bot/display.yaml" ]]; then
        restore_stage_part "$host/bot/display.yaml" "$BOT_CONF/display.yaml" || prep=1
    fi
    [[ "$prep" -eq 0 ]] || restore_fail prepare "файлы копии не легли рядом с текущими — ничего не изменилось (проверь свободное место)"
    # что сейчас работает из юнитов интерфейсов и какие сменятся — правило снимка данных для подъёма после замены
    # (и для возврата на загрузке); итог слияния — для маркера итога: оба — у журнала, до строки swap
    ( umask 077; mkdir "$RESTORE_KEEP/now" \
        && { iface_unit_candidates "$awg" | iface_units_state; iface_kernel_state "$awg"; } > "$RESTORE_KEEP/now/meta" \
        && printf '%s' "$changed" > "$RESTORE_KEEP/now/changed" \
        && printf '%s' "$fresh" > "$RESTORE_KEEP/now/fresh" \
        && cp "$host/restore-merge.json" "$RESTORE_KEEP/restore-merge.json" ) \
        || restore_fail prepare "состояние интерфейсов не прочитано — ничего не изменилось"
}

restore_core_start() {  # служба хоста — снова; 1 — не поднялась
    # отказ — не выход: откат и подъём частей (и в ловушке тоже)
    systemctl start "$CORE_SERVICE" 2>/dev/null
}

restore_blocks() {  # запрет на закрытые устройства восстановленной базы — у службы хоста, классом терминала
    cli_tool fwdrop --merge "$RESTORE_KEEP/restore-merge.json" --sock "/run/$CORE_SERVICE/core.sock"
}

restore_done_mark() {  # маркер итога — агенту: его шаг старта скажет итог и начнёт ожидание шлюзов
    local merge="$RESTORE_KEEP/restore-merge.json" at
    if [[ ! -f "$merge" ]]; then
        warn "итога слияния нет — маркер итога восстановления не записан, агент не скажет итог в чате"
        return 0
    fi
    at="$(sed -n 's/.*"created_at": *"\([^"]*\)".*/\1/p' "$merge")" || at=""
    at="${at%%$'\n'*}"
    if agent_mark_put "$DATA_DIR/restore-done.json" \
            "$(printf '{"created_at": %s, "merge": %s}' "$(json_str "$at")" "$(cat "$merge")")"$'\n'; then
        printf 'marked\n' >> "$RESTORE_SWAP" 2>/dev/null || true
    else
        warn "маркер итога восстановления не записан — агент не скажет итог в чате"
    fi
}

restore_ifaces() {  # restore_ifaces КАТАЛОГ_AWG — интерфейсы с новыми конфигами по правилу снимка данных
    local changed links n
    changed="$(cat "$RESTORE_KEEP/now/changed" 2>/dev/null)" || changed=""
    PREV_DATA="$RESTORE_KEEP/now" iface_units_settle "$1" "$changed" "до восстановления"
    printf 'settled\n' >> "$RESTORE_SWAP" 2>/dev/null || true
    # конфиг из копии без живого двойника: линки слотов поднимает модуль слотов агента, окном переезда ведает
    # переезд, прочие — человек
    links="$(restore_files_tool links "$RESTORE_KEEP/restore-merge.json" 2>/dev/null)" || links=""
    while IFS= read -r n; do
        [[ -n "$n" ]] || continue
        [[ $'\n'"$links"$'\n' == *$'\n'"$n"$'\n'* ]] && continue
        warn "интерфейс $n из резервной копии положен, но не поднят — подними: sudo systemctl enable --now awg-quick@$n"
    done < <(cat "$RESTORE_KEEP/now/fresh" 2>/dev/null || true)
}

restore_fail_mark() {  # маркер отказа — агенту: его шаг старта скажет причину
    agent_mark_put "$DATA_DIR/restore-failed.json" \
        "$(printf '{"code": %s, "detail": %s, "version": "", "installed": %s}' "$(json_str "$RESTORE_CODE")" \
           "$(json_str "$RESTORE_DETAIL")" "$(json_str "$(tree_version "$INSTALL_DIR")")")"$'\n' \
        || warn "маркер отказа восстановления не записан — агент не скажет причину в чате"
}

restore_result() {  # restore_result ИТОГ — строка итога для хода в терминале (под юнитом; вне юнита — ничего)
    [[ "$RESTORE_UNIT" =~ ^awg-bot-restore-[0-9a-f]+$ ]] || return 0
    ( umask 077; printf '%s %s\n' "$RESTORE_UNIT" "$1" > "$RESTORE_RESULT" ) 2>/dev/null || true
}

restore_exit() {  # ловушка сценария: по журналу — откат или довершение, части вверх, маркер, копия прочь
    local rc=$?
    # второй сигнал посреди отката оставил бы хост наполовину вернувшимся
    trap '' TERM HUP
    trap - EXIT
    if [[ "$rc" -ne 0 && -z "$RESTORE_CODE" && "$RESTORE_PHASE" != "done" ]]; then
        RESTORE_CODE="aborted"; RESTORE_DETAIL="exit $rc"
    fi
    if [[ -n "$RESTORE_PHASE" ]]; then
        restore_settle
    elif [[ "$rc" -ne 0 && -n "$RESTORE_CODE" ]]; then
        restore_fail_mark
        # хост занят — ничего не начато, никого не трогаем: агент узнаёт сам (следующее обращение, такт
        # уборки), при идущем обновлении — его следующий старт. Замок установки — только после маркера:
        # «установщик свободен» агент увидит, когда маркер уже лежит, и скажет отказ той же сверкой (при
        # чужом замке отпускать нечего). Иначе агент работает и об отказе не знает: перезапуск — новый
        # процесс скажет его из маркера
        if [[ "$RESTORE_CODE" == "busy" ]]; then
            update_unlock
        else
            systemctl try-restart "$AGENT_SERVICE" 2>/dev/null || true
        fi
    fi
    RESTORE_PHASE=""
    restore_result "${RESTORE_CODE:-ok}"
    restore_cleanup
    # своя отметка установщика — прочь: процесс кончился, а его номер позже достался бы другому, и служба хоста считала
    # бы установку идущей
    update_mark_clear
    return "$rc"
}

restore_systemd_ok() {  # 0 — systemd умеет OpenFile= (с 253): им копия и план приходят входу слияния; версия не прочитана — не отказ
    local v
    v="$(systemctl --version 2>/dev/null)" || return 0
    [[ "$v" =~ ^systemd\ ([0-9]{1,5}) ]] || return 0
    (( BASH_REMATCH[1] >= 253 ))
}

cmd_restore_yes() {  # awg-bot restore --yes <копия> — сценарий восстановления (временный юнит службы хоста)
    local awg
    [[ $# -eq 1 ]] || die "usage: awg-bot restore --yes <копия> — только из запуска службы хоста"
    trap restore_exit EXIT
    trap 'exit 143' TERM
    trap 'exit 129' HUP
    restore_take "$1"
    update_lock -n || restore_fail busy "уже идёт обновление, фиксация или откат — ничего не изменилось"
    # задание службы хоста — то же «занято, ничего не тронуто»: словарь маркера не растёт
    jobs_probe "ничего не изменилось" || restore_fail busy "$JOBS_WHY"
    restore_systemd_ok || restore_fail old_os "восстановлению нужен systemd 253 или новее (Debian 13, Ubuntu 24.04) — ничего не изменилось"
    awg="$(prev_data_awg_dir)" || restore_fail awg_dir "каталог конфигов AWG в $CORE_ENV не по форме — ничего не изменилось"
    if [[ -f "$RESTORE_SWAP" ]]; then
        warn "прежнее восстановление не доведено — довожу по его журналу"
        ( RESTORE_CODE=""; RESTORE_WORK=""; restore_settle ) || true
    fi
    restore_names

    log "останавливаю бота и агента…"
    restore_journal_open "$awg"
    RESTORE_PHASE=stopped
    parts_stop
    ! parts_up || restore_fail stop "агент или бот не остановился — ничего не изменилось"
    log "сливаю копию с текущими данными…"
    restore_merge_run
    restore_unpack
    restore_stage "$awg"

    log "останавливаю службу хоста…"
    core_stop
    parts_down
    ! systemctl is-active --quiet "$CORE_SERVICE" 2>/dev/null \
        || restore_fail stop "служба хоста не остановилась — ничего не изменилось, бот и агент подняты"
    restore_swap || restore_fail swap "замена файлов не прошла — вернул прежнее, бот и агент подняты" "$RESTORE_ERR"
    restore_core_start || restore_fail swap "служба хоста не запустилась — вернул прежнее, бот и агент подняты"
    # до подъёма интерфейсов с новыми конфигами: доступа у закрытого устройства копии нет ни секунды
    restore_blocks || restore_fail blocks "запрет закрытым устройствам не встал — вернул прежнее, бот и агент подняты"
    restore_finish
    restore_done_mark
    restore_ifaces "$awg"
    ok "восстановлено из резервной копии"
    parts_start --quiet || true
    parts_check "запущен" || true
}

restore_unit_live() {  # restore_unit_live ЮНИТ — 0: юнит ещё работает (или поднимается, или завершается)
    local st
    st="$(systemctl show -p ActiveState --value "$1" 2>/dev/null)" || st=""
    case "$st" in active|activating|deactivating|reloading) return 0 ;; esac
    return 1
}

cmd_restore_follow() {  # awg-bot restore <файл>: запуск инструментом терминала, затем ход юнита до его выхода и итог
    local unit rc=0 jp got
    unit="$(cli_tool restore "$@")" || rc=$?
    [[ "$rc" -eq 0 ]] || exit "$rc"
    if [[ ! "$unit" =~ ^awg-bot-restore-[0-9a-f]+$ ]]; then
        warn "восстановление запущено, а имя его юнита не разобрано — итог не узнать: journalctl -u 'awg-bot-restore-*' -o cat"
        exit 4
    fi
    log "восстановление идёт юнитом $unit; Ctrl+C прервёт только показ — ход: journalctl -fu $unit"
    # только вывод самого сценария (его потоки stdout и stderr): действия частей идут через runuser, и
    # каждое пишет в журнал юнита пару строк сессии PAM — ход тонул бы в них
    journalctl -f _SYSTEMD_UNIT="$unit.service" _TRANSPORT=stdout -o cat & jp=$!
    trap 'kill "$jp" 2>/dev/null; echo; log "показ прерван — восстановление идёт дальше: journalctl -fu $unit"; exit 4' INT
    while restore_unit_live "$unit"; do sleep 1; done
    sleep 1                                          # хвост журнала — на экран до остановки показа
    kill "$jp" 2>/dev/null || true
    wait "$jp" 2>/dev/null || true
    trap - INT
    got=""
    if [[ -f "$RESTORE_RESULT" ]]; then
        # строка — того же юнита: имя со случайным хвостом, прежний запуск оставил бы своё
        got="$(sed -n "s/^$unit \([a-z_]*\)\$/\1/p" "$RESTORE_RESULT")" || got=""
        got="${got%%$'\n'*}"
    fi
    case "$got" in
        ok) ok "восстановление завершено" ;;
        "") warn "итог восстановления не узнать — проверь: journalctl -u $unit -o cat"; exit 4 ;;
        *) die "восстановление не прошло — причина в журнале выше" ;;
    esac
}

cmd_restore() {
    require_root; require_installed
    is_gateway_role && die "на шлюзе резервных копий нет: настройки шлюза — в резервной копии сервера AWG"
    if [[ "${1:-}" == "--yes" ]]; then
        shift
        cmd_restore_yes "$@"
    elif [[ "$*" == "--settle" ]]; then
        cmd_restore_settle
    else
        cmd_restore_follow "$@"
    fi
}
