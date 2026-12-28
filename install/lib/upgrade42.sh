# upgrade42.sh — часть переноса с 4.2.0 (читается установщиком, сама не запускается): всё до переключения. 4.2.0 при
# этом работает, и ни один её файл не меняется. Снимается со следующим минором, как и вся программа переноса.
#
# u42_prepare: можно ли начинать → резервная копия командой самой 4.2.0 (сервер) → код и окружение 5.0.0 рядом →
# сборка базы и файлов 5.0.0 рядом → сверка → план и вопрос человеку. Отказ, сбой, «нет» и обрыв терминала убирают
# собранное; остаётся только резервная копия (удача убирает и её: возврата после удачи нет). Судит обо всём программа (`python -m awgbot.upgrade42`), здесь — ответы
# системы для неё и слова к её кодам.
#
# В каталоге переноса, рядом с дублем (его состав — шапка upgrade42-prev.sh):
#
#   lock     один перенос на хост
#   facts/   ответы системы: units, listen, resolv, addr
#   stage/   собранное: файлы 5.0.0, их владельцы, отчёт
#   env      путь окружения 5.0.0
#   counts   числа, на которые согласился человек: сборка на остановленной 4.2.0 обязана дать те же

# shellcheck source=install/lib/upgrade42-prev.sh
. "$(dirname "${BASH_SOURCE[0]}")/upgrade42-prev.sh"

U42_STAGE="$U42_DIR/stage"
U42_COPIES="/var/backups"
U42_WAS_PYTHON="/opt/awg-bot/venv/bin/python"     # окружение 4.2.0: первому допуску хватает его
U42_ROLE=""                             # роль установки 4.2.0 и её каталог конфигов AWG — от допуска
U42_AWG=""
U42_ENV=""                              # окружение 5.0.0
U42_COPY=""                             # резервная копия 4.2.0
U42_WARN=()                             # предупреждения допуска: «код имена»

# ── программа переноса и слова к её ответам ───────────────────────────────────

u42_facts() {  # ответы системы — файлами, без разбора; не ответила — файла нет, и допуск это видит
    local at="$U42_DIR/facts"
    U42_WHY="не записан каталог $at"
    rm -rf "$at" && mkdir "$at" || return 1
    systemctl show -p Id,Names,LoadState,ActiveState,UnitFileState,FragmentPath,MainPID -- awg-bot.service \
        dnsmasq.service awg-link-gw.service awg-bot-fw-rollback.timer > "$at/units" || rm -f "$at/units"
    ss -H -lntup 'sport = :53' > "$at/listen" || rm -f "$at/listen"
    ip -4 -o addr show > "$at/addr" || rm -f "$at/addr"
    # за заглушкой systemd-resolved — серверы, у которых спрашивает она
    if [[ ! -e /etc/resolv.conf ]]; then : > "$at/resolv"
    elif ! cat /etc/resolv.conf > "$at/resolv"; then rm -f "$at/resolv"
    elif grep -qE '^[[:space:]]*nameserver[[:space:]]+127\.0\.0\.5[34]([[:space:]]|$)' "$at/resolv" \
            && [[ -e /run/systemd/resolve/resolv.conf ]]; then
        cat /run/systemd/resolve/resolv.conf >> "$at/resolv" || rm -f "$at/resolv"
    fi
    U42_WHY=""
}

u42_program() {  # u42_program PYTHON КАТАЛОГ_КОДА СЛОВО… — 0: да; 1 — нет, слова в U42_WHY
    local out line rc=0 code="" hidden=0 more=0
    local -a what=()
    if [[ "$3" == "inspect" ]]; then U42_WARN=(); fi
    out="$(cd "$2" && "$1" -B -m awgbot.upgrade42 "${@:3}" 2>"$U42_DIR/err")" || rc=$?
    while IFS= read -r line; do
        case "$line" in
            ROLE=*)    U42_ROLE="${line#*=}" ;;
            AWG_DIR=*) U42_AWG="${line#*=}" ;;
            WARN=*)    U42_WARN+=("${line#*=}") ;;
            REFUSE=*)  code="${line#*=}" ;;
            WHAT=*)    what+=("${line#*=}") ;;
            HIDDEN=*)  hidden="${line#*=}" ;;
            MORE=*)    more="${line#*=}" ;;
        esac
    done <<< "$out"
    if [[ "$rc" -eq 0 ]]; then U42_WHY=""; return 0; fi
    if [[ "$rc" -ne 3 || -z "$code" ]]; then
        # последняя строка ошибки: вид и место в коде, значений в ней нет
        U42_WHY="программа переноса не отработала (код $rc): $(tail -n 1 "$U42_DIR/err" 2>/dev/null || true)"
        return 1
    fi
    U42_WHY="$(_u42_words "$code" "$hidden" ${what[@]+"${what[@]}"})"
    if [[ "$more" != "0" ]]; then U42_WHY+=$'\n'"Это первая причина, всего их $((more + 1))"; fi
    return 1
}

