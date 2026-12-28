#!/usr/bin/env bash
#
# awg-bot-install.sh — внешний установщик-bootstrap хоста бота awg-bot.
#
# Главная задача — greenfield-подготовка «в одно окно»: развернуть код и
# передать управление внутреннему инструменту, который всё настроит. Сам НЕ
# настраивает и НЕ дублирует логику: конфигурация/venv/юнит/валидация живут в
# awg-bot.sh (внутри архива → /opt/awg-bot/awg-bot.sh).
#
# Флоу: root → взять код (распакованная поставка вокруг себя ИЛИ awg-bot.tgz
# рядом) → mkdir FHS → разложить код в /opt/awg-bot → симлинк awg-bot →
# exec awg-bot.sh reconfigure --first-run, передав на самоочистку всё
# временное: архив и каталог распаковки.
#
# ПОВЕРХ РАБОЧЕЙ УСТАНОВКИ (есть /opt/awg-bot/venv) — обеим ролям одно меню
# (сервер без файла токена бота /etc/awg-bot/core/bot.env — первая установка
# оборвалась на шаге токена — над ним видит «установка не закончена: токен
# бота — sudo awg-bot reconfigure --bot, затем sudo awg-bot admin code»):
#   1) обновить до версии поставки, сохранив данные и настройки — только если
#      версия на хосте МЕНЬШЕ версии в поставке, иначе пункт говорит «обновление
#      не нужно». Зовёт `awg-bot update <архив>` с AWG_UPDATE_KEEP=1 (вопроса
#      об удалении данных нет). Установка ниже линии совместимости поставки
#      (COMPAT_FLOOR в awgbot/core/compat.py — src_compat_floor/compat_floor_why)
#      пункта обновления не получает: он говорит «Обновление невозможно:
#      установлена v…, а поставка v… обновляет установки не ниже v…», выбор
#      пункта — отказ той же причиной; шлюз с командой подключения (--join) меню
#      не видит, отказ той же причиной — см. «ШЛЮЗ ОДНОЙ КОМАНДОЙ» ниже;
#   2) удалить прошлую установку вместе с данными и настройками, затем чистая
#      установка (второе подтверждение): код, /etc/awg-bot, /var/lib/awg-bot,
#      юнит core с его состоянием (/var/lib/awg-core) и таблица блокировок
#      устройств inet awg_bot_drop, таблица VPN-транзита inet awg_bot_route; у
#      шлюза — ещё `routing-gw-setup.sh --rollback`, /etc/awg-gw, /var/lib/awg-gw,
#      и скрипты в /usr/local/sbin (аплинк НЕ трогается; вместе с
#      аплинком шлюз снимает только `awg-bot uninstall` с удалением данных); у ВПС — ВСЁ, что поставил бот: линки до шлюзов и
#      обвязка условной маршрутизации (их же --rollback), резолвер пользователей и
#      резолвер админа, интерфейсы awg продукта со всеми пирами (их
#      юниты awg-quick@ и конфиги — перечень и каталог из настроек отдаёт
#      команда установки `awg-bot.sh __awg_own`, правилом возврата на прежнюю
#      версию; общий ключ сервера wireguard_psk.key — свой и уходит с ними;
#      чужие конфиги каталога остаются и называются строкой «оставлены»,
#      каталог удаляется, только если опустел; линки откатываются по конфигам
#      того же каталога; каталог в ответе — по тому же правилу формы, что у
#      возврата; перечень не узнать — конфиги AWG и откат линков не трогаются),
#      прежние конфиги интерфейсов, принятых под управление (iface-prev), —
#      выносит та же команда (`__iface_prev_out`), как при awg-bot uninstall,
#      таблицы inet awg_bot_guard, inet awg_bot_acct (учёт РФ-трафика) и
#      inet awg_lan_map (адреса в туннеле локальных сетей шлюзов) — пользователи
#      остаются без доступа, поэтому ВПС
#      подтверждает это ещё и словом «УДАЛИТЬ». Дальше — обычная установка с
#      чистого листа. Запуск с --role gateway без команды подключения этот пункт
#      отклоняет до вопросов и до сноса: шлюз ставится только ею;
#   3) отмена. Отмена здесь и отказ на втором подтверждении — не ошибка:
#      обычная строка лога и код возврата 0.
# Конфигурацию установленному агенту присылает сервер AWG по каналу
# конфигурации; подключить это устройство заново — командой подключения из
# бота сервера (--join, меню тогда не показывается).
#
# Код раскладывается с владельцем root (tar --no-same-owner, chown): архив
# несёт uid хоста, где его собрали.
#
# ОСНОВНОЙ СПОСОБ — ОДНА КОМАНДА. По ссылке едет не архив, а этот же скрипт:
# curl отдаёт его в sudo bash, он качает поставку, распаковывает во временный
# каталог и ПЕРЕДАЁТ УПРАВЛЕНИЕ установщику ИЗ АРХИВА.
#
#   curl -fsSL https://raw.githubusercontent.com/<repo>/main/install/awg-bot-install.sh | sudo bash
#
# Передача управления — не формальность. Логика установки принадлежит ПОСТАВКЕ
# и обязана ехать вместе с ней: иначе на хосте выполнялся бы установщик из
# ветки main, а код ставился бы из релиза, и эти двое разъезжались бы молча.
# В режиме трубы этот файл делает ровно три вещи: качает, проверяет sha256 и
# запускает установщик из распакованного архива. Отказ до передачи управления
# (скачивание, sha256, состав) и ненулевой код установщика убирают временный
# каталог /tmp/awg-bot-install.*.
#
# DIGEST ВЫПУСКА. Сверка sha256 (verify_archive) идёт по всем digest выпуска
# v<версия поставки> на GitHub — в репозитории самого установщика (REPO,
# окружение AWG_BOT_REPO), а не в названном внутри архива: настройки архива
# подтверждали бы архив его же словами; версия не вида X.Y.Z[.P] или
# репозиторий не вида владелец/имя — сверки нет; совпало — версия и sha256 ложатся в
# /var/lib/awg-bot/installed-digest («<версия> <hex>», 0600), бот на старте
# переносит их в базу, и метка бэкапа знает выпуск (восстановление с переходом
# на него). Установщику из архива совпавший sha256 передаётся окружением
# AWG_BOT_VERIFIED_SHA256 (труба зовёт его с --skip-verify): второй раз он не
# сверяет, но выпуск знает. GitHub не ответил — ставим без сверки, файла нет;
# своя сборка (--skip-verify без совпавшего sha256) — файла нет.
#
# ПОДПИСЬ ВЫПУСКА. Труба качает и ассет awg-bot.tgz.sig (тот же адрес с «.sig»)
# и кладёт его рядом с архивом; нет ассета или не скачался — ставим без него.
# Здесь подпись не проверяется: при первой установке ключей на хосте ещё нет.
# Её проверяет `awg-bot update` стоящей установки, когда установщик отдаёт
# архив ему (пункт «обновить», обновление шлюза перед подключением): подпись
# едет рядом с архивом (tgz_out_of_src). --skip-verify подпись не снимает.
#
# Аргументы после `-s --`:
#   … | sudo bash -s -- --join AWGJ1.<токен> [--yes]   # шлюз (ниже)
#   … | sudo bash -s -- --role gateway                 # агент без команды — только поверх стоящего
#
# ЧАСЫ ХОСТА — синхронизированные (systemd-timesyncd или chrony). Обе роли верят
# часам своего хоста: TLS к GitHub, PyPI и Telegram, расписания, сроки подписок,
# рукопожатие AWG. Особенно шлюз — часов реального времени у него может не быть.
# Проверяет их и включает службу времени awg-bot.sh из поставки
# (install/lib/timesync.sh) — после передачи управления: загрузка самого архива
# идёт раньше и при часах, ушедших далеко, откажет по TLS. OMV, своя программа
# времени и запрет UDP 123 наружу — за человеком. Канал ВПС ↔ шлюз от часов не
# зависит и показывает их расхождение в карточке слота. Подробности — README §2,
# «Время хоста».
#
# ВАЖНОЕ СЛЕДСТВИЕ: при запуске из трубы stdin занят самим скриптом, поэтому
# ВСЕ вопросы задаются в /dev/tty (здесь и дальше, в awg-bot.sh). Иначе визард
# «прочитал» бы собственный текст вместо ответа и молча ушёл по умолчаниям.
# Терминала нет вовсе (повтор кита без него) — меню над рабочей установкой не
# задаётся: отказ словами; остаток прерванной установки (каталог кода без venv)
# убирается без вопроса — его ответ по умолчанию и так «да», данных он не трогает.
#
# Прочие способы (когда архив уже скачан):
#   sudo bash install/awg-bot-install.sh   (из распакованной поставки)
#   sudo ./awg-bot-install.sh              (архив awg-bot.tgz рядом со скриптом)
#   sudo ./awg-bot-install.sh <path.tgz>
#   sudo ./awg-bot-install.sh --role gateway [<path.tgz>]   # агент на шлюзе
#   sudo ./awg-bot-install.sh --port 51820 [--subnet 10.8.1]  # порт/подсеть создаваемого
#                                                            # awg-сервера (иначе порт случайный)
#   sudo ./awg-bot-install.sh --advanced      # спросить всё, как в прежних версиях
#   sudo ./awg-bot-install.sh --skip-verify   # своя сборка: не сверять sha256 с релизом
#
# ШЛЮЗ ОДНОЙ КОМАНДОЙ ИЗ БОТА СЕРВЕРА AWG:
#   curl -fsSL …/install/awg-bot-install.sh | sudo bash -s -- --join AWGJ1.<токен>
# Роль gateway подразумевается. Из токена (разбор на месте: base64url → od,
# поля по смещениям awgbot/agent/wire/gwchan/jointoken.py; контрольная сумма —
# b2sum -l 32, если он есть, и ещё раз агентом шлюза) — выпуск: качается ровно он
# (releases/download/v<выпуск>), а не latest. Поставка не скачана, а лежит
# рядом (кит сервера, свой архив) — её версия обязана совпасть с выпуском
# токена. Нет агента — `reconfigure --first-run --join`: части, служба хоста и
# агент, затем tools/join.py — сопряжение через агента, код сверки в терминал.
# Агент уже стоит — меню нет: вопрос «подключить заново?» и сразу
# `awg-bot.sh __join` (версия другая — сначала `awg-bot update` до выпуска
# токена, подключение — следом новым кодом; агент ниже минимума обновления
# поставки — отказ до обновления); та же команда ещё идёт (номер сопряжения
# от `awg-bot.sh __join --going` равен номеру токена) — без вопроса, ход.
# Терминала нет (труба кита) — вопрос не задаётся: --yes или отказ. Здесь
# стоит сервер AWG — отказ. Выпуск токена не скачался — отказ с подсказкой
# про поставку с сервера (awg-bot gw-kit --stdout, кит зовёт этот установщик
# из своей поставки с --skip-verify --join). Файла первого применения
# (--bundle, поиск awg-gw-bundle.sh в /root) с 3.4.0 нет.
# Токен в argv — только у самой команды (`--join AWGJ1.…`); `--join` без
# строки следом берёт его из окружения AWG_JOIN_TOKEN (так зовёт кит). Дальше
# по цепочке он идёт только окружением: AWG_JOIN_TOKEN экспортируется,
# установщику из поставки уходят PASS_ARGS (ORIG_ARGS без токена), в
# `reconfigure --first-run` — голый `--join`, в `awg-bot.sh __join` — без аргумента,
# в `awg-bot update` — AWG_UPDATE_THEN_JOIN. Строка команды всё равно попадает
# в журнал sudo и историю оболочки: без кода, введённого в боте сервера, токен
# бесполезен и через час истекает.
#
set -euo pipefail

