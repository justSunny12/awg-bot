# install/lib/prevhost.sh — часть awg-bot.sh: то, что возврат на прежнюю версию
# приводит в соответствие с возвращёнными базой и настройками, кроме них самих.
#
# Не запускается сам: awg-bot.sh читает его при разборе вслед за rollback.sh;
# зовут его функции снимка и возврата (prev_data_copy, prev_data_stage, prev_data_put) —
# значит, всё здесь работает и в `awg-bot rollback`, и в возврате сторожем
# обновления, и в откате набора, и в ловушке второй половины обновления.
# Копии юнитов приложения и пары выпуска, которые едут с прежним кодом
# (.prev-units, .prev-release), — тоже здесь.
#
# База и настройки «на момент обновления» знают пиров, линки и порты того
# времени. Без остального хоста в том же виде прежняя версия после возврата
# удалила бы устройства, заведённые позже («неизвестный пир» — в карантин,
# «пропавший» — прочь из базы), приняла бы сессии шлюзов на ключах, которых у
# шлюзов уже нет, и построила бы фильтр SSH-доступа по порту, который sshd
# больше не слушает. Поэтому:
#
#   конфиги AWG     каталог конфигов (AWG_CORE_AWG_DIR в core.env, обеим ролям:
#                   у шлюза в нём аплинк и линк) целиком и выданные стороны линков шлюзов
#                   на сервере ($GW_SIDES_DIR/gw-awglink*.conf*) — в снимке; возврат
#                   кладёт на место и убирает лишнее только у конфигов продукта
#                   (перечень снимка и заведённые после него, prev_own_load); чужие
#                   конфиги каталога, их юниты и интерфейсы не трогает и называет строкой.
#                   Модели своих интерфейсов сервера у службы хоста ($CORE_STATE_DIR/iface)
#                   уходят вместе с заменой конфигов: прежняя служба хоста примет файлы.
#                   Снимок без перечня (OWNS=1) — конфиги AWG не возвращаются вовсе.
#   юниты, ядро     юниты интерфейсов и интерфейсы в ядре — соседняя часть
#                   previfaces.sh.
#   порт sshd       на сервере: sshd откат не трогает, а в возвращённые
#                   настройки (network.ssh_port в agent/network.yaml) пишется порт, который sshd
#                   слушает по факту (портов несколько и настроенного среди
#                   них нет — наименьший, строка называет все), — модулем
#                   файлов настроек агента возвращённого кода.
#                   Шлюз следует за фактическим портом сам.
#
# Файлы настроек хоста, которыми владеет продукт, — соседняя часть prevetc.sh.
#
# В meta снимка: AWGDIR=<каталог конфигов AWG>, OWNS=1 и «OWN=<имя>» на каждый конфиг
# продукта в каталоге, GWSIDES=1 (стороны шлюзов сняты),
# по строке «UNIT=<юнит> <включён 0|1> <активен 0|1>» на каждый включённый или
# активный юнит, IFUPS=1 (ядро спрошено) и по строке «IFUP=<имя>» на каждый
# интерфейс каталога, стоявший в ядре. AWGDIR несёт каждый снимок (нет — снимок
# не принимается, prev_data_verify). Снимок без IFUPS (на хосте не было ip) — без
# снятия интерфейсов по ядру; что возврат делает с юнитами по такому снимку — в
# шапке previfaces.sh.

prev_code_py() {  # prev_code_py АРГУМЕНТЫ… — Python окружения установки над её кодом, с путями этой установки
    ( cd "$INSTALL_DIR" \
        && export AWG_BOT_ETC_DIR="$ETC_DIR" AWG_BOT_DATA_DIR="$DATA_DIR" \
        && ./venv/bin/python "$@" )
}
prev_code_py_agent() {  # prev_code_py_agent АРГУМЕНТЫ… — то же от пользователя агента (его нет — от root) с пределом времени
    # Настройки и база — агента: запись root (временный файл и переименование) оставила бы файл root 0600,
    # и агент его больше не прочёл бы; открытие root'ом пошло бы по ссылке на месте файла и повисло бы на FIFO
    ( cd "$INSTALL_DIR" \
        && export AWG_BOT_ETC_DIR="$ETC_DIR" AWG_BOT_DATA_DIR="$DATA_DIR" \
        && part_run "$(part_owner "$DATA_DIR/bot.db")" timeout 30 ./venv/bin/python "$@" )
}

