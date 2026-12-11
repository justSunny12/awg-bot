# guardboot.sh — часть awg-bot.sh (читается при разборе, сама не запускается): загрузка таблицы защиты
# сервера (inet awg_bot_guard) при старте системы своим юнитом.
#
# Таблицу и её файл ($NFT_D_DIR/awg-bot-guard.nft) ставит служба хоста; при старте системы файл грузит
# $GUARD_UNIT_PATH — до сети, как раньше грузила служба nftables по строке include в общем
# /etc/nftables.conf. Общий файл принадлежит пакету nftables, а сама служба при старте и при обновлении
# пакета начинает со «стереть все правила хоста» (docker, ufw, fail2ban) — включённая нами, она
# подставляла бы их под стирание, а правленый файл пакета мешал бы его обновлениям. Поэтому своё — отдельно:
# в общий файл продукт не пишет (след прежних выпусков убирает), службу не включает.
#
# Шлюз (inet awg_gw_guard): таблицу и её файл ($GW_ETC_DIR/guard.nft) ставит скрипт обвязки, а юнит обвязки
# идёт после сети и аплинка — без своего загрузчика таблицы не было бы от подъёма сети до его прогона. Свой
# юнит $GW_GUARD_UNIT_PATH грузит файл до сети, как юнит сервера. Службу nftables и общий конфиг шлюза
# установка не трогает никогда — ими владеет хозяин устройства (OMV, плагин, человек).

GUARD_NFT_OFF=0                         # 1 — прогон по действию администратора: службу nftables снять с автозагрузки
GUARD_WAIT_S=30                         # с — сколько установка сервера в конце ждёт таблицу защиты в ядре

# юнит загрузки таблицы защиты сервера: `text` — только записать его текст (до общего daemon-reload
# установки, второе перечитывание systemd не нужно); без аргумента — включить, поднять, убрать след прежних
# выпусков в общем конфиге и при GUARD_NFT_OFF=1 снять службу nftables с автозагрузки
guard_unit() {
    local name="${GUARD_UNIT_PATH##*/}" file="$NFT_D_DIR/awg-bot-guard.nft" st
    if [[ "${1:-}" == "text" ]]; then
        # Порядок — как у самой службы nftables (до сети, без умолчаний, которые поставили бы юнит после
        # монтирования и базовой загрузки), и после неё: включённая чужая служба при старте сначала стирает всё,
        # и только потом наша таблица. PartOf и ReloadPropagatedFrom: остановка, перезапуск и перечитывание
        # конфига службой nftables (обновление пакета, человек) начинаются с «стереть всё» — та же операция и
        # для нас. WantedBy службы nftables: её запуск поднимает и наш юнит — после `stop` его снял PartOf, и
        # без этой связи `start` службы оставлял бы хост без таблицы. Запуск, перезапуск, перечитывание и старт
        # системы возвращают таблицу сразу. До такта службы хоста её нет в двух случаях: служба остановлена и
        # не запущена снова; первый запуск службы с загрузки системы (`enable --now` или `start`, если до того
        # она не запускалась), — она стирает всё, а наш юнит уже работает с загрузки, и его запуск пустой.
        # Файла ещё нет (таблицу не ставили) — тихий пропуск условием, а не отказ запуска
        cat > "$GUARD_UNIT_PATH" <<EOF
[Unit]
Description=AmneziaWG bot: host firewall table at boot
DefaultDependencies=no
Wants=network-pre.target
Before=network-pre.target shutdown.target
After=nftables.service
PartOf=nftables.service
ReloadPropagatedFrom=nftables.service
Conflicts=shutdown.target
ConditionPathExists=$file

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/sbin/nft -f $file
ExecReload=/usr/sbin/nft -f $file

[Install]
WantedBy=sysinit.target nftables.service
EOF
        chmod 0644 "$GUARD_UNIT_PATH"
        return 0
    fi
    systemctl enable "$name" >/dev/null 2>&1 \
        || warn "не удалось включить $name на автозагрузку — после перезагрузки таблицу защиты вернёт только служба хоста"
    # Включение — на каждой установке и обновлении: у включённого юнита оно доставляет ссылки, которых нет
    # (новая строка WantedBy в переписанном тексте), прежние не трогает.
    # Поднят сейчас — перезапуск службы nftables тянет его и до перезагрузки (PartOf действует на работающий).
    # Таблица в ядре та же, что в файле: служба хоста кладёт файл вместе с постановкой, и загрузка её не меняет.
    # На первой установке файла ещё нет — юнит поднимет служба хоста, когда впервые положит файл
    systemctl start "$name" >/dev/null 2>&1 \
        || warn "$name не загрузил таблицу защиты из $file — journalctl -u $name -e -o short-iso; таблицу вернёт служба хоста"
    # Снос чужого — только по действию администратора (его строка до него доходит): обновление, откат и
    # восстановление службу не трогают. Остановка стёрла бы все правила хоста — только автозагрузка.
    # До уборки следа в общем конфиге: она смотрит, включена ли служба, — нужно итоговое состояние
    if [[ "${GUARD_NFT_OFF:-0}" == "1" ]]; then
        st="$(systemctl is-enabled nftables.service 2>/dev/null)" || true
        if [[ "$st" == "enabled" ]]; then
            if systemctl disable nftables.service >/dev/null 2>&1; then
                warn "служба nftables снята с автозагрузки (не остановлена — остановка стёрла бы все правила): при старте системы и обновлении пакета она стирает все правила хоста; таблицу защиты грузит $name, правила из $NFT_MAIN_CONF при старте системы больше не грузятся"
            else
                warn "службу nftables не удалось снять с автозагрузки — при старте системы и обновлении пакета она стирает все правила хоста; снять: systemctl disable nftables (не останавливать)"
            fi
        fi
    fi
    guard_include_drop
    return 0
}

