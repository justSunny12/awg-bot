# parts.sh — часть awg-bot.sh (читается при разборе, сама не запускается): части продукта
# на хосте — их пользователи, каталоги и юниты. На сервере AWG частей три, на шлюзе — две: своего
# бота у шлюза нет, ни пользователя, ни каталогов, ни юнита бота на нём не заводится.
#
#   служба хоста  awg-core.service   root: одна трогает хост; сокет /run/awg-core/core.sock
#   агент         awg-agent.service  пользователь awg-agent, на сервере — в группе бота строкой юнита;
#                                    база, настройки, правила доступа; сокет /run/awg-agent/agent.sock
#   бот           awg-bot.service    только сервер AWG; пользователь awg-bot: ходит только в сокет агента
#   цель          awg-bot.target     все части роли — для человека (systemctl restart awg-bot.target)
#
# Доступ держат владельцы и группы: бот достаёт только сокет агента (каталог сокета и сам сокет —
# в группе бота; на шлюзе сокет агента открыт одному терминалу), агент — только сокет службы хоста
# (в группе агента) и свои каталоги. Бот в группу
# агента не входит: членство открыло бы ему базу и настройки агента. Группу каталогу сокета ставит
# его слушатель (группа файла сокета — она же группа каталога), юниты групп каталогов не называют.
# Бота на автозагрузку и с неё снимает служба хоста — по файлу его окружения (токен), не установщик.

PARTS_AGENT_MADE=0                      # пользователь агента заведён этим прогоном (служба хоста знает прежнего)
AGENT_SOCK="/run/awg-agent/agent.sock"  # сокет агента: AWG_AGENT_SOCK его юнита (/run/$AGENT_SERVICE), путь tools/agentcli
AGENT_READY_S=60                        # с — сколько ждать сокета агента после его запуска

parts_users() {  # parts_users РОЛЬ — пользователи частей роли (агент; на сервере и бот): которых нет — завести; стоящий — только системный, без входа, со своей группой
    local u ent uid gid shell grp sys_max
    local -a users=("$AGENT_USER")
    [[ "$1" == "gateway" ]] || users+=("$BOT_USER")
    # Чужой пользователь с тем же именем (человек со входом, участник чужой группы) получил бы права части:
    # такой не принимается, установка отказывает до юнитов
    sys_max="$(awk '$1 == "SYS_UID_MAX" { print $2 }' /etc/login.defs 2>/dev/null)" || sys_max=""
    [[ "$sys_max" =~ ^[0-9]{1,9}$ ]] || sys_max=999
    for u in "${users[@]}"; do
        if ent="$(getent passwd "$u" 2>/dev/null)"; then
            IFS=: read -r _ _ uid gid _ _ shell <<<"$ent"
            grp="$(getent group "$u" 2>/dev/null)" || grp=""
            grp="$(cut -d: -f3 <<<"$grp")"
            if [[ "$uid" =~ ^[0-9]{1,9}$ && -n "$grp" && "$gid" == "$grp" ]] && (( uid > 0 && uid <= sys_max )) \
               && [[ "$shell" == */nologin || "$shell" == */false ]]; then
                continue
            fi
            die "пользователь $u уже есть, но он не системный без входа со своей группой $u — юниты частей не записаны"
        fi
        # своя группа у каждого, без входа и без своего каталога: под ними работают только юниты.
        # Группа с этим именем уже есть (осталась от снятого пользователя) — она и становится основной:
        # useradd --user-group на занятом имени группы отказал бы
        if getent group "$u" >/dev/null 2>&1; then
            useradd --system -g "$u" --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "$u" \
                || die "пользователь $u не заведён (useradd) — юниты частей не записаны"
        else
            useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "$u" \
                || die "пользователь $u не заведён (useradd) — юниты частей не записаны"
        fi
        [[ "$u" != "$AGENT_USER" ]] || PARTS_AGENT_MADE=1
        log "заведён системный пользователь $u"
    done
}

