# install/lib/prevetc.sh — часть awg-bot.sh: файлы настроек хоста, которыми
# владеет продукт, в снимке данных и при возврате на прежнюю версию.
#
# Не запускается сам: awg-bot.sh читает его при разборе вслед за prevhost.sh;
# зовут его снимок и возврат (prev_data_copy, prev_data_take, prev_data_verify,
# prev_data_stage и prev_data_put в rollback.sh).
#
# Продукт пишет настройки не только в свой каталог и в конфиги AWG: адрес
# прослушивания резолвера пользователей, его службу, резолвер администратора,
# пересылку пакетов ядра, таблицу файервола; на шлюзе — свой резолвер VPN-транзита. Новая версия их меняет (переезд на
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
# настройки файервола, каталог своего резолвера VPN-транзита dns/), файл юнита
# обвязки и юнит резолвера. Параметры обвязки — строки
# Environment= её юнита, их пишет служба хоста: без юнита выпуск, сменивший вид
# этих строк, оставил бы после возврата прежний скрипт над строками нового вида, а
# шлюз, у которого обвязку сняли после снимка, вернулся бы с базой «подключён» и
# без юнита. Вернулись другими и обвязка по снимку работала — она перевыставляется
# (если возврат конфига линка её уже не запустил). Резолвер VPN-транзита — как
# резолвер пользователей сервера: вернулись другими каталог обвязки или его юнит —
# он включается и перезапускается, только когда вернувшийся conf.d называет ему
# адреса и порт 53 этих адресов не держит чужой; иначе (транзит на момент снимка
# был выключен, экземпляра не было, порт занят) останавливается и снимается с
# автозагрузки. Помощники шлюза — соседняя часть prevgw.sh. firewall.env — единственное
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
        # юнит своего резолвера VPN-транзита (routing-gw-setup.sh); его каталог — внутри каталога обвязки
        printf '%s\n' "gw-dns-unit ${UNIT_PATH%/*} awg-gw-dns.service"
        return 0
    fi
    # свой экземпляр резолвера пользователей целиком: главный файл, адреса пользователей и перехвата
    # (awg-resolver-setup.sh), списки доменов (core: route/lists)
    printf '%s\n' "users-dns $USERS_DNS_DIR -"
    # его юнит (awg-resolver-setup.sh)
    printf '%s\n' "users-dns-unit ${USERS_DNS_UNIT%/*} ${USERS_DNS_UNIT##*/}"
    # резолвер администратора: конфиг и записи (awg-admin-dns-setup.sh, core: dns/records)
    printf '%s\n' "admin-dns $ADMIN_DNS_DIR -"
    # пересылка пакетов (awg-server-init.sh, SYSCTL_FILE) — точным именем: шаблон по «awg» захватил бы файл другого
    # установщика AmneziaWG (99-amneziawg.conf), и возврат удалил бы его или откатил к виду на момент снимка
    printf '%s\n' "sysctl $SYSCTL_D_DIR 99-awg-bot.conf"
    # таблица файервола хоста (core: fw/host/guard)
    printf '%s\n' "nft $NFT_D_DIR awg-bot-guard.nft"
}