# След прежних выпусков в общем конфиге nftables — прочь, прочее в файле байт в байт; файла или строки нет —
# ничего. След — строка include каталога таблицы и то, что дописывалось вместе с ней: пустая строка перед ней
# (дописывание в конец; снятие убирало одну строку include, и повторная установка копила пустые строки) и
# голова файла, если его заводили с нуля. Строку include грузят и чужие файлы каталога — тогда она остаётся
guard_include_drop() {
    local conf="$NFT_MAIN_CONF" want="include \"$NFT_D_DIR/*.nft\"" body orig line t nl=0 n=0 i last=-1 hit=0
    local tmp out="" f others="" sum pkg same="" st
    local -a lines drop
    [[ -e "$conf" ]] || return 0
    # ссылка (конфиг ведёт система управления конфигурацией): правится цель, ссылка остаётся ссылкой
    if [[ -L "$conf" ]]; then conf="$(readlink -f "$conf" 2>/dev/null)" || conf=""; fi
    [[ -n "$conf" && -f "$conf" ]] || return 0
    # Файл — в переменную целиком с хвостовым переводом строки (x не даёт подстановке его срезать):
    # построчный разбор сохраняет и отсутствие перевода строки в конце, и пробелы в чужих строках
    body="$(cat -- "$conf" 2>/dev/null; printf x)" || return 0
    body="${body%x}"; orig="$body"
    while [[ -n "$body" ]]; do
        if [[ "$body" == *$'\n'* ]]; then
            line="${body%%$'\n'*}"; body="${body#*$'\n'}"; nl=1
        else
            line="$body"; body=""; nl=0
        fi
        t="${line#"${line%%[![:space:]]*}"}"; t="${t%"${t##*[![:space:]]}"}"
        lines[n]="$line"; drop[n]=0
        if [[ "$t" == "$want" ]]; then drop[n]=1; hit=1; fi
        [[ -z "$t" ]] || last=$n
        n=$((n + 1))
    done
    [[ "$hit" -eq 1 ]] || return 0
    for f in "$NFT_D_DIR"/*.nft; do
        [[ -e "$f" && "${f##*/}" != "awg-bot-guard.nft" ]] || continue
        others="${others:+$others, }${f##*/}"
    done
    if [[ -n "$others" ]]; then
        warn "строка include каталога $NFT_D_DIR оставлена в $NFT_MAIN_CONF: по ней при старте системы грузятся и другие файлы каталога — $others"
        return 0
    fi
    if [[ "${drop[last]}" -eq 1 ]]; then        # наша строка — последняя непустая: её дописывали в конец
        i=$((last - 1))
        while [[ "$i" -ge 0 ]]; do
            t="${lines[i]#"${lines[i]%%[![:space:]]*}"}"
            [[ -z "$t" || "${drop[i]}" -eq 1 ]] || break
            drop[i]=1; i=$((i - 1))
        done
    fi
    for ((i = 0; i < n; i++)); do
        [[ "${drop[i]}" -eq 1 ]] || out="$out${lines[i]}"$'\n'
    done
    # последняя строка файла осталась и была без перевода строки — так и остаётся
    if [[ "${drop[n - 1]}" -eq 0 && "$nl" -eq 0 ]]; then out="${out%$'\n'}"; fi
    # файл целиком — заведённый прежним выпуском с нуля: его не было, нет и теперь. Включённая служба nftables
    # без файла падала бы при старте — тогда остаётся голова, загрузка пустого набора правил
    st=""
    [[ "$orig" != "#!/usr/sbin/nft -f"$'\n\n'"$want"$'\n' ]] \
        || st="$(systemctl is-enabled nftables.service 2>/dev/null)" || true
    if [[ "$orig" == "#!/usr/sbin/nft -f"$'\n\n'"$want"$'\n' && "$conf" == "$NFT_MAIN_CONF" && "$st" != "enabled" ]]; then
        if rm -f -- "$conf"; then
            log "убран $conf: его целиком заводили прежние выпуски ради строки include каталога $NFT_D_DIR"
        else
            warn "строка include каталога $NFT_D_DIR не убрана из $NFT_MAIN_CONF — убери её руками"
        fi
        return 0
    fi
    # копия с теми же владельцем и режимом, затем переименование в том же каталоге: файл пакета ни в какой
    # момент не остаётся наполовину записанным
    tmp="$conf.awg-bot.$$"
    if cp -p -- "$conf" "$tmp" 2>/dev/null && printf '%s' "$out" > "$tmp" && mv -f -- "$tmp" "$conf"; then
        # сверка с пакетом — только для строки: решения по ней не принимаются
        sum="$(md5sum < "$conf" 2>/dev/null)" || sum=""
        pkg="$(dpkg-query -W --showformat='${Conffiles}\n' nftables 2>/dev/null)" || pkg=""
        pkg="$(printf '%s\n' "$pkg" | awk -v f="$NFT_MAIN_CONF" '$1 == f { print $2 }')" || pkg=""
        [[ -z "${sum%% *}" || "${sum%% *}" != "$pkg" ]] || same="; файл снова совпадает с пакетным"
        log "из $NFT_MAIN_CONF убрана строка include каталога $NFT_D_DIR: таблицу защиты при загрузке грузит ${GUARD_UNIT_PATH##*/}$same"
    else
        rm -f -- "$tmp"
        warn "строка include каталога $NFT_D_DIR не убрана из $NFT_MAIN_CONF — убери её руками"
    fi
    return 0
}