parts_dirs() {  # parts_dirs РОЛЬ — каталоги частей роли: владельцы и режимы; содержимое каталогов агента и бота — их пользователям
    local u
    local -a users=("$AGENT_USER") own=("$AGENT_CONF" "$DATA_DIR")
    if [[ "$1" != "gateway" ]]; then users+=("$BOT_USER"); own+=("$BOT_CONF" "$BOT_DATA_DIR"); fi
    for u in "${users[@]}"; do
        getent passwd "$u" >/dev/null 2>&1 || die "пользователя $u нет — каталоги частей не приведены"
    done
    # Каталог появляется закрытым (umask 077) и открывается ровно до режима ниже: окна, когда он
    # доступен шире, нет
    ( umask 077; mkdir -p "$ETC_DIR" "$CORE_CONF" "${own[@]}" ) \
        || die "каталоги частей не созданы"
    chown root:root "$ETC_DIR" "$CORE_CONF" \
        || die "каталоги частей не приведены: владелец $ETC_DIR и $CORE_CONF не сменился на root (chown)"
    # Кэш сборки ядра прежде лежал здесь, в каталоге данных агента: что в нём — недоверенное, root из него
    # больше ничего не берёт и не переносит (свой кэш — SRC_CACHE_DIR, каталог root; недостающее он докачает).
    # rm не идёт по ссылкам внутри и на месте самого каталога снимает ссылку, а не цель
    rm -rf -- "$DATA_DIR/awg-src"
    # Каталог настроек — проход без чтения списка: агент и бот доходят до своих каталогов, а прочее
    # в нём (файлы службы хоста, состояние AmneziaWG) — root 0700 и 0600
    { chmod 0711 "$ETC_DIR" && chmod 0700 "$CORE_CONF"; } \
        || die "каталоги частей не приведены: режим $ETC_DIR и $CORE_CONF не сменился (chmod)"
    parts_owners || die "каталоги частей не приведены: владелец содержимого каталогов агента и бота не сменился (chown)"
    chmod 0700 "${own[@]}" \
        || die "каталоги частей не приведены: режим каталогов агента и бота не сменился (chmod)"
}

parts_owners() {  # то, чем в каталогах агента и бота владеет root, — их пользователям; пользователя или каталога нет — не трогается; 1 — chown отказал
    # Файлы, которые root кладёт в каталог части (досев, возврат снимка, метки), иначе часть не прочла бы —
    # поэтому и перед каждым запуском частей (parts_start, parts_resume) и при возврате снимка, а не только
    # при установке. Хост без пользователей частей (обновление, оборванное до их заведения) — каталоги
    # остаются root: заводит пользователей только установка (parts_users)
    # (метки и замок установки, которые агент не читает, лежат в каталоге службы хоста — не здесь)
    local rc=0
    if getent passwd "$AGENT_USER" >/dev/null 2>&1; then
        parts_give "$AGENT_CONF" "$AGENT_USER" || rc=1
        parts_give "$DATA_DIR" "$AGENT_USER" || rc=1
    fi
    if getent passwd "$BOT_USER" >/dev/null 2>&1; then
        parts_give "$BOT_CONF" "$BOT_USER" || rc=1
        parts_give "$BOT_DATA_DIR" "$BOT_USER" || rc=1
    fi
    return "$rc"
}

parts_give() {  # parts_give КАТАЛОГ ПОЛЬЗОВАТЕЛЬ — то, чем в каталоге владеет root, — пользователю части; каталога нет — ничего; 1 — chown отказал
    # Только root-овское: своё часть уже держит, а сплошной chown -R отдал бы ей и чужой файл, заведённый
    # в её каталог жёсткой ссылкой (своего владельца у ссылки нет — сменился бы владелец цели). Обычный файл
    # с несколькими ссылками, владелец которого не часть, пропускается строкой. Ссылки не трогаются вовсе;
    # -xdev — в файловую систему, смонтированную внутрь каталога части, не спускаемся
    local dir="$1" u="$2" uid f
    [[ -d "$dir" ]] || return 0
    uid="$(getent passwd "$u" 2>/dev/null)" || uid=""
    uid="$(cut -d: -f3 <<<"$uid")"
    [[ "$uid" =~ ^[0-9]{1,9}$ ]] || return 1
    while IFS= read -r -d '' f; do
        warn "владелец $f не сменён: у файла несколько жёстких ссылок — это может быть чужой файл, заведённый в каталог $u"
    done < <(find "$dir" -xdev -type f -links +1 \( -user 0 -o -group 0 \) ! -user "$uid" -print0 2>/dev/null)
    find "$dir" -xdev \( -user 0 -o -group 0 \) ! -type l ! \( -type f -links +1 ! -user "$uid" \) \
        -exec chown -h "$u:$u" {} +
}