PH_SERVICE_ADMIN="awgbot-admin-dns.service"         # резолвер администратора
PH_STAGES=""                                         # каталоги «рядом» этого возврата, по строке
PH_CHANGED=" "                                       # ключи, чьи файлы вернулись другими
PH_GW_FW=0                                           # 1 — локальные настройки файервола шлюза вернулись другими
PH_GW_UNIT="awg-link-gw.service"                     # юнит обвязки шлюза (раздел gw-unit)
PH_GW_DNS_UNIT="awg-gw-dns.service"                  # свой резолвер VPN-транзита шлюза (раздел gw-dns-unit)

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
ph_stage_of() {  # ph_stage_of КЛЮЧ КАТАЛОГ ШАБЛОНЫ → где лежит «рядом» этого раздела
    if [[ "$3" == "-" ]]; then
        printf '%s/.%s.prev-data-in' "$(dirname "$2")" "$(basename "$2")"
    else
        # скрытый каталог внутри: службы читают из этих каталогов только файлы по маске; ключ в имени —
        # у разделов одного каталога (юниты шлюза) раскладка одного иначе стирала бы раскладку другого
        printf '%s/.awg-bot-prev-data-in.%s' "$2" "$1"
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
        rm -rf "$(ph_stage_of "$key" "$dir" "$rest")"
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
        stage="$(ph_stage_of "$key" "$dir" "$rest")"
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
        stage="$(ph_stage_of "$key" "$dir" "$rest")"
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

ph_dns_back() {  # ph_dns_back ФАЙЛ-ЮНИТА КАТАЛОГ-ДОПОЛНЕНИЙ КЛЮЧ-ЮНИТА ИМЯ [gw] — свой резолвер, чьи файлы вернулись другими, — к ним
    local unit="$1" confd="$2" key="$3" what="$4" gw="${5:-}" svc="${1##*/}" addrs="" held=""
    # экземпляр с bind-interfaces или bind-dynamic без единого адреса сел бы на все адреса хоста (на шлюзе там
    # может слушать DNS другого хозяина): поднимается, только когда вернувшийся каталог дополнений называет адреса
    if [[ -f "$unit" ]] && grep -qs '^listen-address=' "$confd"/*.conf; then
        # шлюз: порт 53 его адресов держит чужой (DNS другого хозяина хоста) — экземпляр не поднимается, как отказ
        # порта у скрипта обвязки; чужое не трогается
        if [[ -n "$gw" ]]; then addrs="$(ph_gw_dns_addrs)"; held="$(ph_gw_dns_foreign "$addrs")"; fi
        if [[ -z "$held" ]]; then
            if ph_changed "$key"; then systemctl daemon-reload 2>/dev/null || true; fi
            # снятый с автозагрузки новой версией (ей нечего было слушать) экземпляр иначе не встал бы после перезагрузки
            systemctl enable "$svc" >/dev/null 2>&1 \
                || warn "$what не включён в автозагрузку после возврата его настроек — systemctl enable ${svc}"
            if ! systemctl restart "$svc" >/dev/null 2>&1; then
                warn "$what не перезапустился после возврата его настроек — journalctl -u ${svc%.service} -e -o short-iso"
            elif [[ -z "$gw" ]] || ph_gw_dns_bound "$addrs"; then
                log "$what перезапущен: его настройки вернулись из снимка"
            else
                # bind-dynamic живёт и без адреса: «перезапущен» без факта привязки сказал бы неправду
                warn "$what: перезапуск запрошен, но свои адреса он за 3 с не занял — journalctl -u ${svc%.service} -e -o short-iso"
            fi
            return 0
        fi
        warn "порт 53 на ${held%% *} держит «${held#* }» — $what не поднят, освободи порт и примени ещё раз"
    fi
    # на момент снимка своего экземпляра не было или ему нечего слушать (на шлюзе — VPN-транзит был выключен): без
    # юнита, каталога или адресов ему нечем жить; ссылка автозагрузки снимается и тогда, когда файла юнита уже нет
    systemctl stop "$svc" >/dev/null 2>&1 || true
    systemctl disable "$svc" >/dev/null 2>&1 || rm -f "${unit%/*}/multi-user.target.wants/$svc"
    systemctl daemon-reload 2>/dev/null || true
    [[ -n "$held" ]] || log "$what остановлен и снят с автозагрузки: на момент снимка его не было или ему нечего было слушать"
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
        ph_dns_back "$USERS_DNS_UNIT" "$USERS_DNS_DIR/conf.d" users-dns-unit "резолвер пользователей"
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
    # Резолвер — до перевыставления обвязки: её прогон судит экземпляр уже на вернувшихся файлах. Каталог
    # обвязки вернулся другим, а юнита резолвера нет ни в снимке, ни сейчас — транзита не было: трогать нечего
    if ph_changed gw-dns-unit || { ph_changed awg-gw && [[ -f "${UNIT_PATH%/*}/$PH_GW_DNS_UNIT" ]]; }; then
        ph_dns_back "${UNIT_PATH%/*}/$PH_GW_DNS_UNIT" "$GW_ETC_DIR/dns/conf.d" gw-dns-unit "резолвер VPN-транзита" gw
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
