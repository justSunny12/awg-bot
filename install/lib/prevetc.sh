# install/lib/prevetc.sh — часть awg-bot.sh: файлы настроек хоста, которыми
# владеет продукт, в снимке данных и при возврате на прежнюю версию.
#
# Не запускается сам: awg-bot.sh читает его при разборе вслед за prevhost.sh;
# зовут его снимок и возврат (prev_data_copy, prev_data_take, prev_data_verify,
# prev_data_stage и prev_data_put в rollback.sh).
#
# Продукт пишет настройки не только в свой каталог и в конфиги AWG: адрес
# прослушивания резолвера пользователей, его службу, резолвер администратора,
# пересылку пакетов ядра, таблицу файервола. Новая версия их меняет (переезд на
# второй интерфейс переписывает адрес резолвера), и возврат базы и конфигов без
# них оставлял хост в смеси: резолвер слушал адрес снятого интерфейса и не
# стартовал — пользователи без DNS. Поэтому файлы из перечня (prev_host_files)
# снимок берёт вместе с базой (sha256, расчёт места, проверка), а возврат кладёт
# их рядом, потом заменяет, лишнее по тем же шаблонам убирает — чужие файлы в тех
# же каталогах не трогаются. Службы, чьи настройки вернулись другими,
# перезапускаются до старта бота прежней версии (prev_host_apply): резолвер
# пользователей, резолвер администратора, параметры ядра применяются заново.
# Таблицу файервола прежняя версия сверяет с файлом на старте сама (v4.2.0:
# сверка доступа SSH на старте, runtime/main/client.py → nftguard.reconcile —
# желаемый текст против файла, расходится — применяет); что она вернулась
# другой (а с ней — список адресов SSH-доступа), возврат говорит строкой.
#
# Шлюз: каталог обвязки ($GW_ETC_DIR — итог прогона, метка выпуска, локальные
# настройки файервола) и файл юнита обвязки. Параметры обвязки — строки
# Environment= её юнита, их пишет служба хоста: без юнита выпуск, сменивший вид
# этих строк, оставил бы после возврата прежний скрипт над строками нового вида, а
# шлюз, у которого обвязку сняли после снимка, вернулся бы с базой «подключён» и
# без юнита. Вернулись другими и обвязка по снимку работала — она перевыставляется
# (если возврат конфига линка её уже не запустил). firewall.env — единственное
# место, где шлюз хранит свой список SSH-доступа: вернулся другим — строка, как о
# таблице файервола сервера. Порт SSH в нём — не наш: его задаёт тот, кто ведёт
# sshd (под OMV — OMV), и вернувшийся файл получает порт по факту до запуска
# обвязки (ph_gw_ssh_port). Раздел юнита в снимке пуст, а юнит на месте — обвязку
# подключили после снимка: её снимает целиком скрипт обвязки (iface_units_drop_extra
# в previfaces.sh). Оверрайд аплинка, sysctl и настройки сети обвязки не берутся:
# их целиком пишет каждый прогон скрипта.
#
# В meta снимка: «HOST=<ключ> <1|0>» на каждую строку перечня (0 — каталог
# целиком, которого на момент снимка не было). Снимок без строк HOST=
# возвращается как прежде: файлы настроек хоста не трогаются.

# Перечень — строкой на запись: «КЛЮЧ КАТАЛОГ ШАБЛОН…», ШАБЛОН «-» — каталог
# целиком (с подкаталогами). Ключ — имя раздела в снимке (host/<ключ>) и в meta.
# Роль добавляется своими строками.
prev_host_files() {
    if is_gateway_role; then
        # каталог обвязки шлюза целиком (routing-gw-setup.sh), с локальными настройками файервола (core: fw/gw/local)
        printf '%s\n' "awg-gw $GW_ETC_DIR -"
        # юнит обвязки: её параметры — его строки Environment= (core: gw/host)
        printf '%s\n' "gw-unit ${UNIT_PATH%/*} awg-link-gw.service"
        return 0
    fi
    # свой экземпляр резолвера пользователей целиком: главный файл, адреса пользователей и перехвата
    # (awg-resolver-setup.sh), списки доменов (core: route/lists)
    printf '%s\n' "users-dns $USERS_DNS_DIR -"
    # его юнит (awg-resolver-setup.sh)
    printf '%s\n' "users-dns-unit ${USERS_DNS_UNIT%/*} ${USERS_DNS_UNIT##*/}"
    # резолвер администратора: конфиг и записи (awg-admin-dns-setup.sh, core: dns/records)
    printf '%s\n' "admin-dns $ADMIN_DNS_DIR -"
    # пересылка пакетов (awg-server-init.sh)
    printf '%s\n' "sysctl $SYSCTL_D_DIR *awg*"
    # таблица файервола хоста (core: fw/host/guard)
    printf '%s\n' "nft $NFT_D_DIR awg-bot-guard.nft"
}