# ── части в обновлении, откате и стороже ─────────────────────────────────────
# Под агентом и ботом меняется код (обновление, его ловушки, сторож, откат набора, rollback): обе части
# стоят, пока он меняется, — части разного кода друг друга не примут (привет сверяет отпечаток
# поставки). Останов — бот, затем агент: бот ходит в агента, и остановленный первым агент оставил бы
# бота перезапускаться в пустой сокет; при загрузке стартовое задание бота ждёт только агента, и снятое
# первым задание агента отпустило бы бота; служба хоста — core_stop следом, там, где под ней меняется код,
# и после него — проверка, что части стоят (parts_down).
# Запуск — обратный: агент (поднимает и службу хоста: Wants=, After=), затем бот; бот без файла
# окружения пропускается условием юнита. Бот с выключенным юнитом не запускается вовсе: включает и
# выключает его служба хоста (адаптер Telegram выключен — юнит снят с автозагрузки), и запуск мимо неё
# крутил бы бота по кругу Restart= при каждом обновлении, откате и восстановлении. Цель (awg-bot.target) —
# для человека: её стоп унёс бы и службу хоста там, где она остаётся (откат из её же ExecStartPre)

# Юнит бота — только на сервере: на шлюзе установка его не заводит, и юнит с этим именем там чужой

parts_stop() {  # агент и бот — стоп: под ними сейчас сменится код; бот первым
    is_gateway_role || systemctl stop "$SERVICE" 2>/dev/null || true
    systemctl stop "$AGENT_SERVICE" 2>/dev/null || true
}

parts_up() {  # 0 — агент или бот работает или поднимается (в том числе ждёт перезапуска после падения)
    # Упавшая часть между попытками — не active, а activating (auto-restart): через RestartSec она
    # поднимется сама, на том коде, что будет на диске
    local st
    systemctl is-active --quiet "$AGENT_SERVICE" 2>/dev/null && return 0
    st="$(systemctl show -p ActiveState --value "$AGENT_SERVICE" 2>/dev/null)" || st=""
    [[ "$st" == "activating" ]] && return 0
    if is_gateway_role; then return 1; fi
    systemctl is-active --quiet "$SERVICE" 2>/dev/null && return 0
    st="$(systemctl show -p ActiveState --value "$SERVICE" 2>/dev/null)" || st=""
    [[ "$st" == "activating" ]]
}

parts_down() {  # после core_stop: агент и бот должны стоять; поднятые за это время — снова стоп, строкой
    # Операция, которую служба хоста начала до своего останова, могла запустить бота (файл окружения
    # положен), а с ним по Wants= и агента — код сменился бы под ними
    parts_up || return 0
    warn "агент или бот запустился, пока останавливалась служба хоста, — останавливаю снова"
    parts_stop
}