# ── каталог конфигов AWG ─────────────────────────────────────────────────────
prev_data_dir_ok() {  # prev_data_dir_ok КАТАЛОГ — 0: путь по форме и не каталог самой системы
    # В каталог от root кладутся файлы и из него убирается лишнее: путь не по
    # форме или в каталог системы — не каталог конфигов, что бы ни говорили настройки
    [[ "$1" =~ ^(/[A-Za-z0-9._+@-]+)+$ && ! "$1" =~ (^|/)\.\.?(/|$) ]] || return 1
    case "$1" in
        /etc/amnezia/*|/etc/wireguard|/etc/wireguard/*) ;;
        /etc/*|/usr/*|/bin/*|/sbin/*|/lib*|/boot/*|/proc/*|/sys/*|/dev/*|/root|/root/*|/etc|/usr|/bin|/sbin|/boot|/proc|/sys|/dev)
            return 1 ;;
    esac
    return 0
}

prev_data_awg_dir() {  # каталог конфигов AWG этой установки → stdout; 1 — в настройках он не по форме
    local d
    # обеим ролям — каталог службы хоста: у шлюза она держит в нём линк и аплинк
    d="$(core_get AWG_CORE_AWG_DIR)" || d=""
    d="${d:-$AWG_CONF_DEFAULT}"
    prev_data_dir_ok "$d" || return 1
    printf '%s' "$d"
}

# ── конфиги продукта в каталоге AWG ──────────────────────────────────────────
# В каталоге AWG лежат и чужие конфиги (туннель администратора, другой VPN): возврат кладёт, убирает и
# приводит к снимку только конфиги продукта. Признак — тот же, по которому их ведёт сам продукт: модель
# интерфейса у службы хоста (конфиг без модели служба хоста не трогает), имя линка по шаблону (слоты и
# прежние выпуски), у сервера — его интерфейс из настроек агента (awg.interface), у шлюза — интерфейсы его
# обвязки: линк и аплинк из юнита обвязки и итога её прогона.
# Снимок пишет перечень на свой момент (OWNS=1 и OWN=<имя>); возврат берёт его вместе с конфигами продукта,
# заведёнными после снимка, — по тому же признаку на момент возврата.
PREV_OWN=" "              # ответ prev_own_load: имена конфигов продукта для возврата

prev_own_is() {  # prev_own_is ИМЯ [ИНТЕРФЕЙС_СЕРВЕРА] — 0: конфиг <ИМЯ>.conf ведёт продукт (по хосту сейчас)
    local n="$1" re u f
    [[ "$n" =~ ^[A-Za-z0-9_.-]{1,15}$ ]] || return 1
    if [[ "$n" =~ ^awg(link|pair|rsv|q)[A-Za-z0-9_.-]*$ ]]; then return 0; fi
    if [[ -f "$CORE_STATE_DIR/iface/$n.json" ]]; then return 0; fi
    # Интерфейс сервера из настроек — свой и без модели: возврат по снимку и восстановление копии снимают
    # модели, а новая появляется лишь с первой операцией агента над интерфейсом. Без этого снос после
    # такого возврата назвал бы интерфейс с пирами пользователей чужим и оставил бы его поднятым
    if [[ -n "${2:-}" && "$n" == "$2" ]]; then return 0; fi
    re="${n//./\\.}"
    for u in $IFACE_FIXED_UNITS; do
        f="${UNIT_PATH%/*}/$u"
        [[ -f "$f" ]] || continue
        # линк — строкой Environment=…_IF=, аплинк — зависимостью от его юнита awg-quick@
        if grep -qE -e "^Environment=\"?[A-Z_]*_IF=$re\"?[[:space:]]*\$" \
               -e "(^|[[:space:]=])awg-quick@$re\.service([[:space:]]|\$)" "$f" 2>/dev/null; then
            return 0
        fi
    done
    grep -qx "UPLINK_IF=$re" "$GW_ETC_DIR/gateway.status" 2>/dev/null
}

prev_own_list() {  # prev_own_list КАТАЛОГ → имена конфигов продукта в каталоге, по строке
    local n main=""
    # интерфейс сервера из настроек (prev_own_is) — одним чтением на перечень, не на каждое имя
    if [[ "$(install_role 2>/dev/null)" == "server" ]]; then
        main="$(yaml_get_in "$AGENT_CONF/network.yaml" awg interface)"
    fi
    iface_conf_names "$1" | while IFS= read -r n; do
        if prev_own_is "$n" "$main"; then printf '%s\n' "$n"; fi
    done
}

prev_own_load() {  # prev_own_load КАТАЛОГ → PREV_OWN: перечень снимка и конфиги продукта в каталоге сейчас
    local line n
    PREV_OWN=" "
    while IFS= read -r line; do
        case "$line" in OWN=*) n="${line#OWN=}" ;; *) continue ;; esac
        # перечень — из meta, sha256 её не покрывает: в имена файлов и юнитов идёт только имя по форме
        [[ "$n" =~ ^[A-Za-z0-9_.-]{1,15}$ ]] || continue
        PREV_OWN="$PREV_OWN$n "
    done < "$PREV_DATA/meta"
    # Найденные по хосту прежним проходом — из журнала возврата: признаки шлюза (юнит обвязки, итог её прогона)
    # снимает сам возврат (iface_gw_unsnapped_drop), и доводке после обрыва их по хосту уже не найти
    while IFS= read -r n; do
        [[ "$n" =~ ^[A-Za-z0-9_.-]{1,15}$ && "$PREV_OWN" != *" $n "* ]] || continue
        PREV_OWN="$PREV_OWN$n "
    done <<< "$(prev_return_lines own)"
    while IFS= read -r n; do
        [[ -n "$n" && "$PREV_OWN" != *" $n "* ]] || continue
        PREV_OWN="$PREV_OWN$n "
        prev_return_note own "$n"
    done <<< "$(prev_own_list "$1")"
    return 0
}

prev_own_has() { [[ "$PREV_OWN" == *" $1 "* ]]; }   # prev_own_has ИМЯ — 0: имя в перечне prev_own_load

prev_own_file() {  # prev_own_file ФАЙЛ — 0: файл каталога AWG — конфиг продукта (<имя>.conf) или его хвост (<имя>.conf.*)
    local b="${1##*/}" n
    case "$b" in
        .strip.*) return 0 ;;                       # срез iface_syncconf, оставленный оборванным возвратом
        .*.conf.*.tmp) n="${b#.}"; prev_own_has "${n%%.conf.*}" ;;   # недописанный конфиг службы хоста
        *.conf) prev_own_has "${b%.conf}" ;;
        *.conf.*) prev_own_has "${b%%.conf.*}" ;;
        *) return 1 ;;
    esac
}