PH_SERVICE_USERS="${USERS_DNS_UNIT##*/}"            # резолвер пользователей — свой экземпляр
PH_SERVICE_ADMIN="awgbot-admin-dns.service"         # резолвер администратора
PH_STAGES=""                                         # каталоги «рядом» этого возврата, по строке
PH_CHANGED=" "                                       # ключи, чьи файлы вернулись другими
PH_GW_FW=0                                           # 1 — локальные настройки файервола шлюза вернулись другими
PH_GW_UNIT="awg-link-gw.service"                     # юнит обвязки шлюза (раздел gw-unit)

# Перечень (и список файлов) там, где цикл может выйти раньше конца, читается
# целиком до разбора, а не процесс-подстановкой: писатель, чей читатель уже ушёл,
# пишет в закрытый канал, а в юнитах systemd сигнал обрыва канала игнорируется —
# и bash печатает в журнал «printf: write error: Broken pipe» (так было у возврата
# из запуска юнита бота). Пустой перечень в цикл не идёт: «<<<» дал бы пустую строку.
ph_entry() {  # ph_entry КЛЮЧ → строка перечня этой роли; 1 — ключа в перечне нет
    local line list
    list="$(prev_host_files)"
    [[ -n "$list" ]] || return 1
    while IFS= read -r line; do
        if [[ "${line%% *}" == "$1" ]]; then printf '%s' "$line"; return 0; fi
    done <<< "$list"
    return 1
}

ph_files() {  # ph_files КАТАЛОГ ШАБЛОН… — файлы каталога по шаблонам, по строке (без повторов)
    local dir="$1" pat f
    shift
    for pat in "$@"; do
        for f in "$dir"/$pat; do
            if [[ -f "$f" || -L "$f" ]]; then printf '%s\n' "$f"; fi
        done
    done | LC_ALL=C sort -u
}

ph_sums() {  # ph_sums КАТАЛОГ [ШАБЛОН…] — «путь sha256» по строке: файлы по шаблонам или каталог целиком (без шаблонов)
    local dir="$1" f
    shift
    if [[ $# -eq 0 ]]; then
        [[ -d "$dir" ]] || return 0
        ( cd "$dir" && find . \( -type f -o -type l \) | LC_ALL=C sort | while IFS= read -r f; do
              printf '%s %s\n' "$f" "$(sha256sum < "$f" 2>/dev/null | awk '{print $1}')"
          done )
        return 0
    fi
    ph_files "$dir" "$@" | while IFS= read -r f; do
        printf '%s %s\n' "$(basename "$f")" "$(sha256sum < "$f" 2>/dev/null | awk '{print $1}')"
    done
}

# Шаблоны перечня — в массив через read -a: подстановка путей при этом не идёт
# (голое $шаблоны раскрыло бы «*awg*» по текущему каталогу), а в ph_files шаблон
# раскрывается уже внутри своего каталога.
# ── снимок ───────────────────────────────────────────────────────────────────
prev_host_du() {  # «КБ путь» по строке: сколько места займут файлы перечня
    local key dir rest f
    local -a pa
    while read -r key dir rest; do
        read -r -a pa <<< "$rest"
        if [[ "$rest" == "-" ]]; then
            if [[ -d "$dir" ]]; then du -sk "$dir" 2>/dev/null || true; fi
        else
            ph_files "$dir" "${pa[@]}" | while IFS= read -r f; do du -sk "$f" 2>/dev/null || true; done
        fi
    done < <(prev_host_files)
}

prev_host_copy() {  # файлы перечня → $PREV_DATA/host/<ключ>, строки HOST= для meta → stdout; 1 — не легли
    local key dir rest f list files
    local -a pa
    mkdir -p "$PREV_DATA/host" || return 1
    list="$(prev_host_files)"
    [[ -n "$list" ]] || return 0
    while read -r key dir rest; do
        read -r -a pa <<< "$rest"
        if [[ "$rest" == "-" ]]; then
            # каталог — копией самого каталога: его режим вернётся вместе с содержимым
            if [[ -d "$dir" ]]; then
                cp -a "$dir" "$PREV_DATA/host/$key" || return 1
                printf 'HOST=%s 1\n' "$key"
            else
                printf 'HOST=%s 0\n' "$key"
            fi
            continue
        fi
        mkdir -p "$PREV_DATA/host/$key" || return 1
        files="$(ph_files "$dir" "${pa[@]}")"
        if [[ -n "$files" ]]; then
            while IFS= read -r f; do
                cp -a "$f" "$PREV_DATA/host/$key/" || return 1
            done <<< "$files"
        fi
        printf 'HOST=%s 1\n' "$key"
    done <<< "$list"
    return 0
}

prev_host_verify() {  # 0 — разделы, названные в meta, на месте; 1 — нет, PD_BAD — какой
    local line key had
    while IFS= read -r line; do
        case "$line" in HOST=*) ;; *) continue ;; esac
        line="${line#HOST=}"; key="${line%% *}"; had="${line#* }"
        if [[ "$had" == "1" && ! -d "$PREV_DATA/host/$key" ]]; then PD_BAD="host/$key"; return 1; fi
    done < "$PREV_DATA/meta"
    return 0
}