parts_start() {  # parts_start [--no-block | --quiet] — владельцы каталогов частей, затем агент и бот; 1 — агент не запустился, 2 — не запустился только бот
    # --no-block — из ExecStartPre службы хоста: агент идёт после неё (After=), и ждущий запуск ждал
    # бы конца её запуска — того, внутри которого он сам. --quiet — без строки об отказе запуска: её
    # скажет проверка после (parts_check)
    local rc=0
    parts_owners || warn "владельцы в каталогах частей не приведены (chown) — часть может не прочесть файлы, которые туда положила установка"
    if [[ "${1:-}" == "--no-block" ]]; then
        systemctl start --no-block "$AGENT_SERVICE" 2>/dev/null || true
        if ! is_gateway_role && systemctl is-enabled --quiet "$SERVICE" 2>/dev/null; then
            systemctl start --no-block "$SERVICE" 2>/dev/null || true
        fi
        rm -f "$PARTS_PAUSE_FILE"
        return 0
    fi
    if ! systemctl start "$AGENT_SERVICE" 2>/dev/null; then
        rc=1
        [[ "${1:-}" == "--quiet" ]] || warn "$AGENT_SERVICE не запустился — journalctl -u $AGENT_SERVICE -e -o short-iso"
    fi
    if ! is_gateway_role && systemctl is-enabled --quiet "$SERVICE" 2>/dev/null && ! systemctl start "$SERVICE" 2>/dev/null; then
        [[ "$rc" -eq 1 ]] || rc=2
        [[ "${1:-}" == "--quiet" ]] || warn "$SERVICE не запустился — journalctl -u $SERVICE -e -o short-iso"
    fi
    rm -f "$PARTS_PAUSE_FILE"
    return "$rc"
}

parts_check() {  # parts_check СЛОВО — строка о каждой части после запуска («перезапущен», «запущен»); 1 — агент не активен, 2 — активен агент, а бот нет
    local rc=0
    if systemctl is-active --quiet "$AGENT_SERVICE" 2>/dev/null; then
        ok "$AGENT_SERVICE $1"
    else
        warn "$AGENT_SERVICE не активен — journalctl -u $AGENT_SERVICE -e -o short-iso"; rc=1
    fi
    # без файла окружения (токена) бота нет — его запускает служба хоста, когда кладёт файл; выключенный
    # юнит бота запуск частей не поднимал — его молчание не сбой
    if [[ -f "$BOT_ENV" ]] && systemctl is-enabled --quiet "$SERVICE" 2>/dev/null; then
        if systemctl is-active --quiet "$SERVICE" 2>/dev/null; then
            ok "$SERVICE $1"
        else
            warn "$SERVICE не активен — journalctl -u $SERVICE -e -o short-iso"
            [[ "$rc" -eq 1 ]] || rc=2
        fi
    fi
    return "$rc"
}

PARTS_PAUSED=0                          # агент и бот остановлены откатом из ExecStartPre службы хоста
# Тот же признак на диске: ExecStartPre, убитый по сроку между остановом и запуском частей, оставил бы их
# стоять до перезагрузки — его снимает следующий запуск частей (parts_start), а поднимает их следующий
# ExecStartPre (parts_resume, parts_paused_left)
PARTS_PAUSE_FILE="$UPDATE_ROOT_DIR/parts-paused"
parts_pause() {  # из ExecStartPre службы хоста: работающие агент и бот — стоп до подмены кода (поднимет parts_resume)
    # Служба хоста ещё запускается, а агент и бот могут работать (служба упала и перезапускается, сторож
    # потерян): код сменится и под ними. После загрузки они не работают — их запуск ждёт службу хоста
    # (After=) и пойдёт уже на прежнем коде; не встал прежний код — их снимает prev_return_hold_start. Стоп из её запуска не ждёт его: останов зависимой части
    # systemd ставит раньше запуска той, после которой она идёт. Признак на диске — до останова
    PARTS_PAUSED=0
    if [[ -f "$PARTS_PAUSE_FILE" ]] || parts_up; then
        PARTS_PAUSED=1
        ( umask 077; : > "$PARTS_PAUSE_FILE" ) 2>/dev/null || true
        parts_stop
    fi
    return 0
}

parts_resume() {  # после подмены кода из ExecStartPre: владельцы каталогов частей; остановленные parts_pause (и прерванным откатом) — снова, не дожидаясь
    if [[ "$PARTS_PAUSED" == "1" || -f "$PARTS_PAUSE_FILE" ]]; then
        parts_start --no-block
    else
        # части запустятся сами после службы хоста — файлы, возвращённые root, им уже по владельцу
        parts_owners || warn "владельцы в каталогах частей не приведены (chown) — часть может не прочесть файлы, которые туда положила установка"
    fi
    PARTS_PAUSED=0
    return 0
}

