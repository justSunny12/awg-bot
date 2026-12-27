#!/bin/bash
# upgrade42-back.sh — возврат 4.2.0 после незаконченного переноса. Исполняет служба awg-u42-back, копией из
# /var/lib/awg-u42/: ни /opt, ни Python, ни сети, ни вопросов. Состав дубля — шапка upgrade42-prev.sh.
#
# Дубль возврат не меняет, а отметку armed снимает, когда всё на месте: оборвался — следующая загрузка начнёт его сначала.
# Бот — только после неё: повтор возврата стёр бы то, что он успел записать. Отказ архива — остановка: 4.2.0 поверх
# половины файлов не запускается. Отказ юнита — строка в отчёт, остальное идёт дальше.
set -uo pipefail
shopt -s nullglob dotglob

DIR="/var/lib/awg-u42"
PREV="$DIR/prev"
REPORT="$DIR/report.txt"
SOCKET_DROP="/etc/systemd/system/ssh.socket.d/awg-bot.conf"
GUARD="/etc/nftables.d/awg-bot-guard.nft"
COPIES="/var/lib/awg-bot/backups"
odd=()                                  # что вернулось не так — строками отчёта

[[ -f "$DIR/armed" ]] || exit 0
if [[ -e "$DIR/COMMIT" ]]; then
    # Удача отмечена, а уборку оборвала перезагрузка: довести её некому, а в дубле ключи и токен. Не отсюда — юнит стоит
    # раньше сети и частей, а уборка запускает бота: отдельной службой, когда система поднимется. Таймер — без обычных
    # зависимостей: systemd-run ждёт его запуска, а с ними он встаёт после sysinit.target, который ждёт этот юнит
    systemd-run --quiet --collect --unit=awg-u42-after --on-active=2min --timer-property=DefaultDependencies=no /bin/bash /opt/awg-bot/awg-bot.sh __u42 after "${1:-server}" || true
    exit 0
fi
why="$(cat "$DIR/why" 2>/dev/null)" || why=""
why="${why:-переключение прервано: его служба остановлена или сервер перезагружен}"

stuck() {  # stuck СЛОВА — возврат не кончен: дубль и отметка остаются
    printf 'Перенос не удался: %s.\nПрежняя v4.2.0 не возвращена: %s.\nЕё полный дубль — в %s. Устраните причину и повторите: sudo systemctl start awg-u42-back\n' \
        "$why" "$1" "$PREV" | tee "$REPORT"
    exit 1
}

