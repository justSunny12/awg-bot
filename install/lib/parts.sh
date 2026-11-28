# parts.sh — часть awg-bot.sh (читается при разборе, сама не запускается): три части продукта
# на хосте — их пользователи, каталоги и юниты.
#
#   служба хоста  awg-core.service   root: одна трогает хост; сокет /run/awg-core/core.sock
#   агент         awg-agent.service  пользователь awg-agent, в группе бота строкой юнита; база,
#                                    настройки, правила доступа; сокет /run/awg-agent/agent.sock
#   бот           awg-bot.service    пользователь awg-bot: ходит только в сокет агента
#   цель          awg-bot.target     все три — для человека (systemctl restart awg-bot.target)
#
# Доступ держат владельцы и группы: бот достаёт только сокет агента (каталог сокета и сам сокет —
# в группе бота), агент — только сокет службы хоста (в группе агента) и свои каталоги. Бот в группу
# агента не входит: членство открыло бы ему базу и настройки агента. Группу каталогу сокета ставит
# его слушатель (группа файла сокета — она же группа каталога), юниты групп каталогов не называют.
# Бота на автозагрузку и с неё снимает служба хоста — по файлу его окружения (токен), не установщик.

PARTS_AGENT_MADE=0                      # пользователь агента заведён этим прогоном (служба хоста знает прежнего)

parts_users() {  # пользователи агента и бота: которых нет — завести; стоящий — только системный, без входа, со своей группой
    local u ent uid gid shell grp sys_max
    # Чужой пользователь с тем же именем (человек со входом, участник чужой группы) получил бы права части:
    # такой не принимается, установка отказывает до юнитов
    sys_max="$(awk '$1 == "SYS_UID_MAX" { print $2 }' /etc/login.defs 2>/dev/null)" || sys_max=""
    [[ "$sys_max" =~ ^[0-9]{1,9}$ ]] || sys_max=999
    for u in "$AGENT_USER" "$BOT_USER"; do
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

parts_dirs() {  # каталоги частей: владельцы и режимы; содержимое каталогов агента и бота — их пользователям
    local u
    for u in "$AGENT_USER" "$BOT_USER"; do
        getent passwd "$u" >/dev/null 2>&1 || die "пользователя $u нет — каталоги частей не приведены"
    done
    # Каталог появляется закрытым (umask 077) и открывается ровно до режима ниже: окна, когда он
    # доступен шире, нет
    ( umask 077; mkdir -p "$ETC_DIR" "$CORE_CONF" "$AGENT_CONF" "$BOT_CONF" "$DATA_DIR" "$BOT_DATA_DIR" ) \
        || die "каталоги частей не созданы"
    chown root:root "$ETC_DIR" "$CORE_CONF"
    # Кэш сборки ядра прежде лежал здесь, в каталоге данных агента: что в нём — недоверенное, root из него
    # больше ничего не берёт и не переносит (свой кэш — SRC_CACHE_DIR, каталог root; недостающее он докачает).
    # rm не идёт по ссылкам внутри и на месте самого каталога снимает ссылку, а не цель
    rm -rf -- "$DATA_DIR/awg-src"
    # Каталог настроек — проход без чтения списка: агент и бот доходят до своих каталогов, а прочее
    # в нём (файлы службы хоста, состояние AmneziaWG) — root 0700 и 0600
    chmod 0711 "$ETC_DIR"; chmod 0700 "$CORE_CONF"
    # Владелец — рекурсивно: файлы, которые root положил в каталог части (досев, возврат снимка),
    # иначе часть не прочла бы. -h: ссылка, которую часть поставила у себя, меняет владельца сама,
    # а не файл, на который указывает
    # (метки и замок установки, которые агент не читает, лежат в каталоге службы хоста — не здесь)
    chown -R -h "$AGENT_USER:$AGENT_USER" "$AGENT_CONF" "$DATA_DIR"
    chown -R -h "$BOT_USER:$BOT_USER" "$BOT_CONF" "$BOT_DATA_DIR"
    chmod 0700 "$AGENT_CONF" "$DATA_DIR" "$BOT_CONF" "$BOT_DATA_DIR"
}

install_unit() {  # юниты трёх частей и цель; автозагрузка — служба хоста и агент
    log "ставлю systemd-юниты частей (${CORE_SERVICE}, ${AGENT_SERVICE}, ${SERVICE}) и цель ${TARGET_UNIT}…"
    # Роль у службы хоста и агента умолчания не имеет (без неё обе выходят кодом 2 и перезапускаются
    # каждые 5 с), а юниты берут её из core.env: нет роли — ни одного юнита, отказ установки здесь
    local role
    role="$(install_role 2>/dev/null)" \
        || die "роль установки не прочитана: AWG_CORE_ROLE в $CORE_ENV нет или не по форме (server или gateway) — юниты частей не записаны"
    # На шлюзе таблицу awg_gw_guard ставит юнит обвязки, и живёт она только в
    # ядре — после ребута её восстанавливает он же. Без упорядочивания агент
    # успевал сделать проверки раньше и первым сообщением после каждой
    # перезагрузки говорил «таблицы нет, шлюз открыт пользователям туннеля».
    # Агент идёт после службы хоста, а она — после обвязки: порядок держится цепочкой.
    # Wants, а не Requires: не отработавшая обвязка не должна уносить агента —
    # через него её и чинят.
    local link_after="" link_want=""
    if [[ "$role" == "gateway" ]]; then
        link_after=" awg-link-gw.service"; link_want=" awg-link-gw.service"
    fi
    # Пути хоста юнит службы хоста читает из core.env сам (EnvironmentFile=); здесь — проверка формы до
    # записи юнита. Ключа нет — у службы хоста умолчание, то же, что у core_default
    local k v
    for k in AWG_CORE_AWG_DIR AWG_CORE_DNSMASQ_CONF AWG_CORE_DNSMASQ_UNIT; do
        v="$(core_get "$k")" || v=""
        v="${v:-$(core_default "$k")}"
        core_form "$k" "$v" && continue
        case "$k" in
            AWG_CORE_DNSMASQ_UNIT) die "$k в $CORE_ENV не по форме — ожидается имя службы systemd" ;;
            *) die "$k в $CORE_ENV не по форме — ожидается полный путь из букв, цифр и знаков / _ . -" ;;
        esac
    done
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
    cat > "$CORE_UNIT_PATH" <<EOF