prev_own_models_drop() {  # prev_own_models_drop «НЕ ЛЁГШИЕ» — модели своих интерфейсов сервера — прочь; 1 — не все
    # Вместе с заменой конфигов: прежняя служба хоста на старте переписала бы вернувшийся конфиг по нынешней
    # модели (пиры, заведённые после снимка, — снова в файле). Модели нет — она примет файл целиком. Конфиг,
    # который не лёг (на месте нынешний), остаётся при своей модели; у линков моделей нет
    local n f rc=0
    for n in $PREV_OWN; do
        [[ ! "$n" =~ ^awg(link|pair|rsv|q) && " $1 " != *" $n "* ]] || continue
        f="$CORE_STATE_DIR/iface/$n.json"
        if [[ -e "$f" || -L "$f" ]]; then rm -f "$f" || rc=1; fi
    done
    return "$rc"
}

prev_own_changed() {  # prev_own_changed «ИМЯ КАК…» → только строки конфигов продукта
    local n how
    while read -r n how; do
        if [[ -n "$n" ]] && prev_own_has "$n"; then printf '%s %s\n' "$n" "$how"; fi
    done <<< "$1"
}

prev_own_foreign() {  # prev_own_foreign КАТАЛОГ — чужие конфиги, оставленные возвратом, — одной строкой
    local f b list=""
    for f in "$1"/*.conf; do
        [[ -f "$f" ]] || continue
        b="${f##*/}"; b="${b%.conf}"
        prev_own_has "$b" || list="${list:+$list }$b"
    done
    if [[ -n "$list" ]]; then log "конфиги AWG, которые ведёт не awg-bot, возврат не трогал: $list"; fi
    return 0
}