wipe() {  # wipe ПУТЬ — убрать, кроме названного в stay; точка монтирования остаётся пустым каталогом
    local p="$1" s c
    for s in "${stay[@]}"; do
        [[ "$p" != "$s" ]] || return 0
        if [[ "$s" == "$p"/* && -d "$p" && ! -L "$p" ]]; then
            for c in "$p"/*; do wipe "$c" || return 1; done
            return 0
        fi
    done
    rm -rf -- "$p" 2>/dev/null
    [[ ! -e "$p" && ! -L "$p" ]] || [[ -d "$p" && ! -L "$p" && -z "$(ls -A "$p")" ]]
}

( cd "$PREV" && sha256sum --check --status sums ) 2>/dev/null || stuck "дубль испорчен или не читается"
mapfile -t stay < "$PREV/stay"
mapfile -t drop < "$PREV/drop"

# юниты защиты — без ExecStop: остановка не трогает таблиц, а оставленный «работать» юнит числился бы без файла
for u in awg-bot awg-agent awg-core awgbot-dns awg-gw-dns awg-bot-guard awg-gw-guard; do systemctl stop "$u.service" 2>/dev/null; done
for u in awg-bot awg-agent awg-core awgbot-dns awg-gw-dns awg-bot-guard awg-gw-guard; do
    systemctl disable "$u.service" >/dev/null 2>&1
done

socket_was="$(cat "$SOCKET_DROP" 2>/dev/null)"
IFS=
for line in "${drop[@]}"; do
    # shellcheck disable=SC2086 — строка и есть образец; по пробелам она не режется (IFS пуст)
    for p in $line; do wipe "$p" || stuck "не убрано $p"; done
done
unset IFS
tar --extract --file "$PREV/files.tar" --numeric-owner --preserve-permissions --acls --xattrs --xattrs-include='*' -C / \
    || stuck "дубль не распаковался"
# каталог данных целиком отходил агенту 5.0.0 — вместе с копиями базы, которых в дубле нет
if [[ -d "$COPIES" ]]; then chown -R -h root:root "$COPIES" || odd+=("владелец $COPIES"); fi
sync

systemctl daemon-reload || odd+=("systemd не перечитал юниты")
while read -r u on _; do
    now="$(systemctl is-enabled "$u" 2>/dev/null)"
    if [[ "$on" == "enabled" && "$now" != "enabled" ]]; then
        systemctl enable "$u" >/dev/null 2>&1 || odd+=("$u не включён на автозагрузку")
    elif [[ "$on" == "disabled" && "$now" == "enabled" ]]; then
        systemctl disable "$u" >/dev/null 2>&1 || odd+=("$u не снят с автозагрузки")
    fi
done < "$PREV/units"

# Ядро: при загрузке этих таблиц и так нет. awg_lan_map — обязательно: по своей базе 4.2.0 сочла бы таблицу стоящей
# и оставила бы в ней форму 5.0.0
for t in awg_u42 awg_bot_drop awg_bot_route awg_bot_dns awg_bot_acct awg_lan_map; do
    nft delete table inet "$t" 2>/dev/null
done
if [[ -f "$GUARD" ]]; then
    nft -f "$GUARD" || odd+=("таблица защиты не загружена")
else
    nft delete table inet awg_bot_guard 2>/dev/null
fi

# Не дожидаясь: служба стоит в порядке раньше всех, кого запускает, и ожидание было бы взаимной блокировкой
up() { systemctl --no-block "$@" || odd+=("не принято: systemctl $*"); }
while read -r u _ act; do
    [[ "$act" == "active" ]] || continue
    case "$u" in
        awg-bot.service|nftables.service) ;;     # бот — последним; nftables при запуске стирает все правила хоста
        awg-bot-routing.service|awg-link-gw.service|awgbot-admin-dns.service) up restart "$u" ;;
        ssh.socket)
            # файл мог вернуть прошлый, оборванный возврат, а сокет так и стоит
            if [[ "$(cat "$SOCKET_DROP" 2>/dev/null)" != "$socket_was" ]]; then up restart "$u"
            elif [[ "$(systemctl is-active "$u" 2>/dev/null)" != "active" ]]; then up start "$u"; fi ;;
        *) if [[ "$(systemctl is-active "$u" 2>/dev/null)" != "active" ]]; then up start "$u"; fi ;;
    esac
done < "$PREV/units"

{ printf 'Перенос не удался: %s.\nВозвращена прежняя v4.2.0.\n' "$why"
  if [[ "${#odd[@]}" -gt 0 ]]; then printf 'Проверьте: %s\n' "${odd[@]}"; fi; } | tee "$REPORT"
sync
# собранное для 5.0.0 убирает терминал, а после перезагрузки его нет: в stage — новая база с токеном и ключами. До снятия
# отметки: обрыв между ними повторит возврат, а не оставит секреты навсегда
rm -rf "$DIR/stage" "$DIR/facts" "$DIR/release.tgz" "$DIR/release.tgz.sig"
rm -f "$DIR/why" "$DIR/armed"
sync
systemctl disable awg-u42-back.service >/dev/null 2>&1      # после отметки: с нею возврат ещё понадобится загрузке
systemctl --no-block start awg-bot.service \
    || printf 'Проверьте: не принято: systemctl start awg-bot.service\n' | tee -a "$REPORT"