agent_env() {  # agent_env РОЛЬ → окружение агента строками КЛЮЧ=значение
    # Одно на юнит агента и на вход восстановления, который сценарий запускает от пользователя агента
    # мимо юнита: разойдись они — вход читал бы базу и настройки не там, где их держит агент
    printf '%s\n' "AWG_AGENT_ROLE=$1" "AWG_AGENT_SOCK=/run/$AGENT_SERVICE/agent.sock" \
        "AWG_AGENT_CORE_SOCK=/run/$CORE_SERVICE/core.sock" "AWG_AGENT_DATA=$DATA_DIR" "AWG_AGENT_ETC=$ETC_DIR"
}

agent_sandbox() {  # agent_sandbox РОЛЬ → песочница агента строками КЛЮЧ=значение юнита
    # Одна на юнит агента и на вход восстановления, который сценарий запускает временным юнитом мимо юнита
    # агента: вход разбирает копию из чата, и root даёт ему ровно те права, что у самого агента.
    # Группа бота — только на сервере: на шлюзе её нет, а юнит с несуществующей группой не запускается
    printf '%s\n' "User=$AGENT_USER"
    [[ "$1" == "gateway" ]] || printf '%s\n' "SupplementaryGroups=$BOT_USER"
    printf '%s\n' "WorkingDirectory=$INSTALL_DIR" \
        "NoNewPrivileges=yes" "ProtectSystem=strict" "ReadWritePaths=$DATA_DIR $AGENT_CONF" "PrivateTmp=yes" \
        "CapabilityBoundingSet=" "ProtectHome=yes" "PrivateDevices=yes" "ProtectKernelTunables=yes" \
        "ProtectKernelModules=yes" "ProtectKernelLogs=yes" "ProtectControlGroups=yes" "RestrictSUIDSGID=yes" \
        "LockPersonality=yes" "RestrictNamespaces=yes" "UMask=0077" "LimitNOFILE=4096"
}

