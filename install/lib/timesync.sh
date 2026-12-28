# install/lib/timesync.sh — часть awg-bot.sh: синхронизация времени хоста. Не запускается сама: awg-bot.sh
# читает её при разборе.
#
# Обе роли верят часам своего хоста (TLS, расписания, сроки, рукопожатие AWG), а подводит их служба времени
# хоста, не бот. ensure_time_sync смотрит, сверяются ли часы, и включает службу времени, если она выключена
# или её нет: при первой установке и перенастройке — сразу после пола ОС, раньше шагов, которые ходят по TLS;
# при обновлении — среди шагов окружения новой версии. Вопроса нет и без терминала (обновление из бота,
# подключение шлюза трубой): служба времени — требование продукта к хосту, а не выбор.
#
# Чужого не трогает: под OMV часами ведает он сам; своя программа времени администратора остаётся, даже
# если стоит без дела (пакет systemd-timesyncd с ней конфликтует и снёс бы её); в контейнере часы — хозяина
# контейнера. «Не узнать» — не «выключена»: ничего не меняется.
#
# Ни один исход не роняет установку и обновление: часы могут быть верны и без службы. Повтор безвреден.
# Возврат на прежнюю версию службу времени не выключает: верные часы нужны и ей, а выключенная обратно
# служба вернула бы хосту ту же неисправность.
TIME_OMV_CONFIG="/etc/openmediavault/config.xml"        # база OMV: есть — часами ведает он (тот же признак — в awgbot/core/host)
TIME_PACKAGES="chrony ntp ntpsec openntpd"              # иные программы времени: пакеты…
TIME_UNITS="chrony.service chronyd.service ntp.service ntpd.service ntpsec.service openntpd.service"   # …и их юниты
# Потолки, с: чтение (timedated может подниматься по запросу), включение службы, списки пакетов, загрузка
# пакета и его установка. Списки и загрузка — недолго: при обновлении части уже остановлены, а пакет мал;
# установка — дольше ожидания замка dpkg (120 с)
TIME_READ_S=10
TIME_SET_S=30
TIME_LISTS_S=60
TIME_FETCH_S=60
TIME_APT_S=300
TIME_WAIT_N=5                           # сколько раз, по разу в секунду, спросить о сверке после включения