_u42_slots() {  # номера шлюзов из имён ключей: «gw_join_3» → «3»
    local one out=""
    for one in "$@"; do
        if [[ "$one" =~ _([0-9]+)$ ]]; then out="${out:+$out, }${BASH_REMATCH[1]}"; fi
    done
    printf '%s' "${out:+ (слот $out)}"
}

_u42_words() {  # _u42_words КОД СКРЫТО ИМЯ… — отказ словами: что мешает и что сделать
    local code="$1" hidden="$2" first="${3:-}" all="" one slots hint=""
    shift 2
    for one in "$@"; do
        case "$one" in
            device:*) one="устройство ${one#*:}" ;;
            slot:*)   one="слот ${one#*:}" ;;
            link:*)   one="линк ${one#*:}"; hint=$'\n'"Имя линка шлюза в 5.0.0 начинается с awglink" ;;
            peer:*)   one="пир ${one#*:}"; hint=$'\n'"Пиру нужен один адрес /32 из подсети интерфейса, не занятый устройством: исправьте AllowedIPs или удалите пир" ;;
        esac
        all="${all:+$all, }$one"
    done
    if [[ "$hidden" != "0" ]]; then all="$all (ещё $hidden)"; fi
    slots="$(_u42_slots "$@")"
    case "$code" in
        version)  printf '%s' "перенос на 5.0.0 идёт только с v4.2.0, а здесь — ${all:-?}: сначала обновитесь до v4.2.0 («⬆️ Обновления» в боте или sudo awg-bot update)" ;;
        role)     printf '%s' "роль установки не прочитана — исправьте ключ role в /etc/awg-bot/conf/app.yaml (пусто — сервер, gateway — шлюз) и повторите" ;;
        moving)   printf '%s' "пользователи сейчас у второго сервера — дождитесь обратного переезда, удалите резерв и повторите" ;;
        pair)     printf '%s' "настроен резерв — удалите его в боте («🛟 Резерв» → «🗑 Удалить резерв») и повторите" ;;
        fw_trial) printf '%s' "идёт проверка входа файервола — подтвердите или отмените её в боте и повторите" ;;
        update)   printf '%s' "идёт обновление ($all) — дождитесь его итога и повторите" ;;
        restore)
            if [[ "$first" == "running" ]]; then
                printf '%s' "идёт восстановление из резервной копии — дождитесь его конца и повторите"
            else
                printf '%s' "восстановление из резервной копии не доведено (осталось: $all) — повторите восстановление в боте, затем перенос"
            fi ;;
        join)     printf '%s' "идёт подключение шлюза$slots — доведите или отмените его и повторите" ;;
        rekey)    printf '%s' "идёт смена ключей линка$slots — дождитесь её конца и повторите" ;;
        generation) printf '%s' "идёт переезд профилей на новое поколение AmneziaWG — завершите или отмените его и повторите" ;;
        uplink)   printf '%s' "идёт смена аплинка шлюза — дождитесь её итога (до минуты) и повторите" ;;
        cfgtxn)   printf '%s' "шлюз применяет настройки сервера — повторите через минуту" ;;
        phrase)   printf '%s' "не задана ключевая фраза резервных копий — задайте её в боте («💾 Бэкапы» → «🔐 Шифрование») и повторите" ;;
        space)    printf '%s' "мало места, не хватает мегабайт: $all — освободите и повторите" ;;
        unknown)  printf '%s' "в базе или настройках есть данные, которых программа переноса не знает: $all — напишите разработчику" ;;
        conf)     printf '%s' "настройки или файлы не годятся для 5.0.0: $all — исправьте настройку, незнакомый файл уберите и повторите" ;;
        bot)      printf '%s' "нет годного токена бота или номера администратора: $all — исправьте и повторите" ;;
        table)    printf '%s' "номер таблицы маршрутов $all в 5.0.0 занять нельзя — смените routing.table в /etc/awg-bot/conf/app.yaml и повторите" ;;
        iface)    printf '%s' "не сходится с настройками или базой: $all — исправьте и повторите$hint" ;;
        omv)      printf '%s' "службой dnsmasq пользуется не только шлюз ($all), перенос чужого не трогает — уберите это сами и повторите" ;;
        dns_busy) printf '%s' "порт 53 занят (адрес и процесс): $all — освободите его и повторите" ;;
        recovery)
            if [[ "$first" == "started" ]]; then
                printf '%s' "прежнего бота запустили снова посреди переноса — не запускайте его и повторите"
                return 0
            fi
            printf '%s' "прежняя версия работает не полностью ($all) — восстановите её и повторите: иначе при сбое переноса вернуться будет не к чему" ;;
        read)     printf '%s' "не читается: $all — исправьте и повторите" ;;
        move)     printf '%s' "новая установка не собралась: $all — напишите разработчику" ;;
        verify)   printf '%s' "собранное не сошлось с прежней установкой: $all — напишите разработчику" ;;
        *)        printf '%s' "перенос отказал по причине «$code»: $all" ;;
    esac
}