# ── юниты приложения рядом с прежним кодом ───────────────────────────────────
# Снимок данных бывает только при переходе через версию совместимости и шаге
# схемы базы, а юниты приложения (prev_data_units) новая версия переписывает
# при любом обновлении. Поэтому вторая половина каждого обновления кладёт их
# копию в каталог прежнего кода ($PREV_UNITS): копия едет вместе с ним (.prev-code → .hold-code → code/
# снимка), и откат кода без снимка возвращает её. Юнита, которого в копии нет,
# у прежней версии не было: с автозагрузки и прочь, как при возврате снимка.
# Каталога нет (код отодвигал скрипт без этого правила) — юниты не трогаются.
PREV_UNITS=".prev-units"
UNITS_CHANGED=0
# 1 — код идёт из запуска службы хоста (ExecStartPre: сторож на старте, отметка второй половины, доводка
# прерванного восстановления). Юнит службы хоста, которого у прежней версии не было, только снимается с
# автозагрузки: сам он сейчас исполняет ExecStartPre, и удалённый из-под него файл systemd помнил бы как
# «not-found failed»; запуск без своего кода выходит сам (код 78). Прочие такие юниты убираются, как вне запуска. Юнит интерфейса, который уже запускается, не ждётся,
# прогон обвязки шлюза не ждётся вовсе (previfaces.sh); доводка восстановления службу хоста не
# останавливает, а части поднимает не дожидаясь (restoreswap.sh). Читается с умолчанием `${IN_CORE_START:-0}`:
# стенды собирают функции без верхнего уровня частей.
IN_CORE_START=0

prev_units_put() {  # prev_units_put КАТАЛОГ — юниты приложения из КАТАЛОГА на место (которого там нет — с автозагрузки и прочь); UNITS_CHANGED=1 — что-то сменилось; 1 — легло не всё
    local u name rc=0
    UNITS_CHANGED=0
    for u in $(prev_data_units); do
        name="$(basename "$u")"
        if [[ -f "$1/$name" ]]; then
            if ! cmp -s "$1/$name" "$u"; then UNITS_CHANGED=1; fi
            cp -a "$1/$name" "$u" || rc=1
        elif [[ -f "$u" ]]; then
            # у прежней версии такого юнита не было: с автозагрузки и прочь —
            # иначе он поднимался бы при загрузке над кодом, который его не знает
            UNITS_CHANGED=1
            systemctl disable "$name" 2>/dev/null || true
            # файл оставляется только юниту самой службы хоста — он и исполняет этот запуск; прочие убираются,
            # иначе следующее обновление взяло бы оставленный файл за юнит прежней версии
            if [[ "${IN_CORE_START:-0}" == "1" && "$u" == "$CORE_UNIT_PATH" ]]; then
                log "юнит $name снят с автозагрузки — у прежней версии его нет (файл оставлен: возврат идёт из запуска службы)"
            else
                rm -f "$u"
            fi
        fi
    done
    return "$rc"
}