# ── возврат ──────────────────────────────────────────────────────────────────
ph_snapped() {  # «КЛЮЧ БЫЛ КАТАЛОГ ШАБЛОН…» по строке — разделы meta, которые знает перечень этой роли
    local line key had entry
    [[ -f "$PREV_DATA/meta" ]] || return 0
    while IFS= read -r line; do
        case "$line" in HOST=*) ;; *) continue ;; esac
        line="${line#HOST=}"; key="${line%% *}"; had="${line#* }"
        # meta sha256 не покрывает: ключ — только из перечня кода, каталог — из него же
        [[ "$key" =~ ^[a-z][a-z-]{0,31}$ && "$had" =~ ^[01]$ ]] || continue
        entry="$(ph_entry "$key")" || continue
        printf '%s %s %s\n' "$key" "$had" "${entry#* }"
    done < "$PREV_DATA/meta"
}

# Имена «рядом» — без номера процесса: под замком установки проход один, и остаток оборванного
# прохода убирают по тем же именам следующая раскладка и снятие снимка (prev_host_stages_gone)
ph_stage_of() {  # ph_stage_of КАТАЛОГ ШАБЛОНЫ → где лежит «рядом» этого раздела
    if [[ "$2" == "-" ]]; then
        printf '%s/.%s.prev-data-in' "$(dirname "$1")" "$(basename "$1")"
    else
        # скрытый каталог внутри: службы читают из этих каталогов только файлы по маске
        printf '%s/.awg-bot-prev-data-in' "$1"
    fi
}
ph_old_of() { printf '%s/.%s.prev-data-out' "$(dirname "$1")" "$(basename "$1")"; }   # куда уходит нынешний каталог целиком
ph_old_back() {  # ph_old_back КАТАЛОГ — остаток оборванной замены каталога целиком: каталога нет — на место, иначе прочь
    # Обрыв между двумя переименованиями оставляет каталог только под именем «.prev-data-out» —
    # это единственная копия нынешнего; лишний он, только когда на месте уже лежит другой
    local old; old="$(ph_old_of "$1")"
    [[ -d "$old" ]] || return 0
    if [[ ! -e "$1" && ! -L "$1" ]]; then
        mv "$old" "$1" || return 0
    else
        rm -rf "$old"
    fi
}

prev_host_stages_gone() {  # каталоги «рядом» всех разделов перечня этой роли — прочь, разложены они или нет
    local key dir rest list
    PH_STAGES=""
    list="$(prev_host_files)"
    [[ -n "$list" ]] || return 0
    while read -r key dir rest; do
        rm -rf "$(ph_stage_of "$dir" "$rest")"
        if [[ "$rest" == "-" ]]; then ph_old_back "$dir"; fi
    done <<< "$list"
    return 0
}