# ── шаги ──────────────────────────────────────────────────────────────────────

_u42_unclean() {  # 0 — перенос удался, а уборка после него не кончена
    [[ -e "$U42_DIR/COMMIT" && ( -e "$U42_DIR/armed" || -e "$U42_PREV" ) ]]
}

_u42_done() {
    printf '\n'
    cat "$U42_DIR/report.txt"
    log "перенос завершён; отчёт — $U42_DIR/report.txt"
}

_u42_settle() {  # что осталось от прошлой попытки; вернуть прежнюю версию надо раньше любого нового шага
    case "$(systemctl is-active awg-u42-switch.service 2>/dev/null || true)" in
        active|activating|deactivating) die "перенос уже идёт: journalctl -fu awg-u42-switch" ;;
    esac
    if _u42_unclean && U42_ROLE="$(install_role)"; then
        log "перенос удался, но уборка после него оборвалась — довожу"
        _u42_after
        _u42_done
        exit 0
    fi
    [[ ! -e "$U42_DIR/COMMIT" ]] \
        || die "прошлый перенос отмечен удачным, а стоит прежняя версия — уберите каталог $U42_DIR и повторите"
    if [[ -e "$U42_DIR/armed" ]]; then
        log "прошлая попытка переноса оборвалась — возвращаю прежнюю версию"
        systemctl start awg-u42-back.service || true
        [[ ! -e "$U42_DIR/armed" ]] \
            || die "прежняя версия не возвращена — причина и что делать: $U42_DIR/report.txt"
        die "прошлая попытка переноса возвращена, стоит v4.2.0 — запустите установщик ещё раз"
    fi
    # дубль прошлой попытки не нужен, только когда прежняя версия и правда работает
    if [[ -e "$U42_PREV" || -e "$U42_DIR/prev.part" ]] && systemctl is-active --quiet awg-bot.service; then
        u42_prev_drop || die "не убран дубль прошлой попытки в $U42_DIR — в нём ключи, удалите его и повторите"
    fi
}

u42_undo() {  # собранное рядом — прочь; резервная копия остаётся
    local env=""
    env="$(cat "$U42_DIR/env" 2>/dev/null)" || env=""
    # путь — из файла: убрать можно только окружение этой установки, и не то, на котором она работает
    if [[ -n "$env" ]] && venv_path_ok "$env" \
            && [[ "$(readlink -f "$env")" != "$(readlink -f "$INSTALL_DIR/venv")" ]]; then
        rm -rf "$env"
    fi
    rm -rf "$U42_CODE" "$U42_STAGE" "$U42_DIR/facts" "$U42_DIR/err" "$U42_DIR/env" "$U42_DIR/counts"
}

