# install/lib/prevzone.sh — часть awg-bot.sh: гостевой экземпляр и зона резерва
# при возврате на прежнюю версию со снимком данных.
#
# Не запускается сам: awg-bot.sh читает его при разборе вслед за prevetc.sh;
# зовут его пути возврата со снимком данных — `awg-bot rollback` (rollback.sh),
# возврат сторожем обновления, откат набора и ловушка второй половины
# (update.sh) — перед подменой кода.
#
# Почему. Гостевой экземпляр (пользователи и бот второго сервера, приехавшие
# сюда) живёт в зоне резерва процессом юнита awg-bot-guest, запущенным кодом
# этой установки. Возврат меняет код под ним, а процесс остаётся в памяти —
# на подменённом коде, без хозяина: возвращённая база снята, когда гостей не
# было, и о них не знает; запись второго сервера продолжает вести его
# пользователей к этому процессу. Поэтому перед подменой кода гость и зона
# снимаются целиком: юниты гостя и резолвера зоны (с наблюдением за списками
# резолвера и его разовым перезапуском), клоны интерфейсов, veth,
# хранилище гостя, журнал гостя, состояние зоны и само пространство. После
# этого хост для зоны — как после перезагрузки: пространства в /run нет, и
# прежняя версия поднимает оболочку зоны (стороны постоянных линков шлюзов
# второго сервера) сама, тактом резерва, как после загрузки. Линк пары не
# трогается: пара остаётся. Системный пользователь гостевого экземпляра
# (awg-guest; его заводит скрипт зоны) снимается вместе с зоной: прежняя версия
# могла его не знать, и её uninstall оставил бы его на хосте; версия, которая
# знает, заведёт его заново первым же монтированием хранилища.
#
# Кто снимает. Режимы --teardown и --wipe скрипта зоны — те же, что у бота
# (снятие пары, возврат пользователей) и у uninstall. Пока служба хоста этой
# (ещё не подменённой) версии работает, их зовёт она — тем же вызовом, что и
# бот (tools/rsvzonedrop.py): задания зоны у неё идут по одному, и снятие не
# столкнётся с её собственным. Служба хоста не работает или вызов не прошёл —
# скрипт зоны напрямую, с теми же путями. Где что бывает: `rollback` и
# сторож по таймеру останавливают бота, а службу хоста — после снятия зоны
# (она ещё жива); сторож из запуска юнита бота — служба хоста может работать;
# из запуска её собственного юнита, откат набора и ловушка второй половины —
# она уже остановлена, остаётся скрипт. Остаток, которого режимы не снимают
# (пространство с оболочкой, журнал гостя, состояние зоны), — напрямую.
#
# Отказ снятия — предупреждение с тем, что убрать руками, и возврат идёт
# дальше: прежняя версия с живым процессом гостя хуже, чем без него, но
# отменять возврат из-за этого — оставить хост на версии, от которой уходят.

prev_zone_present() {  # 0 — на хосте есть что-то от зоны резерва: пространство, юниты гостя, хранилище
    [[ -e "$ZONE_NETNS" || -f "$GUEST_UNIT_PATH" || -f "$GUEST_DNS_UNIT_PATH" || -d "$GUEST_RUN_DIR" ]]
}

prev_zone_script() {  # prev_zone_script СКРИПТ РЕЖИМ — режим скрипта зоны напрямую, с путями этой установки; 1 — отказ
    RSV_ZONE="$(basename "$ZONE_NETNS")" RSV_RUN="$GUEST_RUN_DIR" RSV_VAR="$GUEST_VAR_DIR" \
        RSV_STATE_DIR="$GUEST_STATE_DIR" RSV_LINKS_DIR="$DATA_DIR/reserve/links" INSTALL_DIR="$INSTALL_DIR" \
        bash "$1" "$2" >/dev/null 2>&1
}

prev_zone_drop() {  # prev_zone_drop КАТАЛОГ_ПРЕЖНЕГО_КОДА — перед подменой кода: гость и зона резерва прочь; ничего нет — молча
    # Прежний код неполон — подмены не будет (restore_prev_code откажет), и
    # нынешней версии зона нужна, как была
    [[ -f "${1:-}/awg-bot.sh" && -f "${1:-}/awgbot/__main__.py" ]] || return 0
    is_gateway_role && return 0                          # зона резерва — только у сервера AWG
    prev_zone_present || return 0
    local zone="$INSTALL_DIR/install/reserve-zone-setup.sh" name guest dns jr guest_was=0
    name="$(basename "$ZONE_NETNS")"; guest="$(basename "$GUEST_UNIT_PATH")"; dns="$(basename "$GUEST_DNS_UNIT_PATH")"
    jr="systemd-journald@$name.service"
    if [[ -f "$GUEST_UNIT_PATH" || -d "$GUEST_RUN_DIR" ]]; then guest_was=1; fi
    local by_core=0
    if systemctl is-active --quiet "$CORE_SERVICE" 2>/dev/null && [[ -f "$INSTALL_DIR/tools/rsvzonedrop.py" ]] \
       && bot_tool tools.rsvzonedrop >/dev/null 2>&1; then
        by_core=1
    fi
    if [[ "$by_core" -eq 0 && -f "$zone" ]]; then
        # оба режима — и после отказа первого: --wipe снимает и то, что --teardown не успел
        prev_zone_script "$zone" --teardown || true
        prev_zone_script "$zone" --wipe || true
    fi
    # остаток — то, что режимы оставляют (оболочка, журнал гостя), или всё, если скрипта нет
    systemctl disable --now "$guest" "$dns" 2>/dev/null || true
    # наблюдение за списками резолвера зоны и его разовый перезапуск — рядом с юнитом резолвера
    local reload="${GUEST_DNS_UNIT_PATH%.service}-reload"
    systemctl stop "$(basename "$reload").path" "$(basename "$reload").service" 2>/dev/null || true
    rm -f "$reload.path" "$reload.service"
    systemctl stop "$jr" 2>/dev/null || true
    rm -f "$GUEST_UNIT_PATH" "$GUEST_DNS_UNIT_PATH" "$GUEST_JOURNAL_CONF"
    if mountpoint -q "$GUEST_RUN_DIR" 2>/dev/null; then umount -l "$GUEST_RUN_DIR" 2>/dev/null || true; fi
    rm -rf "$GUEST_RUN_DIR" "$GUEST_VAR_DIR" "$GUEST_STATE_DIR"
    while ip rule del iif awggr-h 2>/dev/null; do :; done
    ip netns del "$name" 2>/dev/null || true
    systemctl daemon-reload 2>/dev/null || true
    userdel awg-guest 2>/dev/null || true                # пользователь гостевого экземпляра — с зоной (шапка)
    if [[ -e "$ZONE_NETNS" ]] || systemctl is-active --quiet "$guest" 2>/dev/null; then
        warn "гостевой экземпляр и зона резерва сняты не полностью — убери руками: systemctl disable --now $guest $dns; ip netns del $name"
        return 0
    fi
    if [[ "$guest_was" -eq 1 ]]; then ok "гостевой экземпляр остановлен, зона резерва снята"; else ok "зона резерва снята"; fi
    return 0
}