prev_units_save() {  # prev_units_save КАТАЛОГ_КОДА — копия юнитов приложения в каталог прежнего кода; не легла — откат юнитов не тронет
    local code="$1" stage
    [[ -n "$code" && -d "$code" ]] || return 0
    stage="$code/$PREV_UNITS.part"
    rm -rf "$stage" "${code:?}/$PREV_UNITS"
    # частичная копия хуже никакой: юнит, не успевший лечь, откат счёл бы лишним
    # и снял с автозагрузки — поэтому копия ложится целиком переименованием
    if ( umask 077
         mkdir -p "$stage" || exit 1
         for u in $(prev_data_units); do
             if [[ -f "$u" ]]; then cp -a "$u" "$stage/" || exit 1; fi
         done ) && mv "$stage" "$code/$PREV_UNITS"; then
        return 0
    fi
    rm -rf "$stage" "${code:?}/$PREV_UNITS"
    warn "юниты прежней версии не сохранены рядом с её кодом — откат без снимка данных их не вернёт"
    return 0
}

prev_units_restore() {  # prev_units_restore КАТАЛОГ_КОДА [nounits] — юниты из копии в КАТАЛОГЕ_КОДА (restore_prev_code зовёт с каталогом установки, куда копия переехала с кодом); копия — прочь в любом случае
    local dir="$1/$PREV_UNITS"
    rm -rf "$dir.part"                         # остаток оборванной копии — не копия и не код
    [[ -d "$dir" ]] || return 0
    if [[ "${2:-}" != "nounits" ]]; then
        prev_units_put "$dir" || warn "юниты прежней версии вернулись не все — проверь $(dirname "$UNIT_PATH")"
        if [[ "$UNITS_CHANGED" -eq 1 ]]; then systemctl daemon-reload 2>/dev/null || true; fi
    fi
    # копия — не код: в каталоге установки она не остаётся
    rm -rf "$dir"
    return 0
}

# ── пара выпуска рядом с прежним кодом ───────────────────────────────────────
# Пару выпуска ($INSTALL_DIR/.release: архив, подпись, version) обновление
# заменяет парой новой версии, а с кодом она не ездит: возврат кода снимает
# пару снятой версии, и без копии набор шлюза (gw-kit) был бы недоступен до
# следующего обновления. Поэтому вторая половина обновления до замены пары
# кладёт копию прежней в каталог прежнего кода ($PREV_RELEASE): она едет с ним
# тем же путём, что и копия юнитов (.prev-code → .hold-code → code/ снимка), и
# любой возврат кода кладёт её на место. Снимок данных пары не держит — со
# снимком источник тот же. Каталога нет (пары не было или код отодвигал
# скрипт без этого правила) — пары после возврата нет, как прежде.
PREV_RELEASE=".prev-release"

prev_release_save() {  # prev_release_save КАТАЛОГ_КОДА — копия пары выпуска прежней версии в каталог её кода; не легла — откат пару не вернёт
    local code="$1" rel="$INSTALL_DIR/.release" stage ver
    [[ -n "$code" && -d "$code" ]] || return 0
    # шлюз пары не держит (наборы собирает сервер AWG): копия вернула бы её откатом
    if is_gateway_role; then return 0; fi
    stage="$code/$PREV_RELEASE.part"
    rm -rf "$stage" "${code:?}/$PREV_RELEASE"
    ver="$(tree_version "$code")"
    # пара другой версии (её запись в прошлый раз сорвалась) прежнему коду не годится — возвращать нечего
    [[ -n "$ver" && -f "$rel/version" && "$(head -n1 "$rel/version" 2>/dev/null)" == "$ver" ]] || return 0
    # копия ложится целиком переименованием: обрыв посреди не оставит полупары, которую возврат счёл бы годной.
    # Жёсткими ссылками — места не берёт: release_keep и release_drop файлы пары не правят, а заменяют
    # каталог целиком, и ссылки копии держат прежние байты. Другая файловая система — обычной копией
    if ( umask 077
         cp -al "$rel" "$stage" 2>/dev/null || { rm -rf "$stage"; cp -a "$rel" "$stage"; } ) \
       && mv "$stage" "$code/$PREV_RELEASE"; then
        return 0
    fi
    rm -rf "$stage" "${code:?}/$PREV_RELEASE"
    warn "пара выпуска прежней версии не сохранена рядом с её кодом — после отката набора шлюза не будет до следующего обновления"
    return 0
}