time_run() {  # time_run СЕКУНД ПРОГРАММА… — внешний вызов с потолком; без stdin (в трубе там текст скрипта) и без замка установки
    local s="$1"; shift
    timeout -k 5 "$s" "$@" </dev/null 9>&-
}
time_facts() {  # строка «<сверены> <служба включена> <служба есть>»: yes | no, «-» — не узнать
    local out="" k v sync="-" ntp="-" can="-"
    out="$(time_run "$TIME_READ_S" timedatectl show -p NTPSynchronized -p NTP -p CanNTP 2>/dev/null)" || out=""
    while IFS='=' read -r k v; do
        [[ "$v" == "yes" || "$v" == "no" ]] || continue
        case "$k" in NTPSynchronized) sync="$v" ;; NTP) ntp="$v" ;; CanNTP) can="$v" ;; esac
    done <<<"$out"
    printf '%s %s %s\n' "$sync" "$ntp" "$can"
}
time_container() {  # 0 — контейнер, 1 — нет, 2 — не узнать
    local out="" rc=0
    out="$(time_run "$TIME_READ_S" systemd-detect-virt -c 2>/dev/null)" || rc=$?
    # «не контейнер» — слово none и код 1; тот же код без слова — отказ
    case "$rc:$out" in
        1:none) return 1 ;;
        0:|0:none) return 2 ;;
        0:*) return 0 ;;
        *) return 2 ;;
    esac
}
time_other_runs() {  # иная программа времени работает: 0 — да, 1 — нет, 2 — не узнать
    # timedated знает только службы, о которых ему сказал пакет: ntpd, поставленный мимо, для него «NTP=no»,
    # а две службы на одних часах дёргали бы их в разные стороны
    local out="" line n=0 want=0 up=1
    # shellcheck disable=SC2086 # юниты — отдельными словами
    out="$(time_run "$TIME_READ_S" systemctl is-active $TIME_UNITS 2>/dev/null)" || true    # код — «не все работают», судит вывод
    for line in $TIME_UNITS; do want=$((want + 1)); done
    while IFS= read -r line; do
        case "$line" in
            active|activating|reloading) up=0; n=$((n + 1)) ;;
            inactive|failed|deactivating|unknown) n=$((n + 1)) ;;
        esac
    done <<<"$out"
    [[ "$n" -eq "$want" ]] || return 2
    return "$up"
}
time_other_packages() {  # имена стоящих пакетов иных программ времени через «, »; 1 — не узнать
    local out="" rc=0 state name names=""
    # shellcheck disable=SC2086 # пакеты — отдельными словами
    out="$(time_run "$TIME_READ_S" dpkg-query -W -f '${db:Status-Status} ${Package}\n' $TIME_PACKAGES 2>/dev/null)" || rc=$?
    [[ "$rc" -le 1 ]] || return 1           # 1 — каких-то из названных нет, обычный ответ
    while read -r state name; do
        case "$state" in ""|not-installed|config-files) continue ;; esac
        names="${names:+$names, }$name"
    done <<<"$out"
    printf '%s\n' "$names"
}
time_install() {  # поставить и включить systemd-timesyncd; 1 — не вышло, причина на экране
    log "ставлю systemd-timesyncd (синхронизация времени хоста)…"
    # Исход списков не судится: один сломанный сторонний источник роняет их, а пакет встал бы и со старыми
    time_run "$TIME_LISTS_S" apt-get update -q -o DPkg::Lock::Timeout=120 >/dev/null 2>&1 || true
    # Загрузка — отдельно: по потолку её можно оборвать без следа, а dpkg, снятый посреди установки, оставил
    # бы пакет недоставленным. --no-remove — чужая программа времени, которой нет в перечне выше, не уходит
    # ради нашей: apt откажет. confdef/confold и needrestart «только список» — как у прочих установок
    if ! time_run "$TIME_FETCH_S" env DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends --no-remove \
            --download-only -o DPkg::Lock::Timeout=120 systemd-timesyncd >/dev/null 2>&1 \
       || ! time_run "$TIME_APT_S" env NEEDRESTART_MODE=l DEBIAN_FRONTEND=noninteractive apt-get install -y -q \
            --no-install-recommends --no-remove -o DPkg::Lock::Timeout=120 \
            -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold systemd-timesyncd >/dev/null 2>&1; then
        warn "systemd-timesyncd не установился — часы хоста не сверяются. Поставь: sudo apt-get update && sudo apt-get install systemd-timesyncd"
        return 1
    fi
    # Не set-ntp: timedated читает перечень служб времени при своём запуске, и тот, что отвечал выше, нового
    # пакета ещё не видит — отказал бы
    if ! time_run "$TIME_SET_S" systemctl enable --now systemd-timesyncd.service >/dev/null 2>&1; then
        warn "служба времени не включилась — часы хоста не сверяются. Включи: sudo systemctl enable --now systemd-timesyncd"
        return 1
    fi
}
ensure_time_sync() {  # часы хоста сверяются — молча; служба времени выключена или её нет — включить; прочее — строкой. Всегда 0
    local sync ntp can rc=0 n=0 names="" unread pending
    unread="не узнать, сверяются ли часы хоста, — ничего не меняю. Проверь: timedatectl (README, §2 «Время хоста»)"
    pending="часы ещё не сверились. Обычно это проходит само за минуту; не прошло — проверь, что наружу открыт UDP 123"
    read -r sync ntp can <<<"$(time_facts)"
    # «Сверены» ядро говорит ещё часами после того, как службу выключили: включаемая, но выключенная — смотрим дальше
    [[ "$sync" != "yes" || "$ntp $can" == "no yes" ]] || return 0
    time_container || rc=$?
    [[ "$rc" -ne 0 ]] || return 0
    if [[ "$rc" -ne 1 || "$sync $ntp $can" == *-* ]]; then
        [[ "$sync" == "yes" ]] || warn "$unread"
        return 0
    fi
    # после загрузки хоста — обычный вид: служба работает, ответа серверов времени ещё не было
    if [[ "$ntp" == "yes" ]]; then ok "служба времени хоста включена, $pending"; return 0; fi
    rc=0; time_other_runs || rc=$?
    [[ "$sync" != "yes" || "$rc" -eq 1 ]] || return 0          # часы верны, и ведёт их иная программа — или не узнать
    case "$rc" in
        0) ok "служба времени хоста включена, $pending"; return 0 ;;
        1) ;;
        *) warn "$unread"; return 0 ;;
    esac
    if [[ -e "$TIME_OMV_CONFIG" ]]; then
        warn "часы хоста не сверяются: служба времени выключена. Под OMV её включают в его веб-интерфейсе (дата и время / NTP)"
        return 0
    fi
    if [[ "$can" == "yes" ]]; then
        if ! time_run "$TIME_SET_S" timedatectl set-ntp true >/dev/null 2>&1; then
            warn "служба времени не включилась — часы хоста не сверяются. Включи: sudo timedatectl set-ntp true"
            return 0
        fi
    else
        names="$(time_other_packages)" || { warn "$unread"; return 0; }
        if [[ -n "$names" ]]; then
            warn "часы хоста не сверяются: программа времени стоит, но не работает ($names) — запусти её или удали и повтори: sudo awg-bot reconfigure"
            return 0
        fi
        time_install || return 0
    fi
    # Следом идут TLS и сторож обновления, который помнит время: несколько секунд, за которые часы обычно
    # встают, дешевле их перевода посреди этих шагов. Не сверились — дальше без них
    sync=no
    while [[ "$n" -lt "$TIME_WAIT_N" && "$sync" == "no" ]]; do
        sleep 1; n=$((n + 1))
        read -r sync ntp can <<<"$(time_facts)"
    done
    if [[ "$sync" == "yes" ]]; then ok "включил службу времени хоста, часы сверены"
    else ok "включил службу времени хоста, $pending"; fi
}