install_unit() {  # юниты частей роли, цель и юнит загрузки таблицы защиты роли; автозагрузка — служба хоста, агент и он
    # Роль у службы хоста и агента умолчания не имеет (без неё обе выходят кодом 2 и перезапускаются
    # каждые 5 с), а юниты берут её из core.env: нет роли — ни одного юнита, отказ установки здесь
    local role
    role="$(install_role 2>/dev/null)" \
        || die "роль установки не прочитана: AWG_CORE_ROLE в $CORE_ENV нет или не по форме (server или gateway) — юниты частей не записаны"
    # Части роли: своего бота у шлюза нет — ни юнита, ни имени в цели
    local -a parts=("$CORE_SERVICE" "$AGENT_SERVICE")
    [[ "$role" == "gateway" ]] || parts+=("$SERVICE")
    log "ставлю systemd-юниты частей (${parts[*]}) и цель ${TARGET_UNIT}…"
    # На шлюзе таблицу awg_gw_guard ставит юнит обвязки; при старте системы её файл
    # до сети грузит свой юнит (guardboot.sh), а юнит обвязки после сети ставит
    # таблицу заново. Служба хоста обвязку хочет
    # (Wants — её запуск поднимает и обвязку), но порядка за ней нет: попытка
    # обвязки идёт до срока запуска (15 минут) и паузы между попытками, и всё это
    # время служба хоста, а за ней агент стояли бы в очереди — а через них
    # обвязку и чинят. Без ожидания агент успевал бы сделать проверки раньше и
    # первым сообщением после каждой перезагрузки говорил «таблицы нет, шлюз открыт
    # пользователям туннеля» — поэтому первый такт его монитора сам ждёт, пока
    # юнит обвязки запускается.
    # Wants, а не Requires: не отработавшая обвязка не должна уносить службу хоста.
    local link_want=""
    if [[ "$role" == "gateway" ]]; then
        link_want=" awg-link-gw.service"
    fi
    # Каталог конфигов AWG юнит службы хоста читает из core.env сам (EnvironmentFile=); здесь — проверка
    # формы до записи юнита. Ключа нет — у службы хоста умолчание, то же, что у core_default
    local v
    v="$(core_get AWG_CORE_AWG_DIR)" || v=""
    v="${v:-$(core_default AWG_CORE_AWG_DIR)}"
    core_form AWG_CORE_AWG_DIR "$v" \
        || die "AWG_CORE_AWG_DIR в $CORE_ENV не по форме — ожидается полный путь из букв, цифр и знаков / _ . -"
    local core_was="" agent_was="" bot_was="" core_sock="/run/$CORE_SERVICE/core.sock"
    [[ -f "$CORE_UNIT_PATH" ]] && core_was="$(cat "$CORE_UNIT_PATH" 2>/dev/null || true)"
    [[ -f "$AGENT_UNIT_PATH" ]] && agent_was="$(cat "$AGENT_UNIT_PATH" 2>/dev/null || true)"
    [[ -f "$UNIT_PATH" ]] && bot_was="$(cat "$UNIT_PATH" 2>/dev/null || true)"
    # Служба хоста. Живёт сама по себе: агент её только хочет (Wants — запуск агента поднимает и её),
    # а остановка, перезапуск и падение агента и бота её не трогают; PartOf — только к цели, которую
    # перезапускает человек. Останавливает её core_stop — там, где под ней меняется код: части с
    # разным кодом друг друга не примут (привет сверяет отпечаток поставки).
    # Сторож обновления — здесь, и только здесь: откат до старта должен случиться раньше, чем служба
    # хоста поднимется на коде, который сейчас уберут, а агент стартует после неё (After=).
    # Остановка ждёт идущие задания службы хоста до конца: шаг, оборванный посреди (пакет, скрипт
    # поставки), оставил бы хост наполовину переделанным. Сигнал — только главному процессу
    # (KillMode=mixed), срок — 45 минут; порознь нельзя: mixed без срока добил бы программы заданий
    # сразу после выхода главного процесса.
    # Срок запуска службы хоста: в него умещается возврат данных из запуска (ExecStartPre) — проверка
    # снимка и вторая копия базы; на большой базе и медленном диске это минуты, а убитый по сроку
    # возврат убивался бы на том же месте при каждом следующем запуске. Агент и бот всё это время ждут
    # в очереди за службой хоста. Обычный запуск срок не трогает: без дела ExecStartPre — три проверки
    # файлов. Значение — только здесь
    local start_timeout="15min"
    cat > "$CORE_UNIT_PATH" <<EOF
[Unit]
Description=AmneziaWG bot: host core
After=network-online.target
Wants=network-online.target${link_want}
PartOf=$TARGET_UNIT

[Service]
Type=simple
User=root
WorkingDirectory=$INSTALL_DIR
Environment="AWG_CORE_SOCK=$core_sock"
Environment="AWG_CORE_STATE=$CORE_STATE_DIR"
Environment="AWG_CORE_SCRIPTS=$INSTALL_DIR/install/"
Environment="AWG_CORE_AWG_BOT=$SELF_LINK"
Environment="AWG_CORE_AGENT_CONF=$AGENT_CONF"
Environment="AWG_CORE_AGENT_DATA=$DATA_DIR"
Environment="AWG_CORE_BOT_CONF=$BOT_CONF"
EnvironmentFile=$CORE_ENV
RuntimeDirectory=$CORE_SERVICE
RuntimeDirectoryMode=0750
StateDirectory=$CORE_SERVICE
StateDirectoryMode=0700
LimitNOFILE=4096
ExecStartPre=-$INSTALL_DIR/awg-bot.sh __update_guard --start
ExecStart="$INSTALL_DIR/venv/bin/python" -m awgbot core
Restart=always
RestartSec=5
KillMode=mixed
TimeoutStopSec=45min
TimeoutStartSec=$start_timeout

[Install]
WantedBy=multi-user.target
EOF
    # Агент. Пути — явно, теми же значениями, что у службы хоста: она пишет метки в его каталог данных
    # и правит его настройки. В группе бота (сервер) — строкой юнита (SupplementaryGroups=), а не основной
    # группой: каталог сокета systemd заводит с основной группой, и бот, не входящий в группу агента,
    # до сокета не дотянулся бы — группу каталогу и сокету ставит сам агент. Своего пространства
    # пользователей у агента нет: в нём все чужие uid стали бы 65534, и бота на сокете он не узнал бы.
    # Песочница: на запись — только его данные и настройки, без единой привилегии ядра, без устройств,
    # домашних каталогов, настроек ядра и своих пространств имён; файлы — только себе (UMask=0077).
    local agent_unit_env agent_unit_sandbox
    agent_unit_env="$(agent_env "$role" | sed 's/^.*$/Environment="&"/')" \
        || die "окружение агента не собрано — юниты частей не записаны"
    agent_unit_sandbox="$(agent_sandbox "$role")" || die "песочница агента не собрана — юниты частей не записаны"
    cat > "$AGENT_UNIT_PATH" <<EOF
[Unit]
Description=AmneziaWG bot: agent
After=network-online.target $CORE_SERVICE.service
Wants=network-online.target $CORE_SERVICE.service
PartOf=$TARGET_UNIT

[Service]
Type=simple
$agent_unit_sandbox
$agent_unit_env
RuntimeDirectory=$AGENT_SERVICE
RuntimeDirectoryMode=0750
ExecStart="$INSTALL_DIR/venv/bin/python" -m awgbot agent
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
    # Бот. ConditionPathExists: файл окружения с токеном кладёт служба хоста (в свой каталог, не в
    # каталог бота — пользователь бота не подменит его ссылкой); без файла EnvironmentFile валил бы
    # запуск, и Restart= крутил бы отказ каждые RestartSec. Условие — тихий пропуск. На автозагрузку
    # бота ставит и с неё снимает служба хоста, когда кладёт и убирает этот файл. Код 2 — бот сам знает, что
    # перезапуск не поможет (пустой токен, база чужого вида): юнит остаётся failed, и это видят parts_check и
    # status, а не бот, перезапускаемый каждые RestartSec. Юнит — только на сервере AWG
    if [[ "$role" != "gateway" ]]; then
        cat > "$UNIT_PATH" <<EOF
[Unit]
Description=AmneziaWG Telegram bot
After=network-online.target $AGENT_SERVICE.service
Wants=network-online.target $AGENT_SERVICE.service
PartOf=$TARGET_UNIT
ConditionPathExists=$BOT_ENV

[Service]
Type=simple
User=$BOT_USER
WorkingDirectory=$INSTALL_DIR
EnvironmentFile=$BOT_ENV
StateDirectory=${BOT_DATA_DIR##*/}
StateDirectoryMode=0700
NoNewPrivileges=yes
ProtectSystem=strict
ReadWritePaths=$BOT_DATA_DIR $BOT_CONF
PrivateTmp=yes
CapabilityBoundingSet=
ProtectHome=yes
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectKernelLogs=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
LockPersonality=yes
RestrictNamespaces=yes
UMask=0077
ExecStart="$INSTALL_DIR/venv/bin/python" -m awgbot bot
Restart=always
RestartSec=5
RestartPreventExitStatus=2

[Install]
WantedBy=multi-user.target
EOF
        chmod 0644 "$UNIT_PATH"
    fi
    # Цель — для человека: перезапуск и остановка всех частей одной командой (части связаны с ней PartOf=);
    # своей автозагрузки у неё нет — у частей своя
    cat > "$TARGET_PATH" <<EOF
[Unit]
Description=AmneziaWG bot: all parts
Wants=${parts[*]/%/.service}
EOF
    # таблицу защиты при старте системы грузит свой юнит роли (install/lib/guardboot.sh) — на каждой
    # установке и обновлении, как юниты частей; его текст — до общего перечитывания systemd
    if [[ "$role" == "server" ]]; then guard_unit text; else gw_guard_unit text; fi
    chmod 0644 "$CORE_UNIT_PATH" "$AGENT_UNIT_PATH" "$TARGET_PATH"; systemctl daemon-reload
    systemctl enable "$CORE_SERVICE" >/dev/null 2>&1 || warn "не удалось включить $CORE_SERVICE на автозагрузку"
    systemctl enable "$AGENT_SERVICE" >/dev/null 2>&1 || warn "не удалось включить $AGENT_SERVICE на автозагрузку"
    if [[ "$role" == "server" ]]; then guard_unit; else gw_guard_unit; fi
    # Юнит работающей части или файл окружения службы хоста сменился (перенастройка: другой каталог
    # конфигов AWG, другая роль) — работающая часть живёт с прежним окружением, пока её не
    # перезапустят. Смену core.env отмечает core_set. try-restart: остановленная (обновление — код под
    # ней сейчас меняют) не поднимается, её поднимет запуск частей.
    # Пользователь агента заведён этим прогоном — работающая служба хоста знает uid и группу сокета прежнего
    # (берёт их на старте), агент до неё не дошёл бы
    if [[ -n "$core_was" && "$core_was" != "$(cat "$CORE_UNIT_PATH" 2>/dev/null || true)" ]] \
          || [[ "$CORE_ENV_CHANGED" == "1" || "${PARTS_AGENT_MADE:-0}" == "1" ]]; then
        systemctl try-restart "$CORE_SERVICE" 2>/dev/null || true
    fi
    if [[ -n "$agent_was" && "$agent_was" != "$(cat "$AGENT_UNIT_PATH" 2>/dev/null || true)" ]]; then
        systemctl try-restart "$AGENT_SERVICE" 2>/dev/null || true
    fi
    if [[ -n "$bot_was" && "$bot_was" != "$(cat "$UNIT_PATH" 2>/dev/null || true)" ]]; then
        systemctl try-restart "$SERVICE" 2>/dev/null || true
    fi
    CORE_ENV_CHANGED=0
}

agent_up() {  # agent_up [try] — запуск агента (try — перезапуск только работающего) и строка о нём
    # служба хоста встаёт раньше: агент её хочет и идёт после неё (Wants=, After=)
    local verb="restart" done="запущен"
    if [[ "${1:-}" == "try" ]]; then
        # остановленного человеком агента перенастройка не поднимает — говорит, как поднять
        if ! systemctl is-active --quiet "$AGENT_SERVICE" 2>/dev/null; then
            warn "агент остановлен — не запускаю; запустить: systemctl start $AGENT_SERVICE"
            return 0
        fi
        verb="try-restart"; done="перезапущен"; log "перезапускаю ${AGENT_SERVICE}…"
    fi
    systemctl "$verb" "$AGENT_SERVICE" 2>/dev/null || true
    sleep 1
    if systemctl is-active --quiet "$AGENT_SERVICE"; then
        ok "агент ($AGENT_SERVICE) $done"
    elif [[ "$verb" == "try-restart" ]]; then
        # Запуск (не try) молчит о неактивном: за ним всегда ждут готовности агента (agent_ready), и
        # причину одной строкой говорит вызывающий — две строки об одном были бы лишней
        warn "агент ($AGENT_SERVICE) не активен — journalctl -u $AGENT_SERVICE -e -o short-iso"
    fi
}

agent_ready() {  # agent_ready — сокет агента появился (агент принимает команды терминала); 1 — не дождались
    # Запущенный юнит ещё не значит слушающий агент: сокет он кладёт, когда собрался. Не ушедший запрос
    # и отказ соединения у появившегося сокета переждёт сам инструмент, а отсутствие сокета — нет.
    # Строки здесь нет: «не принимает команды» одной строкой говорит вызывающий (bot_step_why 3)
    local n=0
    while [[ ! -S "$AGENT_SOCK" ]]; do
        # юнит уже упал (failed, повторов запуска не будет) — сокета не дождаться, ждать срок незачем
        if systemctl is-failed --quiet "$AGENT_SERVICE" 2>/dev/null; then return 1; fi
        if (( n >= AGENT_READY_S )); then return 1; fi
        sleep 1; n=$((n + 1))
    done
}