# Установка сервера в конце: таблица защиты в ядре. Её ставит служба хоста по слову агента — после запуска
# агента до неё ещё секунды, и установка, вышедшая раньше, оставляла бы хост без таблицы на это время. Не
# дождались за GUARD_WAIT_S — строка, установка доходит до конца: таблицу вернёт такт службы хоста.
# nft — по PATH; под su без «-» в PATH нет /usr/sbin — тогда путь, которым таблицу грузит юнит
guard_wait() {
    local nft="nft" n=0
    command -v nft >/dev/null 2>&1 || nft="${NFT_SBIN:-/usr/sbin/nft}"
    "$nft" list table inet awg_bot_guard >/dev/null 2>&1 && return 0
    log "жду таблицу защиты хоста (awg_bot_guard) в ядре — до $GUARD_WAIT_S с…"
    while ! "$nft" list table inet awg_bot_guard >/dev/null 2>&1; do
        if (( n >= GUARD_WAIT_S )); then
            warn "таблицы защиты хоста (awg_bot_guard) в ядре нет и через $GUARD_WAIT_S с — её ставит служба хоста: journalctl -u $CORE_SERVICE -e -o short-iso"
            return 0
        fi
        sleep 1; n=$((n + 1))
    done
    ok "таблица защиты хоста (awg_bot_guard) в ядре"
    return 0
}