u42_copy() {  # резервная копия — командой самой 4.2.0: на случай, если дубль не вернётся; после удачи убирается
    local dir="$DATA_DIR/backups" was now out
    local -a new=()
    was="$(_u42_copies "$dir")"
    if ! out="$("$SELF_LINK" backup 2>&1 </dev/null)"; then
        out="${out##*$'\n'}"
        U42_WHY="прежняя версия не сняла резервную копию: $(sed $'s/\033\\[[0-9;]*m//g; s/^\\[awg-bot[^]]*\\] *//' <<< "$out")"
        return 1
    fi
    now="$(_u42_copies "$dir")"
    mapfile -t new < <(LC_ALL=C comm -13 <(printf '%s\n' "$was") <(printf '%s\n' "$now"))
    if [[ "${#new[@]}" -ne 1 || ! -s "$dir/${new[0]:-}" ]]; then
        U42_WHY="резервную копию прежней версии не узнать: новых файлов в $dir — ${#new[@]}, а нужен один непустой"
        return 1
    fi
    U42_COPY="$U42_COPIES/awg-bot-4.2-$(date +%Y%m%d-%H%M%S).tgz.enc"
    if ! { mkdir -p "$U42_COPIES" && install -m 0600 "$dir/${new[0]}" "$U42_COPY" && sync; }; then
        rm -f "$U42_COPY"
        U42_WHY="резервная копия не записана в $U42_COPIES"
        return 1
    fi
}

_u42_copies() {  # имена копий в каталоге, по строке
    local f
    for f in "$1"/awg-bot-backup-main-*.tgz.enc; do
        if [[ -f "$f" ]]; then printf '%s\n' "${f##*/}"; fi
    done | LC_ALL=C sort
}

u42_code() {  # код 5.0.0 — рядом с работающим: /tmp до конца переноса может и не дожить
    U42_WHY="код 5.0.0 не записан в $U42_CODE"
    rm -rf "$U42_CODE" || return 1
    mkdir "$U42_CODE" && cp -a "$SELF_DIR/." "$U42_CODE/" && chown -R root:root "$U42_CODE" \
        && chmod 0755 "$U42_CODE" || return 1
    U42_WHY=""
}

u42_packages() {  # что 5.0.0 нужно от системы — сейчас, а не при остановленной 4.2.0; отказ — сразу словами
    ensure_python
    ensure_venv_ready
    ensure_resolver_sets
    ensure_fw_tools "$U42_ROLE"
    ensure_time_sync                    # прежняя версия за часами не следила; 4.2.0 ещё работает — ждать не страшно
    command -v dnsmasq >/dev/null 2>&1 && return 0
    log "ставлю dnsmasq-base (резолвер)…"
    apt-get update -q -o DPkg::Lock::Timeout=120 >/dev/null || true
    DEBIAN_FRONTEND=noninteractive apt-get install -y -q -o DPkg::Lock::Timeout=120 dnsmasq-base >/dev/null \
        || die "пакет dnsmasq-base не установился — поставьте его (sudo apt-get install dnsmasq-base) и повторите"
}

u42_env() {  # окружение 5.0.0 — сразу по конечному пути: перенести собранное нельзя, в нём записан его каталог
    U42_ENV="$INSTALL_DIR/.venvs/$(date +%Y%m%d-%H%M%S)-$$"
    U42_WHY="окружение Python для 5.0.0 не собралось — проверьте доступ к PyPI и повторите"
    # путь — на диск раньше каталога: убитый перенос оставил бы окружение, о котором никто не знает
    printf '%s\n' "$U42_ENV" > "$U42_DIR/env" || return 1
    # читать его будут агент и бот, не root; библиотеки — по перечню поставки 5.0.0, той же сборкой,
    # что у обновления (окружения 4.2.0 без отметки перечня она не копирует)
    local um rc=0; um="$(umask)"
    umask 022
    venv_build_next "$U42_CODE" "$U42_ENV" || rc=1
    umask "$um"
    if [[ "$rc" -ne 0 ]]; then
        [[ "$VENV_WHY" != hash ]] || U42_WHY="файл библиотеки не сошёлся с перечнем выпуска — окружение Python для 5.0.0 не собрано"
        return 1
    fi
    # байт-код 5.0.0 — её интерпретатором и под путь установки: код переезжает туда переименованием
    code_bytecode "$U42_CODE" "$U42_ENV/bin/python"
    U42_WHY=""
}

u42_build() {  # собрать 5.0.0 рядом и сверить с 4.2.0
    u42_program "$U42_ENV/bin/python" "$U42_CODE" move --out "$U42_STAGE" \
        && u42_program "$U42_ENV/bin/python" "$U42_CODE" verify --out "$U42_STAGE"
}