prev_host_unstage() {  # каталоги «рядом» — прочь
    local d
    while IFS= read -r d; do
        if [[ -n "$d" ]]; then rm -rf "$d"; fi
    done <<< "$PH_STAGES"
    PH_STAGES=""
}

prev_host_stage() {  # файлы снимка — рядом с местом; 1 — не легли (нынешнее не тронуто, каталоги «рядом» убирает prev_host_unstage)
    local key had dir rest stage list
    PH_STAGES=""; PH_CHANGED=" "
    list="$(ph_snapped)"
    [[ -n "$list" ]] || return 0
    while read -r key had dir rest; do
        stage="$(ph_stage_of "$dir" "$rest")"
        # Остаток оборванного прохода — прочь до любого решения: имя постоянное, и стадию раздела,
        # по которому класть нечего, prev_host_put иначе взял бы за свою и положил на место
        rm -rf "$stage"
        if [[ "$rest" == "-" ]]; then
            [[ "$had" == "1" ]] || continue
            PH_STAGES="$PH_STAGES$stage"$'\n'
            mkdir -p "$(dirname "$dir")" && cp -a "$PREV_DATA/host/$key" "$stage" || return 1
            continue
        fi
        [[ -n "$(ls -A "$PREV_DATA/host/$key" 2>/dev/null)" ]] || continue     # в снимке файлов нет — класть нечего
        PH_STAGES="$PH_STAGES$stage"$'\n'
        mkdir -p "$dir" && mkdir -m 700 "$stage" && cp -a "$PREV_DATA/host/$key"/. "$stage"/ || return 1
    done <<< "$list"
    return 0
}