prev_release_restore() {  # prev_release_restore КАТАЛОГ — пара к коду на месте: копия его версии из КАТАЛОГА (restore_prev_code зовёт с каталогом установки, куда копия переехала с кодом) — поверх, пара чужой версии — прочь; копия — прочь в любом случае
    # Повторяема: доводка возврата по журналу зовёт её снова — копия, уже ставшая парой,
    # второй раз не кладётся, пара версии кода не снимается; обрыв между уборкой пары и
    # переименованием копии доводка доделывает
    local copy="$1/$PREV_RELEASE" rel="$INSTALL_DIR/.release" ver
    rm -rf "$1/$PREV_RELEASE.part"
    ver="$(tree_version "$INSTALL_DIR")"
    if [[ -z "$ver" ]]; then
        # чьей версии пара годна, не узнать: ни пару, ни копию не трогать — решит следующее обновление
        if [[ -e "$rel" || -e "$copy" ]]; then warn "версия вернувшегося кода не прочитана — пара выпуска не тронута"; fi
        return 0
    fi
    if [[ -d "$copy" && "$(head -n1 "$copy/version" 2>/dev/null)" == "$ver" ]]; then
        # копия — та самая пара, которой ставился вернувшийся код: ложится поверх любой, в том
        # числе пары того же номера (выпуск, перевыпущенный под тем же номером, — другой архив)
        if rm -rf "$rel" && mv "$copy" "$rel"; then
            log "пара выпуска v$ver вернулась на место — набор шлюза собирается из неё"
            return 0
        fi
        warn "пара выпуска v$ver не вернулась на место — набора шлюза не будет до следующего обновления"
    elif [[ -d "$copy" ]]; then
        warn "пара выпуска рядом с прежним кодом — не его версии: не возвращена, набора шлюза не будет до следующего обновления"
    fi
    # пара, чья версия не читается или не та, — снятой версии или остаток оборванной уборки: набору не годится
    if [[ -e "$rel" && "$(head -n1 "$rel/version" 2>/dev/null)" != "$ver" ]]; then
        rm -rf "$rel"
    fi
    # копия — не код: в каталоге установки она не остаётся
    rm -rf "$copy"
    return 0
}

# ── порт sshd на сервере ─────────────────────────────────────────────────────
# Каталог разделения привилегий sshd ($SSHD_RUN_DIR, глобальная awg-bot.sh) заводит юнит службы
# (RuntimeDirectory=sshd), с остановкой службы он уходит, и без него `sshd -T` падает. Читается с умолчанием:
# стенды собирают функции без верхнего уровня

sshd_is_real() {  # sshd_is_real PID — 0: процесс — настоящий sshd: его бинарь и действующий uid 0
    # Имя процесса выставляет кто угодно, исполняемый файл и uid root — нет: как у службы хоста
    local exe uid
    exe="$(readlink "$PROC_DIR/$1/exe" 2>/dev/null || true)"; exe="${exe% (deleted)}"
    [[ "${exe##*/}" == "sshd" ]] || return 1
    # строка `Uid:` — реальный, действующий, сохранённый, файловый; нужен второй
    uid="$(awk '$1 == "Uid:" { print $3; exit }' "$PROC_DIR/$1/status" 2>/dev/null || true)"
    [[ "$uid" == "0" ]]
}