[Unit]
Description=AmneziaWG bot: host core
After=network-online.target${link_after}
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

[Install]
WantedBy=multi-user.target
EOF
    # Агент. Пути — явно, теми же значениями, что у службы хоста: она пишет метки в его каталог данных
    # и правит его настройки. В группе бота — строкой юнита (SupplementaryGroups=), а не основной
    # группой: каталог сокета systemd заводит с основной группой, и бот, не входящий в группу агента,
    # до сокета не дотянулся бы — группу каталогу и сокету ставит сам агент. Своего пространства
    # пользователей у агента нет: в нём все чужие uid стали бы 65534, и бота на сокете он не узнал бы.
    # Песочница: на запись — только его данные и настройки, без единой привилегии ядра, без устройств,
    # домашних каталогов, настроек ядра и своих пространств имён; файлы — только себе (UMask=0077).
    cat > "$AGENT_UNIT_PATH" <<EOF
[Unit]
Description=AmneziaWG bot: agent
After=network-online.target $CORE_SERVICE.service
Wants=network-online.target $CORE_SERVICE.service
PartOf=$TARGET_UNIT

[Service]
Type=simple
User=$AGENT_USER
SupplementaryGroups=$BOT_USER
WorkingDirectory=$INSTALL_DIR
Environment="AWG_AGENT_ROLE=$role"
Environment="AWG_AGENT_SOCK=/run/$AGENT_SERVICE/agent.sock"
Environment="AWG_AGENT_CORE_SOCK=$core_sock"
Environment="AWG_AGENT_DATA=$DATA_DIR"
Environment="AWG_AGENT_ETC=$ETC_DIR"
RuntimeDirectory=$AGENT_SERVICE
RuntimeDirectoryMode=0750
NoNewPrivileges=yes
ProtectSystem=strict
ReadWritePaths=$DATA_DIR $AGENT_CONF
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
LimitNOFILE=4096
ExecStart="$INSTALL_DIR/venv/bin/python" -m awgbot agent
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
    # Бот. ConditionPathExists: файл окружения с токеном кладёт служба хоста (в свой каталог, не в
    # каталог бота — пользователь бота не подменит его ссылкой); без файла EnvironmentFile валил бы
    # запуск, и Restart= крутил бы отказ каждые RestartSec. Условие — тихий пропуск. На автозагрузку
    # бота ставит и с неё снимает служба хоста, когда кладёт и убирает этот файл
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

[Install]
WantedBy=multi-user.target
EOF
    # Цель — для человека: перезапуск и остановка всех трёх одной командой (части связаны с ней PartOf=);
    # своей автозагрузки у неё нет — у частей своя
    cat > "$TARGET_PATH" <<EOF
[Unit]
Description=AmneziaWG bot: all parts
Wants=$CORE_SERVICE.service $AGENT_SERVICE.service $SERVICE.service
EOF
    chmod 0644 "$CORE_UNIT_PATH" "$AGENT_UNIT_PATH" "$UNIT_PATH" "$TARGET_PATH"; systemctl daemon-reload
    systemctl enable "$CORE_SERVICE" >/dev/null 2>&1 || warn "не удалось включить $CORE_SERVICE на автозагрузку"
    systemctl enable "$AGENT_SERVICE" >/dev/null 2>&1 || warn "не удалось включить $AGENT_SERVICE на автозагрузку"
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
    else
        warn "агент ($AGENT_SERVICE) не активен — journalctl -u $AGENT_SERVICE -e -o short-iso"
    fi
}