prev_host_put() {  # нынешние файлы перечня → снимковые (лишнее прочь); PH_CHANGED — ключи, что сменились; 1 — легло не всё
    local key had dir rest stage f rc=0 was old
    local -a pa
    ph_changed_journal
    while read -r key had dir rest; do
        read -r -a pa <<< "$rest"
        stage="$(ph_stage_of "$dir" "$rest")"
        if [[ "$rest" == "-" ]]; then
            ph_old_back "$dir"
            if [[ "$had" != "1" && ! -d "$dir" ]]; then continue; fi       # не было и нет
            if [[ "$had" == "1" && -d "$dir" && "$(ph_sums "$dir")" == "$(ph_sums "$stage")" ]]; then
                rm -rf "$stage"; continue                                   # тот же
            fi
            ph_changed_add "$key"
            if [[ "$had" == "1" ]]; then
                old="$(ph_old_of "$dir")"
                rm -rf "$old"
                if [[ -d "$dir" ]] && ! mv "$dir" "$old"; then rm -rf "$stage"; rc=1; continue; fi
                mv "$stage" "$dir" || rc=1
                rm -rf "$old"
            else
                rm -rf "$dir"                          # на момент снимка каталога не было
            fi
            continue
        fi
        if [[ -d "$stage" ]]; then was="$(ph_sums "$stage" "${pa[@]}")"; else was=""; fi
        if [[ "$(ph_sums "$dir" "${pa[@]}")" == "$was" ]]; then rm -rf "$stage"; continue; fi
        ph_changed_add "$key"
        while IFS= read -r f; do rm -f "$f"; done < <(ph_files "$dir" "${pa[@]}")
        if [[ -d "$stage" ]]; then
            for f in "$stage"/* "$stage"/.[!.]*; do
                if [[ -e "$f" || -L "$f" ]]; then mv -f "$f" "$dir/" || rc=1; fi
            done
            rm -rf "$stage"
        fi
    done < <(ph_snapped)
    PH_STAGES=""
    # здесь, а не рядом с перевыставлением: обвязку может запустить уже возврат конфига линка (iface_units_settle)
    ph_gw_ssh_port
    return "$rc"
}

ph_gw_ssh_port() {  # после замены файлов: порт SSH в вернувшемся firewall.env шлюза — по факту; не узнан — предупреждение
    # Порт сменили после обновления: в файле на момент снимка он прежний, и обвязка встала бы
    # по нему — вход с сервера по линку закрыт, а при фильтре снаружи настоящий порт открыт
    # всем — до первой сверки прежней версии. Свой файл правится, sshd_config — нет: порт его.
    # Только вернувшийся из снимка каталог: нетронутый — нынешний, его ведёт нынешняя версия
    is_gateway_role || return 0
    ph_changed awg-gw || return 0
    local f="$GW_ETC_DIR/firewall.env" want ports fact all="" p tmp
    # нет файла или строки порта — нечего сверять: файл не заводится
    [[ -f "$f" && ! -L "$f" ]] || return 0
    grep -q '^SSH_PORT=' "$f" || return 0
    # порт — так, как его возьмёт скрипт обвязки (routing-gw-setup.sh, fw_env): последняя
    # строка ключа без обрамляющих кавычек; не число до 5 цифр — 22
    want="$(sed -n 's/^SSH_PORT=//p' "$f" | tail -n 1 | sed -e 's/^"\(.*\)"$/\1/' -e "s/^'\\(.*\\)'\$/\\1/")" || want=""
    [[ "$want" =~ ^[0-9]{1,5}$ ]] || want=22
    if ! ports="$(sshd_ports_fact)"; then
        # sshd не запущен вовсе (под OMV выключенная служба SSH — штатный вид): сверять не с чем,
        # и входа, который закрыл бы прежний порт, нет — строка журнала, не предупреждение
        if ! systemctl is-active --quiet ssh.service 2>/dev/null && ! systemctl is-active --quiet ssh.socket 2>/dev/null; then
            log "sshd не запущен — порт SSH в настройках шлюза не сверялся"
            return 0
        fi
        warn "порт sshd по факту не узнан — в возвращённых настройках файервола шлюза остался порт $want: если sshd слушает другой, до первой сверки прежней версией вход по линку закрыт, а фильтр SSH снаружи, если включён, стоит не на том порту ($f)"
        return 0
    fi
    # без конвейеров в grep -q: под pipefail ранний выход роняет писателя
    if grep -qx "$want" <<< "$ports"; then return 0; fi
    # Портов несколько — пишется наименьший, а строка называет все, как на сервере (prev_data_sshd_port)
    fact="${ports%%$'\n'*}"
    while IFS= read -r p; do
        if [[ -n "$p" ]]; then all="${all:+$all, }$p"; fi
    done <<< "$ports"
    # Меняются только строки ключа (у повторов скрипт берёт последнюю — переписаны все), прочие
    # байт в байт; копия рядом заводится cp -p — режим и владелец файла остаются, замена — одним mv
    tmp="$(dirname "$f")/.firewall.env.port-fact"
    if cp -p "$f" "$tmp" 2>/dev/null && sed "s/^SSH_PORT=.*/SSH_PORT=\"$fact\"/" "$f" > "$tmp" && mv -f "$tmp" "$f"; then
        # не «сменили после обновления»: файл мог разойтись с sshd и до снимка
        if [[ "$all" == "$fact" ]]; then
            warn "sshd слушает порт $fact, в снимке был $want — в возвращённые настройки файервола шлюза записан $fact"
        else
            warn "sshd слушает порты $all, в снимке был $want — в возвращённые настройки файервола шлюза записан наименьший, $fact"
        fi
    else
        rm -f "$tmp"
        if [[ "$all" == "$fact" ]]; then
            warn "sshd слушает порт $fact, а в возвращённых настройках файервола шлюза — $want, и записать новый не удалось: исправь SSH_PORT в $f, иначе до первой сверки прежней версией вход по линку закрыт, а фильтр SSH снаружи, если включён, стоит не на том порту"
        else
            warn "sshd слушает порты $all, а в возвращённых настройках файервола шлюза — $want, и записать порт $fact не удалось: исправь SSH_PORT в $f, иначе до первой сверки прежней версией вход по линку закрыт, а фильтр SSH снаружи, если включён, стоит не на том порту"
        fi
    fi
    return 0
}

ph_changed() { [[ "$PH_CHANGED" == *" $1 "* ]]; }

ph_changed_add() {  # ph_changed_add КЛЮЧ — раздел вернётся другим: в PH_CHANGED и в журнал возврата, ДО замены его файлов
    # После замены «вернулся другим» уже не вычислить: оборванный после неё возврат доводка закончила бы без
    # перечитывания юнитов, перезапуска служб и перевыставления обвязки — строка журнала держит это знание
    ph_changed "$1" || PH_CHANGED="$PH_CHANGED$1 "
    prev_return_note "host $1"
}