sshd_socket_ports() {  # вывод `ss -Hltnp` со stdin → порты сокетов, которые держит настоящий sshd, по строке
    local line pid rest held re='\("sshd",pid=([0-9]+)[,)]'
    while IFS= read -r line; do
        held=1; rest="$line"
        # держателей у сокета бывает несколько: в счёт идёт любой настоящий sshd среди них
        while [[ "$rest" =~ $re ]]; do
            pid="${BASH_REMATCH[1]}"; rest="${rest#*\(\"sshd\",pid=$pid}"
            if sshd_is_real "$pid"; then held=0; break; fi
        done
        if [[ "$held" -eq 0 ]]; then printf '%s\n' "$line" | awk '{ n = split($4, a, ":"); print a[n] }'; fi
    done
}

sshd_unit_up() {  # sshd_unit_up «ВЫВОД systemctl show» — 0: ssh.socket запущен или включён
    # те же состояния, при которых `systemctl is-active` / `is-enabled` отвечают нулём
    printf '%s\n' "$1" | awk -F= '($1 == "ActiveState" && $2 ~ /^(active|reloading)$/) ||
        ($1 == "UnitFileState" && $2 ~ /^(enabled|enabled-runtime|alias|static|indirect|generated|transient)$/) { up = 1 }
        END { exit !up }'
}

sshd_unit_ports() {  # sshd_unit_ports «ВЫВОД systemctl show» «ВЫВОД ss» → порты ssh.socket, которые держит systemd, по строке
    # Адреса `Listen` юнита — его конфиг (после daemon-reload он мог ещё не встать): в счёт идёт только порт,
    # который в `ss` держит процесс 1 (имя `systemd` выставляет кто угодно, номер 1 — нет)
    local want line p re='\("[^"]*",pid=1[,)]'
    want="$(printf '%s\n' "$1" \
        | awk '$1 ~ /^Listen=/ && $2 == "(Stream)" { n = split($1, a, ":"); p = a[n]; sub(/%.*/, "", p); print p }' \
        | { grep -E '^[0-9]{1,5}$' || true; } | sort -un)" || want=""
    [[ -n "$want" ]] || return 0
    while IFS= read -r line; do
        [[ "$line" =~ $re ]] || continue
        p="$(printf '%s\n' "$line" | awk '{ n = split($4, a, ":"); print a[n] }')"
        if grep -qx -- "$p" <<< "$want"; then printf '%s\n' "$p"; fi
    done <<< "$2"
}

sshd_ports_fact() {  # порты, которые sshd слушает по факту, по строке; 1 — не узнать
    # Правило службы хоста: сокеты настоящего sshd; их нет, а ssh.socket запущен или включён — порты юнита
    # сокета, которые держит процесс 1 (сокет держит systemd, не sshd); и их нет — `sshd -T`. Пока ssh.service
    # не запущен, каталога /run/sshd нет, и на Ubuntu 24.04 `sshd -T` падает: перед ним каталог заводится, как
    # его завёл бы юнит службы (0755, root); уже есть — не трогается. Отказ `ss` или `systemctl show` — «не
    # узнать», как у службы хоста. Пусто — тоже «не узнать»: порт для настроек нужен, «sshd не запущен» его не даёт
    local out show ports="" run="${SSHD_RUN_DIR:-/run/sshd}"
    command -v ss >/dev/null 2>&1 || return 1
    out="$(ss -Hltnp 2>/dev/null)" || return 1
    ports="$(printf '%s\n' "$out" | sshd_socket_ports | { grep -E '^[0-9]{1,5}$' || true; } | sort -un)" || ports=""
    if [[ -z "$ports" ]]; then
        show="$(systemctl show -p ActiveState -p UnitFileState -p Listen ssh.socket 2>/dev/null)" || return 1
        if sshd_unit_up "$show"; then
            ports="$(sshd_unit_ports "$show" "$out" | { grep -E '^[0-9]{1,5}$' || true; } | sort -un)" || ports=""
            if [[ -z "$ports" ]]; then
                if [[ ! -e "$run" && ! -L "$run" ]]; then mkdir -m 0755 "$run" 2>/dev/null || true; fi
                ports="$( { sshd -T 2>/dev/null || true; } | awk '$1 == "port" && $2 ~ /^[0-9]+$/ { print $2 }' \
                    | { grep -E '^[0-9]{1,5}$' || true; } | sort -un)" || ports=""
            fi
        fi
    fi
    [[ -n "$ports" ]] || return 1
    printf '%s\n' "$ports"
}