REPO="${AWG_BOT_REPO:-justSunny12/awg-bot}"       # откуда качать поставку
TGZ_URL="${AWG_BOT_TGZ_URL:-https://github.com/$REPO/releases/latest/download/awg-bot.tgz}"

INSTALL_DIR="/opt/awg-bot"
ETC_DIR="/etc/awg-bot"
DATA_DIR="/var/lib/awg-bot"
SELF_LINK="/usr/local/bin/awg-bot"

c_info=$'\033[0;36m'; c_err=$'\033[0;31m'; c_off=$'\033[0m'
log() { printf '%s[install]%s %s\n' "$c_info" "$c_off" "$*"; }

JOIN_TOKEN=""; JOIN_SLOT=""; JOIN_VER=""; JOIN_HOST=""; JOIN_ID=""
ASSUME_YES=0                                       # --yes: «подключить заново?» и «убрать остаток прерванной установки?» без вопроса
join_sum_ok() {  # join_sum_ok БАЙТ… — контрольная сумма токена (BLAKE2b, 4 байта); нет b2sum — не сверяем
    command -v b2sum >/dev/null 2>&1 || return 0
    local -a b=("$@")
    local n=$(( ${#b[@]} - 4 )) i fmt="" want="" have
    for (( i = 0; i < n; i++ )); do fmt="$fmt\\$(printf '%03o' "${b[$i]}")"; done
    for (( i = n; i < n + 4; i++ )); do want="$want$(printf '%02x' "${b[$i]}")"; done
    have="$(printf "$fmt" | b2sum -l 32 | awk '{print $1}')" || return 1
    [[ "$have" == "$want" ]]
}
join_parse() {  # join_parse ТОКЕН → JOIN_SLOT, JOIN_VER, JOIN_HOST, JOIN_ID; не разобрался — 1
    local t="$1" b64 pad bytes i n host="" jid=""
    [[ "$t" == AWGJ1.* ]] || return 1
    b64="${t#AWGJ1.}"
    [[ "$b64" =~ ^[A-Za-z0-9_-]+$ ]] && (( ${#b64} >= 40 && ${#b64} <= 400 )) || return 1
    pad=$(( (4 - ${#b64} % 4) % 4 ))
    b64="$(printf '%s' "$b64" | tr '_-' '/+')"
    while (( pad > 0 )); do b64="$b64="; pad=$((pad - 1)); done
    bytes="$(printf '%s' "$b64" | base64 -d 2>/dev/null | od -An -v -tu1)" || return 1
    local -a b
    read -r -d '' -a b <<<"$bytes" || true
    (( ${#b[@]} >= 30 )) || return 1
    [[ "${b[0]}" == "1" ]] || return 1               # формат токена 1
    n="${b[18]}"
    # длина — ровно по формату (после хоста — порты, адрес, два ключа,
    # обфускация и контрольная сумма: 115 байт): обрезанная команда — «повреждена»
    # здесь, а не после загрузки выпуска; саму сумму сверяет и агент шлюза
    (( n >= 1 && n <= 63 && ${#b[@]} == 19 + n + 115 )) || return 1
    for (( i = 19; i < 19 + n; i++ )); do
        host="$host$(printf "\\$(printf '%03o' "${b[$i]}")")"
    done
    [[ "$host" =~ ^[A-Za-z0-9.-]+$ ]] || return 1
    # испорченный байт при той же длине — здесь, а не 404 выпуска и ложное
    # «нужен доступ к GitHub»
    join_sum_ok "${b[@]}" || return 1
    for (( i = 6; i < 14; i++ )); do jid="$jid$(printf '%02x' "${b[$i]}")"; done
    JOIN_ID="$jid"
    JOIN_SLOT="${b[1]}"
    JOIN_VER="${b[2]}.${b[3]}.${b[4]}"
    [[ "${b[5]}" != "0" ]] && JOIN_VER="$JOIN_VER.${b[5]}"
    JOIN_HOST="$host"
    return 0
}
join_bad() {  # команда подключения повреждена
    die "команда подключения повреждена — скопируй её из бота сервера AWG
целиком"
}
die() { printf '%s[install:ОШИБКА]%s %s\n' "$c_err" "$c_off" "$*" >&2; exit 1; }
# Шлюз ставится только командой подключения: без неё отказ раньше любого шага на
# хосте (ни каталогов, ни кода, ни ссылки, ни сноса остатков) — тем же текстом, что
# отказ перенастройки шлюза в awg-bot.sh
gw_join_missing() {
    die "нет команды подключения. Выпусти её в боте сервера AWG
  («🛰 Шлюзы» → «🛰 Подключить шлюз») и выполни здесь — одной строкой"
}

verify_archive() {  # verify_archive TGZ SRC_ROOT — сверить sha256 с релизом GitHub
    # Не обязательный шаг: у GitHub есть лимит на анонимные запросы, а сети
    # может не быть вовсе. Ответил — сверяем и на расхождении отказываемся
    # ставить; не ответил — говорим об этом одной строкой и продолжаем, потому
    # что целостность загрузки и так держит TLS.
    # Совпало — версия и sha256 запоминаются (INSTALLED_DIGEST): установщик
    # кладёт их в $DATA_DIR/installed-digest, бот на старте переносит в базу, и
    # метка бэкапа знает выпуск. Установщику из поставки (труба зовёт его с
    # --skip-verify) совпавший sha256 передаётся в AWG_BOT_VERIFIED_SHA256: сверку
    # он не повторяет, но выпуск знает. Своя сборка (--skip-verify) — пусто.
    local tgz="$1" root="$2" ver repo want have
    INSTALLED_DIGEST=""
    ver="$(sed -nE 's/^__version__ *= *"([^"]+)".*/\1/p' "$root/awgbot/__version__.py" 2>/dev/null)" || ver=""
    ver="${ver%%$'\n'*}"
    if [[ "$SKIP_VERIFY" == "1" ]]; then
        have=""
        if [[ -n "${AWG_BOT_VERIFIED_SHA256:-}" && -n "$ver" && -f "$tgz" ]] && command -v sha256sum >/dev/null 2>&1; then
            have="$(sha256sum "$tgz" | awk '{print $1}')"
        fi
        if [[ -n "$have" && "$have" == "${AWG_BOT_VERIFIED_SHA256:-}" ]]; then
            INSTALLED_DIGEST="$ver $have"
            log "целостность: sha256 уже сверен с релизом v$ver"
        else
            log "целостность: сверка отключена (--skip-verify)"
        fi
        return 0
    fi
    [[ -f "$tgz" ]] || return 0
    command -v sha256sum >/dev/null 2>&1 || return 0
    # С чем сверять, называет установщик ($REPO), а не сам архив: репозиторий из
    # настроек внутри архива подтверждал бы архив его же словами
    repo="$REPO"
    [[ "$ver" =~ ^[0-9]+(\.[0-9]+){2,3}$ && "$repo" =~ ^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$ ]] || return 0
    # все digest выпуска (поставка и метаданные), по строке; отказ curl под
    # pipefail — не выход из установщика, а «GitHub не ответил»
    want="$({ curl -4 -fsS --connect-timeout 5 --retry 2 --max-time 10 "https://api.github.com/repos/$repo/releases/tags/v$ver" 2>/dev/null \
             | grep -oE '"digest" *: *"sha256:[0-9a-f]{64}"' | grep -oE '[0-9a-f]{64}'; } || true)"
    if [[ -z "$want" ]]; then
        log "целостность: GitHub не ответил — ставлю без сверки (загрузку прикрывает TLS)"
        return 0
    fi
    have="$(sha256sum "$tgz" | awk '{print $1}')"
    grep -qxF "$have" <<<"$want" || die "sha256 архива не совпал с релизом v$ver — ставить не буду. Скачай архив заново; если это своя сборка — повтори с --skip-verify"
    INSTALLED_DIGEST="$ver $have"
    export AWG_BOT_VERIFIED_SHA256="$have"
    log "целостность: sha256 совпал с релизом v$ver"
}

note_installed_digest() {  # архив совпал с выпуском — версия и sha256 в $DATA_DIR/installed-digest (0600)
    # Каталог данных стоящей установки — агента: временный файл — рядом с ним (каталог root, та же ФС)
    # и переименование поверх имени, чтобы ссылка на месте метки не увела запись root в чужой файл.
    # Владельца метке даёт приведение каталогов частей дальше в установке: parts_dirs и parts_owners
    # перед каждым запуском частей (install/lib/parts.sh)
    rm -f "$DATA_DIR/installed-digest"
    [[ -n "${INSTALLED_DIGEST:-}" ]] || return 0
    local tmp
    tmp="$( umask 077; mktemp "$(dirname "$DATA_DIR")/.awg-mark.XXXXXX" )"
    { printf '%s\n' "$INSTALLED_DIGEST" > "$tmp" \
        && { mv -fT "$tmp" "$DATA_DIR/installed-digest" 2>/dev/null || mv -fh "$tmp" "$DATA_DIR/installed-digest"; }; } \
        || { rm -f "$tmp"; return 1; }
}

if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
    # Из трубы «$0» — это «bash», и совет «sudo bash» выглядел бы издевательством.
    if [[ -f "${BASH_SOURCE[0]:-}" ]]; then
        die "нужен root: sudo $0 $*"
    fi
    die "нужен root. Повтори команду целиком:
  curl -fsSL https://raw.githubusercontent.com/$REPO/main/install/awg-bot-install.sh | sudo bash"
fi

# Из трубы (`curl … | sudo bash`) файла у нас нет: BASH_SOURCE указывает на
# «bash», а не на скрипт. Тогда путь к себе не вычисляем и поставку качаем.
SELF_PATH=""; SELF_DIR=""; PIPED=1
if [[ -f "${BASH_SOURCE[0]:-}" ]]; then
    SELF_PATH="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/$(basename "${BASH_SOURCE[0]}")"
    SELF_DIR="$(dirname "$SELF_PATH")"
    PIPED=0
fi

# ── ключи: --role server|gateway (или AWG_BOT_ROLE; по умолчанию server), --port N, --subnet X.Y.Z ──
ROLE="${AWG_BOT_ROLE:-server}"
SKIP_VERIFY=0                  # своя сборка: sha256 с релизом сверять не с чем
ORIG_ARGS=("$@")               # что передать установщику из поставки (токен — только окружением)
EXTRA=()                       # что уходит дальше в reconfigure --first-run
while [[ "${1:-}" == --* ]]; do
    case "$1" in
        # без значения `shift 2` под set -e вышел бы кодом 1 без единого слова
        --role)   [[ $# -ge 2 ]] || die "--role: server или gateway"; ROLE="${2:-server}"; shift 2 ;;
        --port)   [[ "${2:-}" =~ ^[0-9]+$ ]] || die "--port: число"; EXTRA+=(--port "$2"); shift 2 ;;
        --subnet) [[ "${2:-}" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "--subnet: три октета вида 10.8.1"; EXTRA+=(--subnet "$2"); shift 2 ;;
        --advanced) EXTRA+=(--advanced); shift ;;
        --skip-verify) SKIP_VERIFY=1; shift ;;
        --yes)    ASSUME_YES=1; shift ;;
        --join)   # токен — из строки или из окружения (AWG_JOIN_TOKEN): дальше по
                  # цепочке он идёт только окружением, не в argv (ps, журнал sudo)
                  if [[ "${2:-}" == AWGJ1.* ]]; then JOIN_TOKEN="$2"; shift 2; else JOIN_TOKEN="${AWG_JOIN_TOKEN:-}"; shift; fi
                  join_parse "$JOIN_TOKEN" || join_bad
                  ROLE="gateway"; EXTRA+=(--join); export AWG_JOIN_TOKEN="$JOIN_TOKEN" ;;
        *) die "неизвестный ключ: $1" ;;
    esac
done

# опечатка в роли — отказ здесь, а не после сноса: проверки ниже сравнивают роль со словом gateway
case "$ROLE" in server|gateway) ;; *) die "--role: server или gateway (а не «$ROLE») — ничего не изменено" ;; esac

PASS_ARGS=()                   # ORIG_ARGS без токена: его несёт AWG_JOIN_TOKEN
for __a in ${ORIG_ARGS[@]+"${ORIG_ARGS[@]}"}; do
    [[ -n "$JOIN_TOKEN" && "$__a" == "$JOIN_TOKEN" ]] || PASS_ARGS+=("$__a")
done
if [[ -n "$JOIN_TOKEN" ]]; then
    # ровно выпуск из токена, а не latest: сервер назвал версию набора
    [[ -n "${AWG_BOT_TGZ_URL:-}" ]] || TGZ_URL="https://github.com/$REPO/releases/download/v$JOIN_VER/awg-bot.tgz"
    [[ "$PIPED" -eq 1 ]] && log "подключение шлюза к серверу AWG $JOIN_HOST: слот $JOIN_SLOT, выпуск v$JOIN_VER"
fi

# ── откуда брать код ─────────────────────────────────────────────────────────
# Поставка теперь ОДИН архив, и установщик едет внутри него: обычный путь —
# «распаковали, запустили отсюда». Тогда код лежит вокруг нас, и распаковывать
# нечего. Архив рядом остаётся для случая, когда скрипт вытащили отдельно.
TGZ=""
SRC_ROOT=""
UNPACK_ROOT=""
OWN_TMP_WHY="не завести временный каталог (mktemp -d): нет места или прав в /tmp — ничего не изменено"
[[ -n "$SELF_DIR" ]] && UNPACK_ROOT="$(cd "$SELF_DIR/.." && pwd)"
if [[ "$PIPED" -eq 1 && -z "${1:-}" ]]; then
    # Скрипт пришёл из трубы — качаем поставку сами, во временный каталог,
    # который сами же и уберём. Это и есть «установка одной командой»: снаружи
    # ничего не остаётся, ни архива, ни распакованного дерева.
    command -v curl >/dev/null 2>&1 || die "нужен curl"
    command -v tar  >/dev/null 2>&1 || die "нужен tar"
    SRC_ROOT="$(mktemp -d /tmp/awg-bot-install.XXXXXX)"
    # отметка своего каталога: после установки убирается только каталог с ней (cleanup_delivery), а не
    # любой во временном — поставку, распакованную человеком в свой каталог в /tmp, трогать нельзя
    : > "$SRC_ROOT/.awg-bot-installer-tmp" || { rm -rf "$SRC_ROOT"; die "$OWN_TMP_WHY"; }
    log "качаю поставку: $TGZ_URL"
    if ! curl -4 -fsSL --retry 3 --connect-timeout 5 --speed-time 10 --speed-limit 1024 -o "$SRC_ROOT/awg-bot.tgz" "$TGZ_URL"; then
        rm -rf "$SRC_ROOT"
        [[ -n "$JOIN_TOKEN" ]] && die "не скачался выпуск v$JOIN_VER с GitHub — шлюзу нужен доступ к GitHub
на время установки. Без него — поставка с сервера AWG: на нём sudo awg-bot gw-kit --stdout (как — awg-bot help)"
        die "не скачалась поставка ($TGZ_URL)"
    fi
    tar xzf "$SRC_ROOT/awg-bot.tgz" -C "$SRC_ROOT" --no-same-owner \
        || { rm -rf "$SRC_ROOT"; die "архив не распаковался — скачан не тот файл?"; }
    # уборка при любом отказе отсюда и до передачи управления: «Отмена» в меню
    # и die ниже оставляли /tmp/awg-bot-install.* с поставкой навсегда
    trap '[[ $? -eq 0 ]] || case "$SRC_ROOT" in /tmp/awg-bot-install.*) rm -rf "$SRC_ROOT" ;; esac' EXIT
    [[ -f "$SRC_ROOT/awgbot/__main__.py" && -f "$SRC_ROOT/awg-bot.sh" ]] \
        || { rm -rf "$SRC_ROOT"; die "в архиве нет ожидаемого дерева — не та поставка?"; }
    TGZ="$SRC_ROOT/awg-bot.tgz"
    verify_archive "$TGZ" "$SRC_ROOT"
    # Подпись выпуска (ассет awg-bot.tgz.sig) — рядом с архивом: её проверит
    # `awg-bot update` уже стоящей установки, если дело дойдёт до обновления.
    # Здесь она не проверяется: при первой установке ключей на хосте ещё нет.
    # Ассета нет (выпуск до подписей) или не скачался — без неё, как прежде.
    if curl -4 -fsSL --retry 2 --connect-timeout 5 --max-time 10 -o "$TGZ.sig" "$TGZ_URL.sig" 2>/dev/null && [[ -s "$TGZ.sig" ]]; then
        log "подпись выпуска: скачана (awg-bot.tgz.sig)"
    else
        rm -f "$TGZ.sig"
        log "подпись выпуска: у выпуска её нет или она не скачалась"
    fi
    [[ -f "$SRC_ROOT/install/awg-bot-install.sh" ]] \
        || { rm -rf "$SRC_ROOT"; die "в поставке нет install/awg-bot-install.sh — не та поставка?"; }
    log "передаю управление установщику из поставки"
    # Дочерним процессом, а не exec: каталог создали здесь — здесь и убираем,
    # если установка сорвалась. Через exec ловушку не унести, а отказ бывает
    # ДО того, как установщик успеет что-то о себе понять (не root, не та
    # система) — и тогда временный каталог оставался бы на диске навсегда.
    # --skip-verify: sha256 уже сверен здесь, второй запрос к API ни к чему.
    set +e
    bash "$SRC_ROOT/install/awg-bot-install.sh" --skip-verify ${PASS_ARGS[@]+"${PASS_ARGS[@]}"}
    __rc=$?
    set -e
    # Установщик вернулся — каталог больше никому не нужен: отказ, «Отмена»
    # в меню (код 0) или обновление, которое уже отработало (post_update убирает
    # архив сам). При любом коде: раньше «Отмена» оставляла поставку в /tmp навсегда.
    case "$SRC_ROOT" in
        /tmp/awg-bot-install.*) [[ -d "$SRC_ROOT" ]] && rm -rf "$SRC_ROOT" && log "убрал временный каталог: $SRC_ROOT" ;;
    esac
    exit "$__rc"
elif [[ -z "${1:-}" && -n "$UNPACK_ROOT" && -f "$UNPACK_ROOT/awgbot/__main__.py" && -f "$UNPACK_ROOT/awg-bot.sh" ]]; then
    SRC_ROOT="$UNPACK_ROOT"
    log "поставка распакована здесь: $SRC_ROOT"
    # Архив, если он остался рядом (скачали файлом, а не потоком) — уберём в конце
    for c in "$SRC_ROOT"/awg-bot.tgz "$SRC_ROOT"/../awg-bot.tgz; do
        [[ -f "$c" ]] && { TGZ="$(cd "$(dirname "$c")" && pwd)/$(basename "$c")"; break; }
    done
else
    if [[ -n "${1:-}" ]]; then
        [[ -f "$1" ]] || die "архив не найден: $1"
        TGZ="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
    else
        for c in "$SELF_DIR"/awg-bot.tgz "$SELF_DIR"/awg-bot-*.tgz ./awg-bot.tgz; do
            [[ -f "$c" ]] && { TGZ="$(cd "$(dirname "$c")" && pwd)/$(basename "$c")"; break; }
        done
        [[ -n "$TGZ" ]] || die "нет ни распакованной поставки рядом, ни awg-bot.tgz — скачай архив и распакуй его: tar xzf awg-bot.tgz && sudo bash install/awg-bot-install.sh"
    fi
    log "архив: $TGZ"
fi

# ── прошлая установка: обновить, снести и поставить заново, отмена ───────────
# Первая строка вывода — не конвейером в head: под pipefail head, вышедший на первой строке,
# роняет писателя SIGPIPE (141), и конвейер «падает», когда строк больше одной
ver_of() { local v; v="$(sed -nE 's/^__version__ *= *"([^"]+)".*/\1/p' "$1" 2>/dev/null)" || return; [[ -z "$v" ]] || printf '%s\n' "${v%%$'\n'*}"; }
old_line_db() {   # old_line_db ФАЙЛ — 0: база прежней линии (до 5.0): номера схемы нет (у 5.x он с первого запуска), а таблицы уже созданы
    # Номер — в заголовке файла SQLite (байты 60–63, старший первым): ни Python, ни sqlite3 до установки может не быть
    local a b c d
    [[ -s "$1" ]] || return 1
    read -r a b c d < <(od -An -tu1 -j60 -N4 "$1" 2>/dev/null) || return 1
    [[ -n "${d:-}" ]] || return 1
    (( a + b + c + d == 0 )) && grep -aqE 'CREATE TABLE (IF NOT EXISTS )?"?clients' "$1"
}
installed_role() {   # роль прошлой установки (AWG_CORE_ROLE в core.env); файла нет — пусто и строка об этом
    # проверка до конвейера: под pipefail упавший sed молча ронял установщик кодом 2
    local f="$ETC_DIR/core/core.env" r
    if [[ ! -f "$f" ]]; then
        log "роль прошлой установки не прочитана: нет $f — считаю её сервером AWG" >&2
        return 0
    fi
    r="$(sed -nE "s/^[[:space:]]*AWG_CORE_ROLE[[:space:]]*=[[:space:]]*[\"']?([a-z]+)[\"']?[[:space:]]*$/\1/p" "$f" 2>/dev/null)" || r=""
    [[ -z "$r" ]] || printf '%s\n' "${r%%$'\n'*}"
}
ver_lt() {   # $1 < $2 по X.Y.Z.P
    local low
    [[ -n "$1" && -n "$2" && "$1" != "$2" ]] && low="$(printf '%s\n%s\n' "$1" "$2" | sort -V)" \
        && [[ "${low%%$'\n'*}" == "$1" ]]
}
# Линия совместимости поставки (COMPAT_FLOOR в awgbot/core/compat.py, читается так же, как
# её версия): обновление скриптом идёт только между выпусками одной линии, установку ниже
# неё эта поставка не обновляет. Отказ — здесь, до `awg-bot update` и до остановки службы.
src_compat_floor() {
    local floor
    if [[ -n "${SRC_ROOT:-}" ]]; then
        floor="$(sed -nE 's/^COMPAT_FLOOR *= *"([0-9][0-9.]*)".*/\1/p' "$SRC_ROOT/awgbot/core/compat.py" 2>/dev/null)" || return
    else
        floor="$(tar -xzOf "$TGZ" --wildcards '*awgbot/core/compat.py' 2>/dev/null \
            | sed -nE 's/^COMPAT_FLOOR *= *"([0-9][0-9.]*)".*/\1/p')" || return
    fi
    [[ -z "$floor" ]] || printf '%s\n' "${floor%%$'\n'*}"
}
compat_floor_why() {   # compat_floor_why HAVE NEW — причина отказа, если установка HAVE ниже линии поставки NEW; иначе пусто
    local floor; floor="$(src_compat_floor)"
    if [[ -n "$1" && -n "$floor" ]] && ver_lt "$1" "$floor"; then
        printf 'установлена v%s, а поставка v%s обновляет установки не ниже v%s' "$1" "$2" "$floor"
    fi
}
upgrade42_run() {  # прежняя линия: перенос с 4.2.0 (install/lib/upgrade42-switch.sh); допуск и вопрос — его, отсюда только поставка
    # Не exec: временную распаковку после себя убирает этот процесс
    local dir="$SRC_ROOT" tmp="" rc=0
    if [[ -z "$dir" ]]; then
        tmp="$(own_tmp_dir)" || die "$OWN_TMP_WHY"
        dir="$tmp"
        tar xzf "$TGZ" -C "$dir" --no-same-owner || { rm -rf "${tmp:?}"; die "архив не распаковался: $TGZ"; }
    fi
    if [[ ! -f "$dir/install/lib/upgrade42-switch.sh" ]]; then
        [[ -z "$tmp" ]] || rm -rf "${tmp:?}"
        die "в архиве нет программы переноса — не та поставка?"
    fi
    bash "$dir/awg-bot.sh" __u42 go "$TGZ" || rc=$?
    [[ -z "$tmp" ]] || rm -rf "${tmp:?}"
    case "${SRC_ROOT:-}" in /tmp/awg-bot-install.*) rm -rf "${SRC_ROOT:?}" ;; esac
    exit "$rc"
}
upgrade42_open() {  # 0 — перенос с 4.2.0 не кончен: взведён возврат, не доведена уборка после удачи или идёт само переключение
    local d="/var/lib/awg-u42"
    [[ -d "$d" ]] || return 1
    [[ ! -e "$d/armed" && ! ( -e "$d/COMMIT" && -e "$d/prev" ) ]] || return 0
    case "$(systemctl is-active awg-u42-switch.service 2>/dev/null || true)" in
        active|activating|deactivating) return 0 ;;
    esac
    return 1
}
own_tmp_dir() {   # own_tmp_dir — временный каталог под архив с отметкой установщика; путь — на stdout
    # Уборка после обновления удаляет каталог архива, только если в нём отметка: каталог, где человек
    # сам положил архив (в /tmp тоже), остаётся со всем, что в нём лежит
    # Внутри $(…) set -e не действует: без проверок отказ mktemp (/tmp полон или только для чтения) дал бы
    # пустой путь, и отметка с архивом легли бы в корень
    local d
    # прямо в /tmp, мимо TMPDIR: уборка после обновления берёт только прямого потомка /tmp, и каталог в
    # ином месте остался бы навсегда
    d="$(mktemp -d /tmp/awg-bot-own.XXXXXX)" || return 1
    [[ -n "$d" ]] || return 1
    : > "$d/.awg-bot-installer-tmp" || { rm -rf "$d"; return 1; }
    printf '%s\n' "$d"
}
tgz_out_of_src() {   # архив из временного каталога поставки — в свой каталог (тот сейчас уберут); подпись выпуска, если есть, — рядом
    local sig="$TGZ.sig" d
    d="$(own_tmp_dir)" || die "$OWN_TMP_WHY"
    cp "$TGZ" "$d/awg-bot.tgz"; TGZ="$d/awg-bot.tgz"
    if [[ -f "$sig" ]]; then cp "$sig" "$TGZ.sig"; fi
}
awg_dir_ok() {  # awg_dir_ok КАТАЛОГ — 0: каталог конфигов AWG по форме и не каталог самой системы
    # Правило — то же, что у возврата на прежнюю версию (prev_data_dir_ok в install/lib/prevhost.sh; частей
    # поставки у установщика из архива нет, поэтому оно повторено здесь). Ответ сносимой установки уже
    # проверен ею, но из каталога ниже удаляются файлы от root: ответ /etc или /root не должен до этого дойти
    [[ "$1" =~ ^(/[A-Za-z0-9._+@-]+)+$ && ! "$1" =~ (^|/)\.\.?(/|$) ]] || return 1
    case "$1" in
        /etc/amnezia/*|/etc/wireguard|/etc/wireguard/*) ;;
        /etc/*|/usr/*|/bin/*|/sbin/*|/lib*|/boot/*|/proc/*|/sys/*|/dev/*|/root|/root/*|/etc|/usr|/bin|/sbin|/boot|/proc|/sys|/dev)
            return 1 ;;
    esac
    return 0
}
wipe_previous() {
    # Снять прошлую установку целиком, вместе с данными и настройками — то же,
    # что awg-bot uninstall с ответами «да» на все вопросы, плюс всё, что бот
    # поставил на хост: у шлюза — линк, юнит реассерта и таблицы (аплинк здесь
    # остаётся, в отличие от uninstall с удалением данных: установка идёт
    # следом, и связь шлюза с сервером AWG держит он), у ВПС — линки, обвязка
    # маршрутизации, резолвер, интерфейсы awg с пирами, таблица файервола.
    # Чистое поле для установки ниже.
    local role; role="$(installed_role)"
    # Конфиги AWG продукта узнаются до сноса состояния службы хоста и кода: признак своего конфига (модель
    # интерфейса у службы хоста, имя линка) и каталог из настроек знает команда самой установки — тем же
    # правилом, каким их бережёт возврат на прежнюю версию. Рядом могут лежать чужие конфиги (туннель
    # администратора с ключом, другой VPN) — их снос не трогает. Перечень не узнать (каталог в настройках
    # не по форме, команда не ответила) — каталог AWG не трогается вовсе
    local awg_dir="" awg_own="" awg_rc=0 awg_out=""
    if [[ "$role" != "gateway" ]]; then
        awg_out="$("$INSTALL_DIR/awg-bot.sh" __awg_own 2>/dev/null)" || awg_rc=$?
        awg_dir="${awg_out%%$'\n'*}"
        if [[ "$awg_rc" -eq 0 ]] && awg_dir_ok "$awg_dir"; then
            if [[ "$awg_out" == *$'\n'* ]]; then awg_own="${awg_out#*$'\n'}"; fi
        else
            awg_dir=""
        fi
    fi
    log "снимаю сервис, удаляю код, настройки и данные прошлой установки…"
    # Часть бота — только у сервера AWG: на шлюзе учётная запись и юнит awg-bot — не наши, их не трогаем
    if [[ "$role" != "gateway" ]]; then
        systemctl disable --now awg-bot 2>/dev/null || true
        rm -f /etc/systemd/system/awg-bot.service
    fi
    systemctl disable --now awg-agent 2>/dev/null || true
    # core — часть, которая трогает хост за бота: свой юнит, таблица блокировок
    # устройств и принятое состояние. Оставь их — снесённый core поднялся бы при
    # загрузке, а новая установка получила бы блокировки прошлой
    systemctl disable --now awg-core 2>/dev/null || true
    # юнит загрузки таблицы защиты сервера (на шлюзе его нет) — с таблицей ниже; новая установка поставит заново
    systemctl disable --now awg-bot-guard.service 2>/dev/null || true
    rm -f /etc/systemd/system/awg-agent.service \
          /etc/systemd/system/awg-core.service /etc/systemd/system/awg-bot.target \
          /etc/systemd/system/awg-bot-guard.service
    systemctl daemon-reload 2>/dev/null || true
    # пользователи частей — после их юнитов (userdel не снимает пользователя с идущими процессами)
    if [[ "$role" == "gateway" ]]; then :
    elif [[ -n "$role" ]]; then userdel awg-bot 2>/dev/null || true
    elif getent passwd awg-bot >/dev/null 2>&1; then
        log "учётная запись awg-bot оставлена: роль прошлой установки не прочитана, и чья она — не узнать"
    fi
    userdel awg-agent 2>/dev/null || true
    nft delete table inet awg_bot_drop 2>/dev/null || true
    nft delete table inet awg_bot_route 2>/dev/null || true
    # Прежние файлы конфигов интерфейсов, принятых службой хоста под управление (iface-prev), — файлы
    # администратора: их выносит команда сносимой установки тем же правилом, что снятие (в /root, 0600,
    # строкой). Не вынеслись или команда не ответила — остаются на месте, остальное состояние уходит. Вывод —
    # только свой (0 и 3): у сборки без глагола это справка посреди сноса, её отказ — как «не узнать»
    local ipv_rc=0 ipv_f ipv_has="" ipv_out=""
    ipv_out="$("$INSTALL_DIR/awg-bot.sh" __iface_prev_out 2>&1)" || ipv_rc=$?
    if [[ ( "$ipv_rc" -eq 0 || "$ipv_rc" -eq 3 ) && -n "$ipv_out" ]]; then printf '%s\n' "$ipv_out"; fi
    if [[ "$ipv_rc" -ne 0 ]]; then
        for ipv_f in /var/lib/awg-core/iface-prev/*.conf /var/lib/awg-core/iface-prev/*.conf.next; do
            if [[ -f "$ipv_f" ]]; then ipv_has=1; fi
        done
    fi
    # Обвязка сервера (линки, затем обвязка маршрутизации) снимается до сноса состояния службы хоста: в нём
    # лежит журнал возврата на прежнюю версию, и по нему копия обвязки не идёт за скриптом резолвера в
    # каталог установки — после оборванного обновления там может быть не целая версия, а уходит каталог
    # последним. Журнал возврата убирается не раньше, чем отработал последний, кто по нему судит
    local host_rolled=""
    if [[ "$role" != "gateway" ]]; then
        local f name routing_env
        # линки — в каталоге AWG сносимой установки (её ответ __awg_own выше), а не по пути по умолчанию: в
        # нестандартном каталоге их обвязка иначе осталась бы. Каталог не узнан — линки не трогаются, как и
        # весь каталог AWG (строка об этом — ниже)
        if [[ -n "$awg_dir" ]]; then
            for f in "$awg_dir"/awglink*.conf; do
                [[ -f "$f" ]] || continue
                name="$(basename "$f" .conf)"
                [[ -x /usr/local/sbin/routing-link-setup.sh ]] \
                    && LINK_IF="$name" sh /usr/local/sbin/routing-link-setup.sh --rollback >/dev/null 2>&1 || true
            done
        fi
        # значения обвязки (файл пишет core) — скрипту отката: своих умолчаний у него нет
        routing_env="$(grep -E '^[A-Z0-9_]+=[A-Za-z0-9./:_-]*$' /etc/awg-bot/core/routing.env 2>/dev/null || true)"
        # shellcheck disable=SC2086 # строки KEY=значение без пробелов — по слову на строку
        if [[ -x /usr/local/sbin/routing-host-setup.sh ]] \
                && env $routing_env sh /usr/local/sbin/routing-host-setup.sh --rollback >/dev/null 2>&1; then
            host_rolled=1
        fi
        rm -f /usr/local/sbin/routing-link-setup.sh /usr/local/sbin/routing-host-setup.sh
    fi
    if [[ -z "$ipv_has" ]]; then
        rm -rf /var/lib/awg-core
    else
        log "прежние конфиги интерфейсов вынести не вышло — оставлены в /var/lib/awg-core/iface-prev (в них закрытые ключи)"
        # записи приёма — прочь: новая установка по ним сочла бы интерфейс принятым и прислала бы ложное событие
        rm -f /var/lib/awg-core/iface-prev/*.json /var/lib/awg-core/iface-prev/*.json.next
        for ipv_f in /var/lib/awg-core/* /var/lib/awg-core/.[!.]*; do
            if [[ ( -e "$ipv_f" || -L "$ipv_f" ) && "${ipv_f##*/}" != "iface-prev" ]]; then rm -rf "$ipv_f"; fi
        done
    fi
    rm -f "$SELF_LINK"
    if [[ "$role" == "gateway" ]]; then
        [[ -x /usr/local/sbin/routing-gw-setup.sh ]] \
            && sh /usr/local/sbin/routing-gw-setup.sh --rollback >/dev/null 2>&1 || true
        rm -rf /etc/awg-gw /var/lib/awg-gw
        rm -f /usr/local/sbin/routing-gw-setup.sh /usr/local/sbin/awg-lan-lists.sh \
              /usr/local/sbin/awg-lan-domain.sh /usr/local/sbin/awg-lan-services.sh
        # юниты обвязки и своего резолвера VPN-транзита — и мимо скрипта обвязки (копии нет или она отказала),
        # как awg-bot uninstall: иначе файл юнита и ссылка автозагрузки остаются, и на загрузке юнит зовёт
        # пустоту; каталог резолвера /etc/awg-gw/dns ушёл с /etc/awg-gw. Системная служба dnsmasq и её
        # настройки не трогаются: на шлюзе ими может владеть OMV или его плагин
        local name
        for name in awg-link-gw.service awg-gw-dns.service awg-gw-guard.service; do
            [[ -f "/etc/systemd/system/$name" ]] || continue
            systemctl disable --now "$name" 2>/dev/null || true
            rm -f "/etc/systemd/system/$name"
        done
        systemctl daemon-reload 2>/dev/null || true
    else
        # ВПС — всё, что поставил бот (линки до шлюзов и обвязку условной
        # маршрутизации своими скриптами сняли выше, до сноса состояния службы
        # хоста): юниты обвязки, резолвер пользователей, интерфейсы awg продукта
        # с пирами пользователей (их awg-quick@ и конфиги; чужие остаются),
        # таблица файервола.
        # Пользователи после этого без доступа — об этом спрошено выше, отдельно.
        local f name
        # разрешения пересылки подсетей пользователей в чужой цепочке FORWARD: их хозяин — служба хоста,
        # она уже остановлена, и вернуть их некому. Снимаются все помеченные строки этой формы, с транзитом
        # и без, — спецификацией, не номером; ту же строку без метки ставит AmneziaWG — она не наша
        if command -v iptables >/dev/null 2>&1; then
            local fwd_d fwd_net
            iptables -w 5 -t filter -S FORWARD 2>/dev/null \
                | sed -n 's#^-A FORWARD \(-[sd]\) \([0-9./]*\) -m comment --comment "\{0,1\}awg-bot"\{0,1\} -j ACCEPT$#\1 \2#p' \
                | while read -r fwd_d fwd_net; do
                    iptables -w 5 -t filter -D FORWARD "$fwd_d" "$fwd_net" -m comment --comment awg-bot -j ACCEPT 2>/dev/null || true
                done || true
        fi
        # юниты обвязки — и мимо её скриптов (копии нет или она отказала), как awg-bot uninstall: иначе файл
        # юнита и ссылка автозагрузки остаются, и на загрузке юнит зовёт пустоту; у шаблона линков — каждый
        # включённый экземпляр
        for f in /etc/systemd/system/*.wants/awg-link@*.service; do
            if [[ -e "$f" || -L "$f" ]]; then systemctl disable --now "$(basename "$f")" 2>/dev/null || true; fi
        done
        for name in awg-bot-routing.service awg-link@.service; do
            [[ -f "/etc/systemd/system/$name" ]] || continue
            systemctl disable --now "$name" 2>/dev/null || true
            rm -f "/etc/systemd/system/$name"
        done
        # резолвер пользователей — свой экземпляр целиком: юнит и каталог (адреса пользователей и перехвата,
        # списки доменов); системная служба dnsmasq не трогается и не возвращается
        systemctl disable --now awgbot-dns 2>/dev/null || true
        rm -f /etc/systemd/system/awgbot-dns.service
        rm -rf /etc/awgbot-dns
        # резолвер админа («SMB в туннеле») — второй dnsmasq со своим юнитом
        systemctl disable --now awgbot-admin-dns 2>/dev/null || true
        rm -f /etc/systemd/system/awgbot-admin-dns.service
        ip link del awgadmdns 2>/dev/null || true
        rm -rf /etc/awgbot-admin-dns
        # перехват :53 и dummy резолвера снимает скрипт обвязки (dummy, чей адрес вшит в конфиги
        # пользователей, он оставляет); без скрипта или после его отказа — здесь, как awg-bot uninstall
        if [[ -z "$host_rolled" ]]; then
            nft delete table inet awg_bot_dns 2>/dev/null || true
        fi
        # dummy — без условия: отработавший скрипт оставляет его, когда не узнать, вшит ли адрес в конфиги
        # пользователей, а конфиги пользователей этот снос стирает следом; новая установка с резолвером
        # пользователей dummy не поднимает, и он остался бы насовсем
        ip link del awgdns0 2>/dev/null || true
        systemctl daemon-reload 2>/dev/null || true
        if [[ -n "$awg_dir" ]]; then
            local left=""
            while IFS= read -r name; do
                [[ "$name" =~ ^[A-Za-z0-9_.-]{1,15}$ ]] || continue
                systemctl disable --now "awg-quick@$name" 2>/dev/null || true
                awg-quick down "$name" >/dev/null 2>&1 || true
                # с хвостами: заготовки смены (.next, .prev, .join-prev) и недописанный файл службы хоста
                rm -f "$awg_dir/$name.conf" "$awg_dir/$name.conf".* "$awg_dir/.$name.conf".*
            done <<< "$awg_own"
            rm -f "$awg_dir"/.strip.*             # срез конфига продукта, оставленный оборванным возвратом
            # общий ключ сервера (кладёт awg-server-init.sh, этим именем) — свой: остался бы — каталог не опустел
            # бы никогда, а следующая чистая установка взяла бы прежний секрет вместо нового
            rm -f "$awg_dir/wireguard_psk.key"
            for f in "$awg_dir"/*.conf; do
                if [[ -f "$f" ]]; then left="${left:+$left }$(basename "$f" .conf)"; fi
            done
            if [[ -n "$left" ]]; then
                log "конфиги AWG, которые ведёт не awg-bot, оставлены: $left ($awg_dir)"
            else
                # каталог — только пустой: rmdir чужой файл не удалит
                rmdir "$awg_dir" 2>/dev/null || true
            fi
        elif [[ "$awg_rc" -eq 65 ]]; then
            log "каталог конфигов AWG в настройках прошлой установки не по форме — интерфейсы AWG и их конфиги не тронуты; свои сними руками: systemctl disable --now awg-quick@<имя>, удали <имя>.conf"
        else
            log "конфиги AWG прошлой установки не узнать: её команда не ответила — интерфейсы AWG и их конфиги не тронуты; свои сними руками: systemctl disable --now awg-quick@<имя>, удали <имя>.conf"
        fi
        rm -f /root/gw-awglink*.conf
        nft delete table inet awg_bot_guard 2>/dev/null || true
        nft delete table inet awg_bot_acct 2>/dev/null || true
        nft delete table inet awg_lan_map 2>/dev/null || true
        rm -f /etc/nftables.d/awg-bot-guard.nft
    fi
    rm -rf "$INSTALL_DIR" "$ETC_DIR" "$DATA_DIR" /var/lib/awg-bot-ui     # данные бота — вместе с данными агента
}
if [[ -n "${JOIN_TOKEN:-}" ]]; then
    # поставка рядом (кит сервера, свой архив), а не скачанный выпуск токена:
    # версия обязана совпасть — иначе шлюз встал бы не на версию набора
    if [[ -n "$SRC_ROOT" ]]; then
        src_ver="$(ver_of "$SRC_ROOT/awgbot/__version__.py")"
    else
        src_ver="$(tar -xzOf "$TGZ" --wildcards '*awgbot/__version__.py' 2>/dev/null \
                   | sed -nE 's/^__version__ *= *"([^"]+)".*/\1/p')" || src_ver=""
        src_ver="${src_ver%%$'\n'*}"
    fi
    [[ -z "$src_ver" || "$src_ver" == "$JOIN_VER" ]] \
        || die "поставка — v$src_ver, а команда подключения ставит агента v$JOIN_VER (версия сервера AWG) —
шлюз встал бы не на неё. Поставка для шлюза годится, когда сервер AWG и шлюзы на одной версии"
fi
# Незаконченный перенос — раньше всего остального: посреди него кода может не быть вовсе, или он уже новый, с файлом
# окружения службы хоста и без него, — ветки ниже приняли бы это за остаток или за рабочую установку 5.x. Ждать,
# вернуть прежнюю версию или довести уборку — решает сам перенос
if upgrade42_open; then
    [[ -z "${JOIN_TOKEN:-}" ]] \
        || die "здесь не закончен перенос на новую версию: сначала запустите этот же установщик без команды подключения"
    upgrade42_run
fi
# Установка до 5.0 (код стоит, файла окружения службы хоста нет) узнаётся по версии стоящего
# кода: ниже 5.0.0 — прежняя линия; версию не прочитать — тоже она (не узнать — не «новая»).
# Одно отсутствие core.env признаком не служит: его нет и у первой установки 5.x, оборванной
# между сборкой окружения и записью роли (чужой пользователь части, отказ useradd), — её код
# разложен целиком, версия читается; она идёт веткой остатка ниже, и повтор команды установки
# её доводит. Прежнюю установку этот установщик не читает, а снос без переноса оставил бы
# пользователей без доступа — ни обновления, ни установки начисто, ничего не трогаем
INSTALLED=0                     # рабочая установка 5.x: окружение кода и файл окружения службы хоста
if [[ -x "$INSTALL_DIR/venv/bin/python" ]]; then
    if [[ -f "$ETC_DIR/core/core.env" ]]; then
        INSTALLED=1
    else
        prev_ver="$(ver_of "$INSTALL_DIR/awgbot/__version__.py")" || prev_ver=""
        if [[ -z "$prev_ver" ]]; then
            die "здесь стоит awg-bot, версию стоящего кода не прочитать — это не рабочая установка 5.x: с 4.2.x на эту версию — только переносом. Этот установщик её не обновляет и не сносит — ничего не изменено"
        elif ver_lt "$prev_ver" "5.0.0"; then
            [[ -z "${JOIN_TOKEN:-}" ]] \
                || die "здесь стоит awg-bot v$prev_ver: сначала перенесите его на новую версию — этот же установщик без команды подключения; ключи и связь с сервером AWG сохранятся"
            upgrade42_run
        fi
    fi
elif [[ ! -f "$ETC_DIR/core/core.env" ]]; then
    # Прежняя линия с неработающим окружением Python (его снесло обновление ОС) — не остаток: уборка стёрла бы
    # её код, а перенос без него невозможен. То же — её данные без кода: 5.x такую базу не открывает
    prev_ver="$(ver_of "$INSTALL_DIR/awgbot/__version__.py")" || prev_ver=""
    if [[ -n "$prev_ver" ]] && ver_lt "$prev_ver" "5.0.0"; then
        die "здесь стоит awg-bot v$prev_ver, а его окружение Python не работает ($INSTALL_DIR/venv/bin/python): перенос на новую версию опирается на него. Почините прежнюю версию (python3 системы и окружение) и запустите установщик снова — ничего не изменено"
    fi
    if old_line_db "$DATA_DIR/bot.db"; then
        die "в $DATA_DIR лежат данные прежней версии awg-bot (до 5.0), а её кода нет: эта версия их не прочтёт. Верните прежнюю версию и перенесите её этим установщиком, либо уберите $DATA_DIR и $ETC_DIR сами, если данные не нужны, — ничего не изменено"
    fi
fi
if [[ -n "${JOIN_TOKEN:-}" && "$INSTALLED" -eq 1 ]]; then
    # Агент уже стоит — меню нет (повтор той же команды не ставит заново
    # то, что стоит): вопрос и сразу подключение; версия другая — сначала
    # обновление до выпуска токена, подключение — следом новым кодом
    inst_role="$(installed_role)"
    [[ "${inst_role:-server}" == "gateway" ]] \
        || die "здесь установлен сервер AWG, а команда подключения — для шлюза"
    have_ver="$(ver_of "$INSTALL_DIR/awgbot/__version__.py")" || have_ver=""
    # Номер идущего сопряжения — у агента (`__join --going`): new — шлюз ещё ни разу не был подключён, заменять
    # нечего и спрашивать не о чем; пусто — был, а сопряжения нет или отказано; агент не
    # ответил — тоже пусто, и вопрос задаётся, как при чужой команде. Его слова об отказе здесь не нужны: вопрос
    # говорит сам за себя. Вход — не труба установщика (её читает bash, а не агент)
    going=""
    if [[ -n "$JOIN_ID" ]]; then
        going="$("$INSTALL_DIR/awg-bot.sh" __join --going </dev/null 2>/dev/null)" || going=""
    fi
    if [[ -n "$JOIN_ID" && "$going" == "$JOIN_ID" ]]; then
        # та же команда ещё идёт (повтор после закрытого терминала) — не
        # спрашиваем: `__join` покажет код и ход
        log "эта команда подключения уже идёт — показываю ход"
    elif [[ "$going" == "new" ]]; then
        log "агент шлюза уже установлен (v${have_ver:-?}), но шлюз ещё не подключён — подключаю"
    else
        printf '%s[install]%s агент шлюза уже установлен (v%s) — подключаю это устройство заново\n' \
            "$c_info" "$c_off" "${have_ver:-?}" >&2
        if [[ "$ASSUME_YES" == "1" ]]; then
            log "по команде: прежние ключи линка будут заменены (--yes)"
        elif ! { : < /dev/tty; } 2>/dev/null; then
            die "спросить негде (нет терминала): по команде прежние ключи линка будут заменены — повтори с --yes"
        else
            read -r -p "${c_info}[install]${c_off} по команде: прежние ключи линка будут заменены. Продолжить? [y/N] " __a < /dev/tty
            [[ "$(printf '%s' "${__a:-n}" | tr '[:upper:]' '[:lower:]')" == "y" ]] || { log "отмена — ничего не изменено"; exit 0; }
        fi
    fi
    if [[ -n "$have_ver" && "$have_ver" == "$JOIN_VER" ]]; then
        case "${SRC_ROOT:-}" in /tmp/awg-bot-install.*) rm -rf "$SRC_ROOT" ;; esac
        trap - EXIT
        exec "$INSTALL_DIR/awg-bot.sh" __join              # токен — в AWG_JOIN_TOKEN
    fi
    # агент ниже линии поставки — этой поставкой он не обновляется (пока поставка ещё на месте)
    why="$(compat_floor_why "$have_ver" "$JOIN_VER")"
    [[ -z "$why" ]] || die "$why"
    if [[ -z "$TGZ" ]]; then
        tmp_own="$(own_tmp_dir)" || die "$OWN_TMP_WHY"
        TGZ="$tmp_own/awg-bot.tgz"
        tar czf "$TGZ" -C "$SRC_ROOT" .
    fi
    case "${SRC_ROOT:-}" in
        /tmp/awg-bot-install.*)
            case "$TGZ" in "$SRC_ROOT"/*) tgz_out_of_src ;; esac
            rm -rf "$SRC_ROOT" ;;
    esac
    cleanup=""
    case "$TGZ" in /tmp/*) cleanup="$(dirname "$TGZ")" ;; esac
    log "→ обновление ${have_ver:-?} → v$JOIN_VER, затем подключение"
    trap - EXIT
    # обновлению токен нужен только в конце (AWG_UPDATE_THEN_JOIN): вторая его копия в окружении
    # досталась бы pip, apt, сборке ядра и процессам частей — так же, как его снимает reconfigure
    unset AWG_JOIN_TOKEN
    # служебный вход обновления: человеческий update у шлюза отказывает по роли — обновляется он только с сервера
    AWG_UPDATE_KEEP=1 AWG_UPDATE_THEN_JOIN="$JOIN_TOKEN" AWG_UPDATE_CLEANUP="$cleanup" exec "$INSTALL_DIR/awg-bot.sh" __update "$TGZ"
fi
if [[ "$INSTALLED" -eq 1 ]]; then
    # Рабочая установка уже есть — обеим ролям одно и то же меню из трёх
    # пунктов. Обновление — только вверх и с сохранением данных: вопрос
    # «удалить ли данные» здесь не задаётся (AWG_UPDATE_KEEP), для этого есть
    # второй пункт.
    BOT="$INSTALL_DIR/awg-bot.sh"
    # Роль — та, что установлена (core.env), а не флаг запуска: команду для
    # шлюза могли скопировать на ВПС, и диалог обязан говорить о том хосте,
    # который будет снесён. Так же выбирает wipe_previous.
    inst_role="$(installed_role)"
    inst_role="${inst_role:-server}"
    have_ver="$(ver_of "$INSTALL_DIR/awgbot/__version__.py")" || have_ver=""
    if [[ -n "$SRC_ROOT" ]]; then
        new_ver="$(ver_of "$SRC_ROOT/awgbot/__version__.py")" || new_ver=""
    else
        new_ver="$(tar -xzOf "$TGZ" --wildcards '*awgbot/__version__.py' 2>/dev/null \
                   | sed -nE 's/^__version__ *= *"([^"]+)".*/\1/p')"
        new_ver="${new_ver%%$'\n'*}"
    fi
    newer=0; ver_lt "$have_ver" "$new_ver" && newer=1
    # установка ниже линии поставки — пункт 1 говорит, почему обновления нет
    floor_why=""; [[ "$newer" -eq 1 ]] && floor_why="$(compat_floor_why "$have_ver" "$new_ver")"
    # сервер без файла токена бота — первая установка оборвалась на шаге «Бот Telegram»: сказать, как её закончить
    unfinished=""
    [[ "$inst_role" != "server" || -e "$ETC_DIR/core/bot.env" ]] \
        || unfinished="установка не закончена: токен бота — sudo awg-bot reconfigure --bot, затем sudo awg-bot admin code"
    [[ -z "$unfinished" ]] || printf '%s[install:!]%s %s\n' "$c_err" "$c_off" "$unfinished" >&2
    # Лежит журнал возврата — в каталоге установки может быть не целая версия, и версия выше прочитана из
    # неё. Лечит не установщик, а сам хост: запуск службы хоста повторяет возврат. Слова — по виду журнала:
    # план обновления или прерванный возврат другого вида (rollback, сторож, откат набора)
    if [[ -f /var/lib/awg-core/prev-return ]]; then
        if grep -qx 'WHO=update' /var/lib/awg-core/prev-return 2>/dev/null; then
            printf '%s[install:!]%s %s\n' "$c_err" "$c_off" \
                "обновление прервано, и прежняя версия ещё не вернулась (план возврата лежит): устрани причину (journalctl -u awg-core) и запусти службу хоста — sudo systemctl start awg-core, она повторит возврат; снос с данными (пункт 2) — крайний случай" >&2
        else
            printf '%s[install:!]%s %s\n' "$c_err" "$c_off" \
                "возврат на прежнюю версию прерван (журнал возврата лежит): запусти службу хоста — sudo systemctl start awg-core, она доведёт его; снос с данными (пункт 2) — крайний случай" >&2
        fi
    fi
    # шлюз обновляется только вместе с сервером AWG: пункт 1 у него — куда идти, выбор — отказ этими же словами
    gw_upd="Обновление — только с сервера AWG («⬆️ Обновления» в боте сервера)"
    printf '\n%s[install]%s awg-bot уже установлен в %s: версия %s, в поставке %s. Что делаем?\n' \
        "$c_info" "$c_off" "$INSTALL_DIR" "${have_ver:-?}" "${new_ver:-?}" >&2
    # ниже линии поставки — причина у обеих ролей: сервер новой линии такой шлюз тоже не ведёт
    if [[ -n "$floor_why" ]]; then
        printf '  1) Обновление невозможно: %s\n' "$floor_why" >&2
    elif [[ "$inst_role" == "gateway" ]]; then
        printf '  1) %s\n' "$gw_upd" >&2
    elif [[ "$newer" -eq 1 ]]; then
        printf '  1) Обновить до %s, сохранив данные и настройки\n' "$new_ver" >&2
    else
        printf '  1) Обновление не нужно: установлена та же или более новая версия\n' >&2
    fi
    printf '  2) Удалить прошлую установку вместе с данными и настройками, затем чистая установка\n' >&2
    printf '  3) Отмена\n' >&2
    # без терминала (труба кита, ssh без -t) выбрать некому: отказ словами, а не «/dev/tty: No such device»
    upd_how="обновить: sudo awg-bot update"
    [[ "$inst_role" != "gateway" ]] || upd_how="обновить — только с сервера AWG («⬆️ Обновления» в боте сервера)"
    { : < /dev/tty; } 2>/dev/null \
        || die "спросить негде (нет терминала): awg-bot уже установлен в $INSTALL_DIR — $upd_how; снести и поставить заново — этот же установщик в терминале"
    read -r -p "Выбор [1-3]: " __ch < /dev/tty
    case "${__ch:-3}" in
        1)
            [[ -z "$floor_why" ]] || die "$floor_why"
            [[ "$inst_role" != "gateway" ]] || die "$gw_upd"
            [[ "$newer" -eq 1 ]] || die "обновление не требуется: установлена ${have_ver:-?}, в поставке ${new_ver:-?}"
            if [[ -z "$TGZ" ]]; then
                # поставка распакована, архива рядом нет — awg-bot update ждёт архив
                tmp_own="$(own_tmp_dir)" || die "$OWN_TMP_WHY"
                TGZ="$tmp_own/awg-bot.tgz"
                tar czf "$TGZ" -C "$SRC_ROOT" .
            fi
            # временное — прочь: каталог распаковки из трубы и собранный архив
            # никто после exec не уберёт; архив, если он в этом каталоге,
            # переезжает, а убрать его после обновления просим awg-bot
            cleanup=""
            case "${SRC_ROOT:-}" in
                /tmp/awg-bot-install.*)
                    case "$TGZ" in "$SRC_ROOT"/*) tgz_out_of_src ;; esac
                    rm -rf "$SRC_ROOT" ;;
            esac
            case "$TGZ" in /tmp/*) cleanup="$(dirname "$TGZ")" ;; esac
            log "→ обновление ${have_ver:-?} → $new_ver из $TGZ, данные и настройки сохраняются"
            AWG_UPDATE_KEEP=1 AWG_UPDATE_CLEANUP="$cleanup" exec "$BOT" update "$TGZ" ;;
        2)
            # шлюз без команды подключения после сноса не поставить: отказ до вопросов и до
            # единой команды на хосте, иначе хост остался бы без шлюза. Сюда команда подключения
            # не доходит (с ней и рабочей установкой — ветка выше), проверка та же, что перед остатком
            [[ "${ROLE:-}" != "gateway" || -n "${JOIN_TOKEN:-}" ]] || gw_join_missing
            printf '%s[install:!]%s Будут удалены: код, /etc/awg-bot (секреты и конфиг), /var/lib/awg-bot (БД, копии)' "$c_err" "$c_off" >&2
            if [[ "$inst_role" == "gateway" ]]; then
                printf ', линк до сервера AWG, юнит и таблицы обвязки, /etc/awg-gw, /var/lib/awg-gw. Аплинк остаётся.\n' >&2
            else
                printf ',\n  ЛИНКИ ДО ШЛЮЗОВ, обвязка условной маршрутизации, резолвер пользователей, ИНТЕРФЕЙСЫ AWG БОТА СО ВСЕМИ ПИРАМИ\n' >&2
                printf '  (чужие конфиги AWG в том же каталоге остаются).\n' >&2
                printf '  Пользователи останутся БЕЗ ДОСТУПА. Чтобы вернуть его, придётся заново добавить всех в бота\n' >&2
                printf '  и перевыпустить каждому конфигурацию; шлюзы — подключить заново командой из бота.\n' >&2
            fi
            printf '  Это необратимо. Резервную копию, если она нужна, забери с хоста до ответа.\n' >&2
            read -r -p "Точно удалить и поставить заново? [y/N]: " __a < /dev/tty
            [[ "${__a,,}" == "y" ]] || { log "отмена — ничего не изменено"; exit 0; }
            if [[ "$inst_role" != "gateway" ]]; then
                read -r -p "Напиши слово УДАЛИТЬ, чтобы подтвердить, что пользователи останутся без доступа: " __a < /dev/tty
                [[ "$__a" == "УДАЛИТЬ" ]] || { log "отмена — ничего не изменено"; exit 0; }
            fi
            # Снос — то же, что uninstall с ответами «да», и вход у него тот же: идёт обновление или откат, новая
            # версия под сторожем, служба хоста выполняет задание — отказ до сноса (75, причину сказала
            # установка). Иной код или скрипта нет — установка сломана или старше команды: снос идёт, как шёл
            gate_out=""; gate_rc=0
            if [[ -x "$BOT" ]]; then gate_out="$("$BOT" __install_gate 2>&1)" || gate_rc=$?; fi
            if [[ "$gate_rc" -eq 75 ]]; then printf '%s\n' "$gate_out" >&2; exit 1; fi
            wipe_previous
            log "прошлая установка снята — ставлю заново" ;;
        *)
            # отмена — не ошибка: обычная строка установщика и код 0
            if [[ "$inst_role" == "gateway" ]]; then
                log "отмена — ничего не изменено. Конфигурацию установленному агенту присылает сервер AWG по каналу конфигурации; подключить это устройство заново — командой подключения из бота сервера AWG"
            else
                if [[ -n "$unfinished" ]]; then log "отмена — ничего не изменено; $unfinished"
                else log "отмена — ничего не изменено (для действий: sudo awg-bot update | reconfigure | uninstall)"; fi
            fi
            exit 0 ;;
    esac
fi
# Полу-остаток (каталог есть, но рабочей установки нет) — прерванный uninstall/распаковка или
# первая установка, оборванная до файла окружения службы хоста (её окружение кода собрано).
# Не тупикуем: предлагаем дочистить и продолжить с нуля.
# Рабочей установки здесь уже нет (меню выше её снесло; шлюз без команды подключения
# оно до сноса не пускает): шлюз без команды — отказ до уборки остатка и до каталогов
[[ "${ROLE:-}" != "gateway" || -n "${JOIN_TOKEN:-}" ]] || gw_join_missing
if [[ -e "$INSTALL_DIR" ]]; then
    printf '%s[install:!]%s найден остаток прошлой установки в %s (без рабочей установки).\n' "$c_err" "$c_off" "$INSTALL_DIR" >&2
    # Вопрос с ответом «да» по умолчанию, и данные он не трогает (каталоги настроек и данных
    # остаются): без терминала (повтор кита после прерванной установки) или с --yes — тот же «да»
    if [[ "$ASSUME_YES" == "1" ]]; then
        log "остаток прошлой установки в $INSTALL_DIR убираю и ставлю с нуля (--yes)"; __a=y
    elif ! { : < /dev/tty; } 2>/dev/null; then
        log "терминала нет — остаток прошлой установки в $INSTALL_DIR убираю и ставлю с нуля"; __a=y
    else
        read -r -p "Удалить его и установить с нуля? [Y/n]: " __a < /dev/tty; __a="${__a:-y}"
    fi
    [[ "${__a,,}" == "y" ]] || die "прервано — уберите $INSTALL_DIR вручную и повторите"
    rm -rf "$INSTALL_DIR"; rm -f "$SELF_LINK"
fi
log "создаю каталоги ($INSTALL_DIR, $ETC_DIR, $DATA_DIR)…"
mkdir -p "$INSTALL_DIR" "$ETC_DIR" "$DATA_DIR"
# Каталог настроек — проход без чтения списка: агент и бот доходят до своих каталогов (их владельцев
# и режимы ставит awg-bot reconfigure), а файлы службы хоста с токеном бота и ключами в нём — root 0700
chmod 711 "$ETC_DIR"
chmod 700 "$DATA_DIR"

if [[ -n "$SRC_ROOT" ]]; then
    # Сорвалась установка на полпути (нет root, не та система, отказ визарда) —
    # временный каталог, скачанный трубой, за собой всё равно убираем. Снимаем
    # ловушку перед передачей управления awg-bot.sh: дальше уборка его.
    trap '[[ $? -eq 0 ]] || case "$SRC_ROOT" in /tmp/awg-bot-install.*) rm -rf "$SRC_ROOT" ;; esac' EXIT
    verify_archive "$TGZ" "$SRC_ROOT"
    note_installed_digest
    log "раскладываю код в ${INSTALL_DIR}…"
    # код читают агент и бот: каталоги, которые копия заводит, — не под унаследованным umask (sudo с 077)
    ( umask 022; shopt -s dotglob; cp -a "$SRC_ROOT"/. "$INSTALL_DIR"/ )
    chown -R root:root "$INSTALL_DIR"      # архив несёт uid машины, где собран
    chmod 0755 "$INSTALL_DIR"              # cp -a несёт и режим корня архива: код читают агент и бот (не root)
    rm -f "$INSTALL_DIR/.awg-bot-installer-tmp"    # отметка своего каталога распаковки — не часть поставки
    # архив и подпись, скачанные трубой в каталог распаковки, — тоже: `awg-bot update` без пути нашёл бы
    # этот архив рядом со скриптом и взял бы прежнюю поставку
    rm -f "$INSTALL_DIR/awg-bot.tgz" "$INSTALL_DIR/awg-bot.tgz.sig"
    # Установщик остаётся в /opt вместе с остальной поставкой: основной бот
    # собирает из своей установки поставку для шлюза (файл первого применения
    # везёт её с собой — с шлюза в России GitHub без туннеля не достать), и
    # без установщика внутри та была бы неполной. Обновление и так кладёт его.
else
    log "распаковываю код в ${INSTALL_DIR}…"
    tar xzf "$TGZ" -C "$INSTALL_DIR" --no-same-owner
    chown -R root:root "$INSTALL_DIR"      # архив несёт uid машины, где собран
    chmod 0755 "$INSTALL_DIR"              # tar несёт и режим корня архива: код читают агент и бот (не root)
    # архив может содержать один верхний каталог — нормализуем
    if [[ ! -f "$INSTALL_DIR/awgbot/__main__.py" ]]; then
        sub="$(ls -d "$INSTALL_DIR"/*/ 2>/dev/null || true)"; sub="${sub%%$'\n'*}"
        [[ -n "$sub" && -f "$sub/awgbot/__main__.py" ]] || die "в архиве нет awgbot/ — не та поставка?"
        ( shopt -s dotglob; mv "$sub"* "$INSTALL_DIR"/ ) && rmdir "$sub" 2>/dev/null || true
    fi
fi
[[ -f "$INSTALL_DIR/awg-bot.sh" ]] || die "в архиве нет awg-bot.sh — не та поставка?"
chmod +x "$INSTALL_DIR/awg-bot.sh"
# Код на месте целиком: план возврата прошлой установки и его исполнитель (awg-bot.sh PREV_RETURN,
# PREV_RETURN_RUN) — прочь, иначе новая установка отдала бы любую команду исполнителю прошлой
rm -rf /var/lib/awg-core/prev-return /var/lib/awg-core/prev-return.run /var/lib/awg-core/prev-return.run.part

log "симлинк $SELF_LINK → $INSTALL_DIR/awg-bot.sh"
ln -sf "$INSTALL_DIR/awg-bot.sh" "$SELF_LINK"

# ── передать управление внутреннему инструменту (он настроит и подчистит нас) ─
log "запускаю мастер настройки…"
# Убрать за собой: архив и каталог распаковки. Каталог сносим ТОЛЬКО если он
# временный (/tmp, /var/tmp) — человек мог распаковать поставку и к себе в
# свой каталог, и удалять её там мы не вправе. Во временном — только свой (с
# отметкой установщика): это решает cleanup_delivery. Сам установщик, запущенный
# из поставки человека, — его файл: каталога нет — пусто, не путь установщика.
CLEANUP_DIR=""
case "${SRC_ROOT:-}" in
    /tmp/*|/var/tmp/*|/private/tmp/*) CLEANUP_DIR="$SRC_ROOT" ;;
esac
trap - EXIT
exec "$INSTALL_DIR/awg-bot.sh" reconfigure --first-run --role "$ROLE" ${EXTRA[@]+"${EXTRA[@]}"} \
     --cleanup "$CLEANUP_DIR" "$TGZ"