ph_changed_journal() {  # разделы, записанные в журнал оборванным проходом возврата, — в PH_CHANGED
    # строка журнала не по форме или ключ не из перечня этой роли — мимо: ключ идёт в имена служб и файлов
    local k
    for k in $(prev_return_lines host); do
        [[ "$k" =~ ^[a-z][a-z-]{0,31}$ ]] || continue
        ph_entry "$k" >/dev/null || continue
        ph_changed "$k" || PH_CHANGED="$PH_CHANGED$k "
    done
    return 0
}

ph_gw_fw_note() {  # до снятия обвязки и замены файлов: список SSH-доступа шлюза (firewall.env) вернётся другим → PH_GW_FW=1
    # Скрипт обвязки, снимая обвязку шлюза, подключённого после снимка, уносит файл в .bak: сравнение после
    # этого сказало бы о потере там, где её нет, и промолчало бы там, где она есть
    local entry key dir rest
    PH_GW_FW=0
    entry="$(ph_entry awg-gw)" || return 0
    grep -q '^HOST=awg-gw ' "$PREV_DATA/meta" 2>/dev/null || return 0
    read -r key dir rest <<< "$entry"
    if ! ph_gw_fw_same "$dir/firewall.env" "$PREV_DATA/host/awg-gw/firewall.env"; then PH_GW_FW=1; fi
    return 0
}

ph_gw_fw_same() {  # ph_gw_fw_same A B — 0: обоих нет или оба есть и равны побайтно без строк порта SSH и резолва имён
    # Ни порт, ни резолв имён — не список адресов: порт за sshd ведёт агент (при возврате его пишет
    # ph_gw_ssh_port), резолв агент переписывает сам. Их смена иначе сказала бы «адреса потеряны»
    # там, где ни один не ушёл
    local drop='^(SSH_PORT|SSH_ALLOW_RESOLVED)='
    if [[ ! -e "$1" && ! -e "$2" ]]; then return 0; fi
    [[ -f "$1" && -f "$2" ]] || return 1
    cmp -s <(grep -Ev "$drop" "$1" || true) <(grep -Ev "$drop" "$2" || true)
}

ph_gw_reapply() {  # обвязка шлюза, чьи каталог или юнит вернулись другими, — перезапуск, если по снимку она работала
    local u="$PH_GW_UNIT" r=0
    grep -qxF -e "UNIT=$u 0 1" -e "UNIT=$u 1 1" "$PREV_DATA/meta" 2>/dev/null || return 0
    # её уже запустил возврат конфига линка (iface_units_settle) — второй прогон ничего не добавит
    case "${IFACE_STARTED:- }" in *" $u "*) return 0 ;; esac
    # перезапуск поднятый линк не снимает: конфиг линка ведёт iface_fixed_halt; из запуска службы хоста — в очередь
    iface_unit_run restart "$u" || r=$?
    if [[ "$r" -eq 0 ]]; then
        log "обвязка шлюза перевыставлена: её настройки вернулись из снимка"
    elif [[ "$r" -eq 1 ]]; then
        warn "обвязка шлюза не перевыставлена после возврата её настроек — systemctl restart $u, причина — journalctl -u ${u%.service} -e -o short-iso"
    fi
    return 0
}