# юнит загрузки таблицы защиты шлюза: `text` — только записать его текст (до общего daemon-reload установки);
# без аргумента — включить на автозагрузку
gw_guard_unit() {
    local name="${GW_GUARD_UNIT_PATH##*/}" file="$GW_ETC_DIR/guard.nft" nft="${NFT_SBIN:-/usr/sbin/nft}"
    if [[ "${1:-}" == "text" ]]; then
        # Порядок и связь со службой nftables — как у юнита сервера: на OMV она выключена, но включит её
        # человек или плагин — её старт с конфигом пакета (flush ruleset) стирает всё раньше нашей загрузки;
        # её перезапуск и `reload` с таким конфигом снова стирают всё, а без flush ruleset наша таблица стоит,
        # и перезагрузка файла лишь возвращает наборы к прошлому прогону обвязки до такта сверки агента. Её
        # запуск поднимает и наш юнит (WantedBy) — после `stop` его снял PartOf. Остаток, как у сервера: служба
        # остановлена и не запущена снова; первый запуск службы с загрузки системы (на OMV — обычный случай:
        # `enable --now` или `start`, если до того она не запускалась), — таблицы нет до ближайшего такта
        # монитора агента шлюза: он видит пропажу и перевыставляет обвязку (перезапуск её юнита) — обычно за
        # несколько минут, но не чаще раза в 10 минут.
        # Саму службу юнит не включает, не останавливает и не перезапускает: ссылка в её .wants лишь
        # тянет наш юнит, когда службу поднимает её хозяин.
        # Файла нет (обвязку ещё не ставили или сняли) или nft не там, где его ищет юнит (пол шлюза берёт nft
        # по PATH), — тихий пропуск условием, а не отказ запуска на каждой загрузке
        cat > "$GW_GUARD_UNIT_PATH" <<EOF
[Unit]
Description=AmneziaWG bot: gateway firewall table at boot
DefaultDependencies=no
Wants=network-pre.target
Before=network-pre.target shutdown.target
After=nftables.service
PartOf=nftables.service
ReloadPropagatedFrom=nftables.service
Conflicts=shutdown.target
ConditionPathExists=$file
ConditionFileIsExecutable=$nft

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=$nft -f $file
ExecReload=$nft -f $file

[Install]
WantedBy=sysinit.target nftables.service
EOF
        chmod 0644 "$GW_GUARD_UNIT_PATH"
        return 0
    fi
    # Только автозагрузка, без подъёма сейчас: таблица в ядре новее файла — её наборы ведёт служба хоста по
    # слову агента, и загрузка файла откатила бы их до прошлого прогона обвязки. Поднимает юнит скрипт обвязки
    # сразу после своей загрузки таблицы (тогда файл равен ядру), иначе — следующий старт системы. Включение —
    # на каждой установке и обновлении: у включённого юнита оно доставляет недостающие ссылки переписанного текста
    systemctl enable "$name" >/dev/null 2>&1 \
        || warn "не удалось включить $name на автозагрузку — после перезагрузки таблицу защиты шлюза вернёт только юнит обвязки, уже после подъёма сети"
    [[ -x "$nft" ]] \
        || warn "программы $nft нет — ранней загрузки таблицы защиты шлюза при старте системы не будет: таблицу вернёт юнит обвязки, уже после подъёма сети"
    return 0
}