prev_data_sshd_port() {  # после возврата данных: порт sshd в возвращённых настройках сервера — по факту; отказ — предупреждение
    # Порт сменили после обновления: в настройках на момент снимка он прежний,
    # и прежняя версия построила бы фильтр SSH-доступа по нему — вход закрыт.
    if is_gateway_role || [[ ! -f "$AGENT_CONF/network.yaml" ]]; then return 0; fi
    local want ports fact
    # чтение и запись — модулем файлов настроек агента возвращённого кода по объявлению порта:
    # путь ключа в файле и форму значения знает он, а не этот скрипт
    want="$(prev_code_py_agent -c 'import sys
from awgbot.agent.firewall.model import SSH_PORT
from awgbot.agent.kernel.conf import Files
files = Files(sys.argv[1])
files.declare((SSH_PORT,))
print(files.files().get(SSH_PORT.file, {}).get(SSH_PORT.key, ""))' "$ETC_DIR" 2>/dev/null)" || want=""
    want="${want%%$'\n'*}"
    [[ "$want" =~ ^[0-9]{1,5}$ ]] || want=22
    if ! ports="$(sshd_ports_fact)"; then
        warn "порт sshd по факту не узнан — в возвращённых настройках остался порт $want: сверь его с sshd, прежде чем включать фильтр SSH-доступа"
        return 0
    fi
    # без конвейеров в grep -q и head: под pipefail их ранний выход роняет писателя
    if grep -qx "$want" <<< "$ports"; then return 0; fi
    fact="${ports%%$'\n'*}"
    # Портов несколько — пишется наименьший, а строка называет все: выбор сделан
    # за человека, и он должен видеть, из чего (22 рядом с портом администратора)
    local all="" p
    while IFS= read -r p; do
        if [[ -n "$p" ]]; then all="${all:+$all, }$p"; fi
    done <<< "$ports"
    # запись — тем же модулем: файл остаётся таким, каким его пишет он сам (комментарии и порядок целы)
    if prev_code_py_agent -c 'import sys
from awgbot.agent.firewall.model import SSH_PORT
from awgbot.agent.kernel.conf import Files
Files(sys.argv[1]).put(SSH_PORT, int(sys.argv[2]))' "$ETC_DIR" "$fact" >/dev/null 2>&1; then
        if [[ "$all" == "$fact" ]]; then
            warn "порт sshd после обновления сменили: в возвращённые настройки записан порт $fact, который sshd слушает по факту (на момент снимка был $want)"
        else
            warn "порт sshd после обновления сменили: в возвращённые настройки записан порт $fact — наименьший из портов, которые sshd слушает по факту ($all); на момент снимка был $want"
        fi
    elif [[ "$all" == "$fact" ]]; then
        warn "sshd слушает порт $fact, а в возвращённых настройках — $want, и записать новый не удалось: исправь network.ssh_port в $AGENT_CONF/network.yaml, иначе фильтр SSH-доступа закроет вход"
    else
        warn "sshd слушает порты $all, а в возвращённых настройках — $want, и записать порт $fact не удалось: исправь network.ssh_port в $AGENT_CONF/network.yaml, иначе фильтр SSH-доступа закроет вход"
    fi
    return 0
}