# ── план и вопрос ─────────────────────────────────────────────────────────────

u42_plan() {  # что человек видит до вопроса: отчёт сборки, предупреждения, что сменится на хосте и что прервётся
    local one names
    printf '\n'
    cat "$U42_STAGE/report.txt" || return 1
    for one in ${U42_WARN[@]+"${U42_WARN[@]}"}; do
        names="${one#* }"
        case "$one" in
            slot_update\ *) printf '  шлюз %s не закончил обновление — дождитесь его, иначе метки обновления на нём придётся убирать вручную\n' "${names// /, }" ;;
            drop_in\ *)     printf '  к юниту awg-link-gw.service есть дополнения: %s — их настройки программа не читает, проверьте их после переноса\n' "${names// /, }" ;;
            ssh_closed*)    ;;                    # сказано отчётом
            *)              printf '  %s\n' "$one" ;;
        esac
    done
    printf '\nЧто изменится на хосте\n'
    if [[ "$U42_ROLE" == "gateway" ]]; then
        printf '  %s\n' "бот шлюза убирается" "списки и DNS шлюза ведёт своя служба awg-gw-dns, а не общая dnsmasq"
    else
        printf '  %s\n' "резолвер пользователей — своя служба awgbot-dns, а не общая dnsmasq" \
            "правила защиты загружает своя служба awg-bot-guard; nftables.service снимается с автозагрузки — ваши правила из /etc/nftables.conf после перезагрузки сами не загрузятся" \
            "комментарии в конфигах AWG не сохраняются"
    fi
    printf '  %s\n' "остатки резерва, если они есть, убираются"
    printf '\nЧто прервётся\n'
    if [[ "$U42_ROLE" == "gateway" ]]; then
        printf '  %s\n' "РФ-доступ через этот шлюз — на время переключения"
    else
        printf '  %s\n' "бот не отвечает до конца переключения" "DNS и РФ-доступ у пользователей — ненадолго; VPN и открытые сессии SSH не рвутся"
    fi
    printf '\nНе удастся — прежняя версия вернётся сама\n'
    if [[ -n "$U42_COPY" ]]; then printf 'Резервная копия v4.2.0, до удачного конца: %s\n' "$U42_COPY"; fi
    printf 'Удастся — вернуться на прежнюю версию будет нельзя: её копии убираются\n'
    printf '\n'
}

_u42_no() { die "$U42_WHY"$'\n'"Перенос не начат, прежняя версия не изменена"; }

u42_prepare() {  # 0 — человек согласился, собранное лежит рядом; «нет» и отказ — выход
    local new
    require_root
    tty_here || die "перенос спрашивает согласие — запустите установщик в терминале"
    ( umask 077; mkdir -p "$U42_DIR" ) || die "не записан каталог $U42_DIR"
    exec 8>"$U42_DIR/lock"
    flock -n 8 || die "перенос уже запущен в другом окне"
    _u42_settle
    u42_undo || die "не убрано собранное прошлой попыткой — $U42_CODE, $U42_STAGE"
    trap u42_undo EXIT                  # любой выход отсюда — отказ, «нет», сбой, закрытый терминал
    log "проверяю, можно ли перенести эту установку на 5.0.0…"
    u42_facts || _u42_no
    u42_program "$U42_WAS_PYTHON" "$SELF_DIR" inspect --facts "$U42_DIR/facts" || _u42_no
    if [[ "$U42_ROLE" == "server" ]]; then
        log "снимаю резервную копию прежней версии…"
        u42_copy || _u42_no
    fi
    log "готовлю код и окружение 5.0.0 рядом с работающими…"
    u42_code || _u42_no
    u42_packages
    u42_env || _u42_no
    log "собираю новую базу и настройки рядом и сверяю с прежними…"
    u42_build || _u42_no
    u42_plan || die "отчёт сборки не прочитан — $U42_STAGE/report.txt"
    new="$(sed -nE 's/^__version__ *= *"([^"]+)".*/\1/p' "$U42_CODE/awgbot/__version__.py")"
    if ! confirm "Переключить на v$new?" n; then
        log "отмена — прежняя версия не изменена"
        exit 0
    fi
    install -m 0600 "$U42_STAGE/counts" "$U42_DIR/counts" || die "не записан $U42_DIR/counts"
    trap - EXIT
}