prev_host_apply() {  # после возврата файлов и интерфейсов: службы, чьи настройки вернулись другими, — к ним
    if [[ "$PH_GW_FW" == "1" ]]; then
        # до проверки «ничего не сменилось»: каталог мог уйти со снятием обвязки, а не с заменой файлов;
        # порт sshd в нём уже записан по факту (ph_gw_ssh_port); адреса же, добавленные после обновления, ушли вместе с файлом
        warn "список адресов SSH-доступа шлюза вернулся к виду на момент снимка — адреса, добавленные после обновления, потеряны"
    fi
    [[ "$PH_CHANGED" != " " ]] || return 0
    local f
    # Резолвер пользователей — после интерфейсов: он слушает их адреса
    if ph_changed users-dns || ph_changed users-dns-unit; then
        # экземпляр с bind-interfaces без единого адреса сел бы на все адреса хоста: поднимается, только когда
        # вернувшийся каталог дополнений называет ему адреса
        if [[ -f "$USERS_DNS_UNIT" ]] && grep -qs '^listen-address=' "$USERS_DNS_DIR"/conf.d/*.conf; then
            if ph_changed users-dns-unit; then systemctl daemon-reload 2>/dev/null || true; fi
            # снятый с автозагрузки новой версией (ей нечего было слушать) экземпляр иначе не встал бы после перезагрузки
            systemctl enable "$PH_SERVICE_USERS" >/dev/null 2>&1 \
                || warn "резолвер пользователей не включён в автозагрузку после возврата его настроек — systemctl enable ${PH_SERVICE_USERS}"
            if systemctl restart "$PH_SERVICE_USERS" >/dev/null 2>&1; then
                log "резолвер пользователей перезапущен: его настройки вернулись из снимка"
            else
                warn "резолвер пользователей не перезапустился после возврата его настроек — journalctl -u ${PH_SERVICE_USERS%.service} -e -o short-iso"
            fi
        else
            # на момент снимка своего экземпляра не было или ему нечего слушать: без юнита, каталога или адресов
            # ему нечем жить; ссылка автозагрузки снимается и тогда, когда файла юнита уже нет
            systemctl stop "$PH_SERVICE_USERS" >/dev/null 2>&1 || true
            systemctl disable "$PH_SERVICE_USERS" >/dev/null 2>&1 \
                || rm -f "${USERS_DNS_UNIT%/*}/multi-user.target.wants/$PH_SERVICE_USERS"
            systemctl daemon-reload 2>/dev/null || true
            log "резолвер пользователей остановлен и снят с автозагрузки: на момент снимка его не было или ему нечего было слушать"
        fi
    fi
    if ph_changed admin-dns; then
        if [[ -d "$ADMIN_DNS_DIR" ]]; then
            if systemctl is-enabled --quiet "$PH_SERVICE_ADMIN" 2>/dev/null || systemctl is-active --quiet "$PH_SERVICE_ADMIN" 2>/dev/null; then
                if systemctl restart "$PH_SERVICE_ADMIN" >/dev/null 2>&1; then
                    log "резолвер администратора перезапущен: его настройки вернулись из снимка"
                else
                    warn "резолвер администратора не перезапустился после возврата его настроек — journalctl -u ${PH_SERVICE_ADMIN%.service} -e -o short-iso"
                fi
            fi
        elif systemctl is-enabled --quiet "$PH_SERVICE_ADMIN" 2>/dev/null || systemctl is-active --quiet "$PH_SERVICE_ADMIN" 2>/dev/null; then
            # на момент снимка резолвера администратора не было: его настроек больше нет
            if systemctl disable --now "$PH_SERVICE_ADMIN" >/dev/null 2>&1; then
                log "резолвер администратора остановлен и снят с автозагрузки: на момент снимка его не было"
            else
                warn "резолвер администратора не остановлен — на момент снимка его не было: systemctl disable --now ${PH_SERVICE_ADMIN%.service}"
            fi
        fi
    fi
    if ph_changed nft; then
        # Сам файл не применяется: прежняя версия сверяет таблицу с ним на старте. Но адрес
        # SSH-доступа, добавленный после обновления, из таблицы ушёл — администратор должен
        # узнать об этом здесь, а не по закрытому входу
        local prev who="прежняя версия"
        prev="$(prev_data_get PREV)"
        if [[ -n "$prev" ]]; then who="v$prev"; fi
        warn "список адресов SSH-доступа и таблица файервола вернулись к виду на момент снимка — адреса, добавленные после обновления, потеряны; таблицу применит $who при запуске"
    fi
    if ph_changed awg-gw || ph_changed gw-unit; then ph_gw_reapply; fi
    if ph_changed sysctl; then
        # снятый файл значений из ядра не убирает — их прежняя версия ставит сама при надобности
        local entry key dir rest
        local -a pa
        entry="$(ph_entry sysctl)" || entry=""
        read -r key dir rest <<< "$entry"
        read -r -a pa <<< "$rest"
        if [[ -n "$rest" ]]; then
            while IFS= read -r f; do
                if sysctl -q -p "$f" >/dev/null 2>&1; then
                    log "параметры ядра из $f применены заново"
                else
                    warn "параметры ядра из $f не применились — sysctl -p $f"
                fi
            done < <(ph_files "$dir" "${pa[@]}")
        fi
    fi
    return 0
}
