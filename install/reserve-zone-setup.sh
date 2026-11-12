#!/bin/bash
#
# reserve-zone-setup.sh — гостевая зона резерва (netns awg-guest) на ВПС.
#
# Зона — сетевое пространство, в котором живут стороны постоянных линков
# шлюзов основы (всегда, пока есть пара — «оболочка») и, только на время
# переезда, клоны интерфейсов основы (основного и, если он есть, окна
# переезда профилей), veth к хосту, dnsmasq зоны и гость (основной бот основы в гостевом
# режиме). UDP-сокеты интерфейсов AmneziaWG остаются у
# хоста: интерфейс создаётся в пространстве хоста, переносится в зону и там
# переименовывается; порт слушает хост, расшифрованный пакет выходит в зоне.
# На этом стоит вся схема, поэтому --selftest проверяет это на модуле ядра
# хоста.
#
# Запуск: root (кроме --plan); секретное — только через stdin и в хранилище в
# памяти, в argv и на постоянный диск не попадает. Окружение:
#   RSV_ZONE=awg-guest        имя пространства (и пространства журнала гостя)
#   ZONE_CIDR=169.254.77.0/30 veth гостя (хост .1, зона .2)
#   ZONE_RF_CIDR=169.254.77.4/30  veth РФ-трафика к шлюзам резерва (хост .5, зона .6)
#   ZONE_TG_CIDR=169.254.77.8/30  veth выхода агентов шлюзов основы в Telegram при мёртвом
#                             аплинке (хост .9, зона .10): постоянный, в оболочке; из зоны
#                             через него — только tcp 443 на набор Telegram с адресов
#                             шлюзов в /30 линков, ≤ 8 соединений с источника (таблица
#                             маршрутов TG_TABLE=153 по источнику, не main зоны);
#                             awggx-h у хоста, awggx-n в зоне
#   ZONE_POOL=169.254.96.0/19 пул NETMAP: подсеть каждого клона 1:1 на свой блок той же
#                             длины (хост видит устройства основы поодиночке — CAKE
#                             делит загрузку по ним, а не по сайтам назначения)
#   INSTALL_DIR=/opt/awg-bot  где код (ExecStart юнита гостя)
#   RSV_RUN=/run/awg-bot-guest  хранилище гостя в памяти (tmpfs: размер — GUEST_STORE_MB, ниже)
#   RSV_VAR=/var/lib/awg-bot-guest  на диске только шифротекст под K: rep.bin
#                             (снимок базы гостя) или jrn/ (журнал данных гостя)
#   RSV_STATE_DIR=/run/awg-bot/rsv  state.json, open.status, guest.sock; конфиг резолвера зоны
#                             (dnsmasq.conf), проверенные списки (dnsmasq-rf.conf), отметка их
#                             применения (dnsmasq-rf.applied) и resolv.conf гостя — гость сюда не пишет
#   RSV_LINKS_DIR=/var/lib/awg-bot/reserve/links  конфиги сторон постоянных линков
#   RSV_SELFTEST_PORT=45999   порт пробы --selftest
# Пути (RSV_ZONE, RSV_RUN, RSV_VAR, RSV_STATE_DIR, RSV_LINKS_DIR) и подсети
# (ZONE_CIDR, ZONE_RF_CIDR, ZONE_TG_CIDR, ZONE_POOL, RF_TABLE) обёртка awgbot/infra/rsvzone.py передаёт
# при КАЖДОМ вызове — из тех же констант и настроек, что у бота (стороны линков
# — по текущему каталогу данных); умолчания выше — для ручного запуска.
# Состояние зоны и разбор JSON — python бота ($INSTALL_DIR/venv/bin/python),
# запасной — системный python3; нет ни того, ни другого — режимы, которые
# пишут состояние, отказывают (состояние не затирается).
# и по режимам (их кладёт обёртка awgbot/infra/rsvzone.py): --take — GUEST_IF
# (имя клона, awg0), GUEST_ADDR (адрес клона cidr, обязателен), GUEST_DNS
# (адреса резолвера зоны через пробел), GUEST_UPSTREAMS, GUEST_ADMIN (адреса
# устройств админа), GUEST_EXTRA («имя=cidr …» — дополнительные клоны: интерфейсы
# окна переезда профилей, их конфиги процесс открытия уже положил в
# $RUN/awg/<имя>.conf), GUEST_CHANNEL_PORT (гостевой канал с линков шлюзов в
# зону, 8787; бот передаёт его и при --shell — routing.link_channel_port
# резерва), GUEST_MEMORY_MB (потолок памяти юнита гостя, МБ, не меньше 400:
# MemoryMax, MemoryHigh — 4/5 его: вес гостя в работе, выше которого ядро его
# тормозит, а до MemoryMax остаётся четверть; процесс открытия считает его от размера
# базы основы, бот резерва при --guest-mem — от базы гостя перед своим стартом
# гостя), GUEST_STORE_MB (и при --store: размер tmpfs хранилища гостя, МБ, от
# 32 до 4096 — мусор или меньше 32 даёт 32, больше 4096 — 4096; бот резерва считает
# его от размера базы основы и снимка rep.bin, процесс открытия — от размера базы до записи и после журнала;
# уже смонтированный tmpfs перемонтируется этим размером, без значения — не трогается),
# RF_TABLE (таблица РФ-доступа хоста для трафика из awggr-h; 100 —
# умолчание routing.table, обёртка его не передаёт); --serve — WEBHOOK_PORT; --relay — RELAY_TO (адрес:порт основы).
# Форма значений проверяется до любых действий: подсети зоны (ZONE_CIDR,
# ZONE_RF_CIDR, ZONE_TG_CIDR — a.b.c.d/n), TG_TABLE и RF_TABLE (числа), RSV_ZONE
# (имя: буквы, цифры, «_.-», до 15 знаков), каталоги (RSV_RUN, RSV_VAR,
# RSV_STATE_DIR, RSV_LINKS_DIR, INSTALL_DIR — абсолютные, не короче двух
# уровней, без «..»); при --take — GUEST_IF (имя), GUEST_ADDR (cidr),
# GUEST_PROBE_ADDR и GUEST_PROBE_NET. Не по форме — отказ («ОШИБКА: …», код 1), ничего
# не меняется. Элементы списков (GUEST_ADMIN, GUEST_EXTRA, адреса из конфигов
# сторон линков и из state.json) не по форме пропускаются — в таблицу зоны и в
# команды идут только адреса, подсети и имена.
#
# Гостевой экземпляр работает не от root: пользователь и группа awg-guest (системные,
# без своего каталога и входа; заводит --store и --take, повтор безвреден), две
# сетевые привилегии — внешними (AmbientCapabilities). Хранилище ($RUN) и диск ($VAR)
# до первого запуска гостя отдаются ему (--take: после всех записей скрипта, обходом по
# дескрипторам без следования ссылкам; гость уже работает — --take отказывает); root им
# после этого не доверяет: пишет туда только закладкой (guest_put — каталог открывается
# без следования ссылкам, файл новым и подменой имени, владелец — гость) и читает
# оттуда только данные (guest_get — без следования ссылке, только обычный файл в
# пределе). Что читает root как конфиг (резолвер зоны, resolv.conf гостя), лежит в
# каталоге состояния зоны, куда гость не пишет. Хранилище перед процессом открытия
# монтируется заново пустым (--store-fresh): в нём могли остаться файлы и ссылки
# прежнего гостя.
#
# Порог привилегированных портов в зоне (net.ipv4.ip_unprivileged_port_start,
# --shell и --take) — наименьший из портов вебхука WEBHOOK_PORTS: гость слушает
# вебхук без права CAP_NET_BIND_SERVICE, порты ниже порога (53 резолвера) ему закрыты.
# Песочница юнитов зоны: гость и резолвер зоны не видят /run/awg-core (сокет
# core хоста — гость к нему не ходит, у него своё пространство) и не пишут в
# контрольные группы (ProtectControlGroups). systemd хоста им закрыт: канал к
# менеджеру systemd дал бы запуск любого юнита и любой команды мимо песочницы
# (резолвер зоны стартует от root). Закрыты (InaccessiblePaths) личный сокет
# менеджера /run/systemd/private (им ходит systemctl от root), его
# varlink-сокет /run/systemd/io.systemd.Manager (новые systemd), системная шина
# /run/dbus/system_bus_socket (systemd1 и logind: systemd-run, busctl,
# systemctl без личного сокета) и FIFO /run/initctl (смена уровня работы
# старым telinit). Журнал гость пишет в своё пространство журнала
# (LogNamespace): сокеты журнала открыты. Резолвер зоны по новым спискам
# гость не перезапускает: он только кладёт файл $RUN/dnsmasq-rf.conf, а
# юнит наблюдения за путём (awg-bot-guest-dns-reload.path, ставит --take)
# зовёт разовый юнит перезапуска (awg-bot-guest-dns-reload.service, режим
# --dns-apply): тот читает файл гостя без следования ссылке и в пределе
# DNS_LISTS_MAX, проверяет каждую строку той же формой, что и сам гость
# (infra/routing/feeds.py, _LINE_OK), кладёт проверенную копию в каталог
# состояния зоны — её и читает резолвер, — перезапускает резолвер и кладёт
# туда же копию списков, с которыми он поднят ($STATE_DIR/dnsmasq-rf.applied):
# по ней гость узнаёт, что перезапуск прошёл. Не прошло — резолвер не тронут,
# отметки нет, строка в журнал (без содержимого файла).
# Снятие (--relay, --teardown) останавливает наблюдение, --wipe убирает оба
# юнита. Блокировки гостя — таблица
# inet awg_bot_drop в пространстве зоны; её ставит сам гость, скрипт её не
# пишет (снимается вместе с пространством).
#
# Таблица nft зоны — inet awg_guest (input/forward с политикой drop, цепочка
# zone_post — наружу через veth: подсети клонов NETMAP 1:1 на блоки ZONE_POOL,
# прочее (гость, резолвер зоны), РФ-veth и veth awggx — маскарад; набор
# tg_out4 — диапазоны Telegram для выхода агентов шлюзов основы; вход к
# ответчику кворума на втором адресе клона — только с подблока линии,
# с блока зондов 169.254.88.0/24 прочее и пересылка — drop). Таблицу с NETMAP
# ядро ниже 5.8 отвергает — тогда маскарад для всех и строка ВНИМАНИЕ (netmap
# в state.json пуст, netmap_why=kernel). Рисуется целиком при каждом
# вызове (delete + create: повторные --shell/--take правил не дописывают); вход
# вебхука с veth (iifname awggv-n ip daddr <адрес зоны> tcp dport <порт>) — с
# --serve, когда порт известен (webhook_port из state.json). Файервол ХОСТА
# (порты клонов, маскарад veth и блоков пула, пересылка из awggv-h только во внешние интерфейсы
# хоста, из awggr-h — в линки слотов, из awggx-h — только во внешние интерфейсы
# на tcp 443 набора tg_out4, вход к ответчику кворума на awg0, DNAT вебхука с набора
# tg_pool4 и обучение пула набором tg_seen4, пересылка хвоста в relay по всем
# портам клонов — каждый на тот же порт основы) этот
# скрипт НЕ пишет: его рисует бот по состоянию зоны (state.json) в таблице
# awg_bot_guard. Скрипт также НЕ переносит данные основы (хранилище гостя
# заполняет tools/rsvopen.py между --store-fresh и --take), НЕ меняет DNS и НЕ ставит
# вебхук Telegram — это делают процесс открытия и гость.
#
# Режимы:
#   --plan        без root: store=tmpfs-noswap|ramfs, cake=yes|no, netns=, awg=,
#                 webhook_port=<свободный из 443/80/88/8443|none>, zone=present|absent,
#                 dnsmasq=yes|no (без dnsmasq резолвер зоны не поднимется),
#                 conntrack=yes|no (без него --relay-flush не переведёт живые
#                 потоки), python=yes|no (для состояния зоны); dnsmasq, python и
#                 webhook_port бот читает в готовность направления «к себе»
#                 (поле zone в st). Пакеты dnsmasq и conntrack скрипт НЕ ставит:
#                 по строкам «=no» их ставит бот (apt-get) при включении
#                 готовности, сопряжении и раз в 6 часов, пока чего-то нет
#   --selftest    «сокет у хоста» и диапазон keepalive на установленном модуле;
#                 код 0 — обе гипотезы подтверждены, строки RESULT_*
#   --shell       зона-оболочка: пространство, lo, таблица nft зоны, стороны
#                 постоянных линков шлюзов основы из $LINKS_DIR/<имя>.conf
#                 (интерфейс создаётся у хоста, awg setconf без расширений
#                 awg-quick — их setconf не знает (quick_strip), — перенос в
#                 зону, имя awglink<N>, адрес из Address; уже стоящей стороне —
#                 тот же срез через awg syncconf (новые ключи шлюза основы без
#                 пересоздания), адрес — ip addr replace); постоянный veth awggx (ZONE_TG_CIDR) и правила
#                 `ip rule from <адреса шлюзов /30> lookup TG_TABLE` — выход агентов
#                 шлюзов основы в Telegram (в состоянии tg=up; не создался —
#                 строка ВНИМАНИЕ, оболочка встаёт без него; --take, --relay,
#                 --teardown и --wipe его не трогают). Конфиги пишет бот резерва по `slots` основы и
#                 зовёт этот режим; порты сторон во вход хоста открывает
#                 файервол хоста (бот), не скрипт
#   --store-fresh хранилище заново пустым перед процессом открытия (его зовёт служба
#                 хоста при запуске открытия): гость работает — отказ, ничего не тронуто;
#                 смонтированное — снять (umount -l) и смонтировать как --store
#   --dns-apply   разовый юнит перезапуска резолвера зоны (см. выше): проверенные
#                 списки гостя — в каталог состояния, перезапуск, отметка
#   --store       хранилище гостя в памяти ($RUN: env, conf, data, awg): tmpfs
#                 с noswap (ядро 6.4+), иначе — и если noswap не принят — ramfs,
#                 свопируемого tmpfs не бывает. Перед процессом открытия его
#                 монтирует бот резерва в пространстве хоста (из песочницы
#                 юнита открытия смонтированное хосту не видно), а служба
#                 хоста при запуске открытия монтирует его заново пустым
#                 (--store-fresh); заполняет процесс открытия до --take.
#                 Заводит пользователя гостя (до хранилища). Размер tmpfs — GUEST_STORE_MB;
#                 уже смонтированный tmpfs с ним перемонтируется (mount -o
#                 remount,size= — размер у файловой системы общий, его видят
#                 все пространства монтирования): так процесс открытия
#                 растит хранилище под базу до записи и при --take
#   --take        переезд (GUEST_PROBE_ADDR — второй адрес клона cidr для ответчика кворума,
#                 GUEST_PROBE_NET — подблок линии, GUEST_PROBE_PORT — порт ответчика, 8789:
#                 в таблицу зоны — вход к ответчику только с подблока, пересылки с блока зондов
#                 169.254.88.0/24 нет; состояние — probe_addr/probe_net/probe_port):
#                 хранилище гостя в памяти ($RUN), veth ×2 (awggv —
#                 гость и пользователи наружу; awggr — РФ-трафик пользователей
#                 основы к шлюзам резерва: на awggr-h proxy ARP и
#                 `ip rule iif awggr-h lookup $RF_TABLE pref 150`; маршрут в
#                 awggr-n в зоне ставит сам гость (запасной слот),
#                 пересылку только в линки слотов и маскарад — файервол хоста),
#                 клон из stdin (GUEST_IF, GUEST_ADDR cidr, GUEST_DNS «адреса
#                 через пробел», GUEST_UPSTREAMS, GUEST_CHANNEL_PORT) и
#                 клоны GUEST_EXTRA из хранилища (нет конфига или клон не
#                 встал — строка ВНИМАНИЕ, переезд идёт без него); в
#                 state.json — iface/port первого клона и ifaces/ports
#                 всех (через пробел; правила таблицы зоны — на все), dnsmasq
#                 зоны (конфиг и проверенные списки — в $STATE_DIR) и
#                 $STATE_DIR/resolv.conf на него (юнит гостя видит его как
#                 /etc/resolv.conf: заглушка хоста 127.0.0.53 в зоне не
#                 отвечает), юнит гостя от пользователя гостя с песочницей и
#                 пространством журнала; хранилище и диск — пользователю гостя
#                 последним шагом перед запуском (guest_hand); гость уже работает —
#                 отказ, ничего не тронуто;
#                 бот стартует без права отвечать (его даёт бот резерва).
#                 Подсети клонов — на блоки ZONE_POOL (NETMAP в таблице зоны,
#                 маршрут блока через awggv-h у хоста); в state.json —
#                 netmap «подсеть=блок …» (пусто — NETMAP не встал, маскарад;
#                 причина — netmap_why: kernel — nft отверг, pool — в ZONE_POOL
#                 нет свободного блока или подсети не влезают, bad_pool — пул
#                 не разобран), netmap_miss — клоны без блока при частичном
#                 плане (ВНИМАНИЕ; CAKE тогда dual-dsthost)
#                 Оболочки нет — ставит её сам шагом --shell (стороны линков —
#                 какие есть, нет — без них); GUEST_ADMIN —
#                 адреса устройств админа основы: в state.json (admin), из
#                 него — в набор admin4 при каждой перерисовке таблицы зоны
#   --serve       обслуживание: состояние serving (порт гостя для файервола
#                 хоста — его рисует бот), таблица зоны заново со входом
#                 вебхука с veth, CAKE на внешнем интерфейсе
#                 (triple-isolate nat — при NETMAP на всех клонах, иначе dual-dsthost nat), если
#                 есть модуль sch_cake (иначе cake=absent, дисциплина не
#                 тронута; CAKE, стоявший там до зоны, — с параметрами админа —
#                 не трогается: cake=kept); без клона отказывает («сначала --take»)
#   --restart-clone  клоны (все из ifaces) вниз, setconf из текущих конфигов
#                 хранилища (прочитаны без следования ссылкам и по форме, срез —
#                 вводом awg, не файлом гостя), вверх — только для оператора: гость
#                 перезапускает клон сам изнутри зоны (ip netns exec в
#                 его песочнице недоступен)
#   --relay       возврат: гость и dnsmasq остановлены, клоны, veth и
#                 правило iif awggr-h сняты, состояние relay (RELAY_TO=IP:порт
#                 основы — правило пересылки рисует бот, со счётчиком: по нему
#                 он снимает пересылку после тишины; ports остаются —
#                 пересылаются все)
#   --relay-flush записи conntrack по портам клонов (state.json ports) — прочь:
#                 NAT привязан к первому пакету потока, и живые потоки пользователей
#                 встают под DNAT хвоста только после сброса. Бот зовёт ПОСЛЕ
#                 перерисовки файервола хоста с DNAT (иначе поток, пришедший
#                 между --relay и перерисовкой, завёл бы запись без NAT) и ещё
#                 раз на clone_up каждого открытия, после перерисовки уже без
#                 DNAT: запись под DNAT хвоста живёт и после снятия правила,
#                 пока по ней идут пакеты; без утилиты conntrack — строка ВНИМАНИЕ
#   --guest-mem   потолок памяти юнита гостя заново (GUEST_MEMORY_MB, как при --take):
#                 MemoryMax и MemoryHigh в его юните, daemon-reload. Бот резерва
#                 зовёт перед каждым своим стартом гостя — база гостя после
#                 обслуживания (реплика при передаче бота, снимок rep.bin) больше
#                 той, по которой юнит писался при --take; без юнита — отказ
#   --teardown    остановить гостя и dnsmasq зоны, снять клоны, veth и
#                 правило iif awggr-h (без
#                 пересылки) — состояние idle; хранилище, rep.bin и jrn/ остаются;
#                 экземпляр журнала гостя (systemd-journald@<зона>) остановлен, если
#                 гость не работает; отказ юнитов зоны в systemd сброшен (reset-failed)
#   --wipe        хранилище гостя, $VAR целиком (rep.bin, журнал данных гостя
#                 jrn/), конфиг, списки и отметка резолвера зоны и resolv.conf
#                 гостя в $STATE_DIR, журнал гостя в journald — прочь, отказ юнитов
#                 зоны сброшен (экземпляр журнала гостя остаётся — его снимает --teardown); CAKE —
#                 прежняя дисциплина; зона остаётся оболочкой. В фазе relay
#                 фаза и адрес основы остаются (пересылка хвоста живёт до
#                 конца relay), сбрасывается только порт вебхука
#   (`awg-bot reserve teardown` — аварийно --teardown и затем --wipe; так же
#   зону снимают awg-bot uninstall — копией скрипта, сделанной до удаления
#   кода, — переустановка со сносом данных и удаление пары)
#   --status      состояние строками key=value (zone, tg=up|down — veth awggx в зоне,
#                 phase, iface, ifaces, netmap, netmap_why, netmap_miss, store, guest, rep)
# Таблица зоны, отвергнутая nft, — отказ режима (--shell, --take, --serve):
# прежняя таблица остаётся, звать следующий шаг нельзя. Таблицу с NETMAP
# отвергнутой не считают, пока nft принимает её же без NETMAP (маскарад,
# строка ВНИМАНИЕ).
set -u

ZONE="${RSV_ZONE:-awg-guest}"
NS="/run/netns/$ZONE"
RUN="${RSV_RUN:-/run/awg-bot-guest}"
VAR="${RSV_VAR:-/var/lib/awg-bot-guest}"
STATE_DIR="${RSV_STATE_DIR:-/run/awg-bot/rsv}"
STATE="$STATE_DIR/state.json"
LINKS_DIR="${RSV_LINKS_DIR:-/var/lib/awg-bot/reserve/links}"
INSTALL_DIR="${INSTALL_DIR:-/opt/awg-bot}"
ZONE_CIDR="${ZONE_CIDR:-169.254.77.0/30}"
ZONE_RF_CIDR="${ZONE_RF_CIDR:-169.254.77.4/30}"
ZONE_TG_CIDR="${ZONE_TG_CIDR:-169.254.77.8/30}"
TG_TABLE="${TG_TABLE:-153}"
# набор Telegram — тот же, что TG_NETS обвязки шлюза и TG_RANGES агента
TG_NETS="91.108.4.0/22 91.108.8.0/22 91.108.12.0/22 91.108.16.0/22 91.108.20.0/22 91.108.56.0/22 149.154.160.0/20 185.76.151.0/24"
ZONE_POOL="${ZONE_POOL:-169.254.96.0/19}"
RF_TABLE="${RF_TABLE:-100}"
VH="awggv-h"; VN="awggv-n"; RH="awggr-h"; RN="awggr-n"; XH="awggx-h"; XN="awggx-n"
UNIT="/etc/systemd/system/awg-bot-guest.service"
DNS_UNIT="/etc/systemd/system/awg-bot-guest-dns.service"
DNS_PATH_UNIT="/etc/systemd/system/awg-bot-guest-dns-reload.path"          # наблюдение за файлом списков резолвера
DNS_RELOAD_UNIT="/etc/systemd/system/awg-bot-guest-dns-reload.service"     # перезапуск резолвера по нему
# systemd хоста — юнитам зоны закрыт (см. шапку): личный сокет менеджера, его varlink, системная шина, initctl
NO_SYSTEMD="-/run/systemd/private -/run/systemd/io.systemd.Manager -/run/dbus/system_bus_socket -/run/initctl"
JOURNAL_CONF="/etc/systemd/journald@$ZONE.conf"
WEBHOOK_PORTS="443 80 88 8443"
GUEST_USER="awg-guest"                     # пользователь гостевого экземпляра (реестр владения: core.zone)
ZONE_SCRIPT="$INSTALL_DIR/install/reserve-zone-setup.sh"   # этот скрипт в поставке: его зовёт юнит перезапуска резолвера
DNS_LISTS_MAX=$(( 16 << 20 ))              # предел файла списков гостя — тот же, что у списков резолвера хоста
CLONE_CONF_MAX=$(( 8 << 20 ))              # предел конфига клона в хранилище (4096 пиров с запасом)

say() { printf '%s\n' "$*"; }
die() { printf 'ОШИБКА: %s\n' "$*" >&2; exit 1; }
# python для состояния и разбора JSON: интерпретатор бота (venv), запасной — системный
PY="$INSTALL_DIR/venv/bin/python"; [ -x "$PY" ] || PY="$(command -v python3 2>/dev/null || true)"
need_root() { [ "$(id -u)" -eq 0 ] || die "нужен root"; }
nsx() { ip netns exec "$ZONE" "$@"; }

# ── пользователь гостя и его каталоги ───────────────────────────────────────
guest_user_ensure() {   # системный пользователь и группа гостя, без своего каталога и входа; повтор безвреден
    id -u "$GUEST_USER" >/dev/null 2>&1 && return 0
    useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin "$GUEST_USER" \
        || die "пользователь $GUEST_USER не заведён"
}
guest_ids() {   # «uid gid» пользователя гостя; нет его — код 1
    local u g
    u="$(id -u "$GUEST_USER" 2>/dev/null)" && g="$(id -g "$GUEST_USER" 2>/dev/null)" || return 1
    [[ "$u" =~ ^[0-9]+$ && "$g" =~ ^[0-9]+$ ]] && printf '%s %s' "$u" "$g"
}
# Каталог гостя может подменить ссылкой любое звено под собой — и после проверки тоже,
# поэтому путь не разбирается по имени: каталог открывается от корня по звену без следования
# ссылкам, дальше всё — относительно его дескриптора. put — новый временный файл (O_EXCL,
# без ссылки), владелец и права дескриптором до данных, на место — переименованием (ссылку
# на месте имени оно заменяет, а не проходит); get — только обычный файл не больше предела
# (канал или устройство на месте файла — отказ, а не ожидание писателя)
ZONE_PY='
import os, stat, sys
def walk(path):
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    for part in [p for p in path.split("/") if p]:
        nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
        os.close(fd)
        fd = nxt
    return fd
def hand(d, uid, gid, dev):
    # каталог — уже открытый без следования ссылкам: владелец и права — по дескриптору; звенья ниже —
    # относительно него: каталог открывается без следования, иное — сменой владельца самого звена
    # (ссылка остаётся ссылкой); жёсткая ссылка на файл (в каталогах гостя их не бывает) — чужой файл,
    # не передаётся; в чужую файловую систему не спускаемся
    os.fchown(d, uid, gid)
    os.fchmod(d, 0o700)
    if os.fstat(d).st_dev != dev:
        return
    for name in os.listdir(d):
        st = os.stat(name, dir_fd=d, follow_symlinks=False)
        if stat.S_ISDIR(st.st_mode):
            sub = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=d)
            try:
                hand(sub, uid, gid, dev)
            finally:
                os.close(sub)
        elif not (stat.S_ISREG(st.st_mode) and st.st_nlink > 1):
            os.chown(name, uid, gid, dir_fd=d, follow_symlinks=False)
if sys.argv[1] == "hand":
    top = walk(sys.argv[2])
    hand(top, int(sys.argv[3]), int(sys.argv[4]), os.fstat(top).st_dev)
    sys.exit(0)
op, path, name = sys.argv[1:4]
if not name or "/" in name or name in (".", ".."):
    sys.exit(2)
d = walk(path)
if op == "get":
    limit = int(sys.argv[4])
    f = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=d)
    st = os.fstat(f)
    if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
        sys.exit(3)
    data = bytearray()
    while len(data) <= limit:
        chunk = os.read(f, 1 << 20)
        if not chunk:
            break
        data += chunk
    if len(data) > limit:
        sys.exit(3)
    sys.stdout.buffer.write(bytes(data))
    sys.exit(0)
mode, uid, gid = int(sys.argv[4], 8), int(sys.argv[5]), int(sys.argv[6])
tmp = ".%s.%d.tmp" % (name, os.getpid())
out = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=d)
try:
    os.fchown(out, uid, gid)
    os.fchmod(out, mode)
    view = memoryview(sys.stdin.buffer.read())
    while view:
        view = view[os.write(out, view):]
    os.fsync(out)
    os.close(out)
    out = -1
    os.rename(tmp, name, src_dir_fd=d, dst_dir_fd=d)
except BaseException:
    if out >= 0:
        os.close(out)
    try:
        os.unlink(tmp, dir_fd=d)
    except OSError:
        pass
    raise
'
guest_put() {   # guest_put КАТАЛОГ ИМЯ ПРАВА < данные — закладка в каталог гостя, владелец — гость
    [ -n "$PY" ] || die "нет python для записи в хранилище гостя"
    local ids; ids="$(guest_ids)" || die "нет пользователя $GUEST_USER"
    "$PY" -I -c "$ZONE_PY" put "$1" "$2" "$3" ${ids} 2>/dev/null || die "файл $2 не положен в $1"
}
guest_get() {   # guest_get КАТАЛОГ ИМЯ ПРЕДЕЛ > данные — файл каталога гостя как данные; отказ — код не 0
    [ -n "$PY" ] || return 1
    "$PY" -I -c "$ZONE_PY" get "$1" "$2" "$3" 2>/dev/null
}
guest_hand() {   # хранилище и диск — гостю: после всех записей скрипта, до запуска гостя (--take)
    [ -n "$PY" ] || die "нет python для передачи каталогов гостю"
    local ids d; ids="$(guest_ids)" || die "нет пользователя $GUEST_USER"
    for d in "$RUN" "$VAR"; do
        [ -d "$d" ] && [ ! -L "$d" ] || continue
        "$PY" -I -c "$ZONE_PY" hand "$d" ${ids} 2>/dev/null || die "каталог $d не отдан пользователю $GUEST_USER"
    done
}
guest_code_open() {   # каталог кода — на вход гостю: юнит заходит в него своим пользователем (WorkingDirectory, ExecStart)
    # режим каталога приезжал из архива поставки (0700 у прежних выпусков): гость тогда не стартует вовсе.
    # Секретов в каталоге кода нет: снимок данных и архив выпуска — в своих каталогах 0700
    [ -d "$INSTALL_DIR" ] && [ ! -L "$INSTALL_DIR" ] || return 0
    chmod a+rx "$INSTALL_DIR" || die "каталог кода $INSTALL_DIR не открыт пользователю $GUEST_USER"
}
guest_busy() {   # гостевой экземпляр работает: хранилище не трогается, каталоги ему не раздаются
    # простой — только inactive и failed, как у службы хоста: «запускается» (ждёт перезапуска),
    # «останавливается» (процесс гостя ещё жив) и молчание systemd — не простой
    local st; st="$(systemctl is-active awg-bot-guest.service 2>/dev/null)" || true
    case "$st" in inactive|failed) return 1 ;; *) return 0 ;; esac
}

# Форма значений — до любых действий. Они приходят из окружения (бот: настройки
# резерва, часть VPN второго сервера), из конфигов сторон линков и из состояния
# зоны, а идут в арифметику, в текст таблицы nftables и в пути: bash вычисляет
# значение в арифметике как выражение (подстановка команды в нём исполнилась
# бы), а в тексте таблицы «;» или «}» стали бы правилом. Не по форме — отказ
# (окружение) или пропуск (элемент списка), но не исправление.
is_addr4() { [[ "$1" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]]; }
is_cidr4() { [[ "$1" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}/[0-9]{1,2}$ ]]; }
is_name()  { [[ "$1" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]{0,14}$ ]]; }
is_dir()   { [[ "$1" =~ ^(/[A-Za-z0-9._+@-]+){2,}$ && ! "$1" =~ (^|/)\.\.?(/|$) ]]; }
only4() {       # only4 "список" — адреса и подсети IPv4 из списка, прочее отброшено
    local -a items; local t out=""
    read -ra items <<<"${1:-}" || true
    for t in ${items[@]+"${items[@]}"}; do is_addr4 "$t" || is_cidr4 "$t" || continue; out="$out $t"; done
    printf '%s' "${out# }"
}
for _v in "$ZONE_CIDR" "$ZONE_RF_CIDR" "$ZONE_TG_CIDR"; do
    is_cidr4 "$_v" || die "подсеть зоны не по форме (reserve.zone_cidr, zone_rf_cidr, zone_tg_cidr)"
done
[[ "$TG_TABLE" =~ ^[0-9]{1,10}$ && "$RF_TABLE" =~ ^[0-9]{1,10}$ ]] || die "номер таблицы маршрутов не число (TG_TABLE, RF_TABLE)"
is_name "$ZONE" || die "имя зоны не по форме (RSV_ZONE)"
for _v in "$RUN" "$VAR" "$STATE_DIR" "$LINKS_DIR" "$INSTALL_DIR"; do
    is_dir "$_v" || die "каталог не по форме: $_v"
done

cidr_host() {   # cidr_host CIDR N — N-й адрес /30 (1 или 2)
    local base="${1%/*}" last; last="${base##*.}"; printf '%s.%s' "${base%.*}" "$(( last + $2 ))"
}
HOST_V="$(cidr_host "$ZONE_CIDR" 1)"; ZONE_V="$(cidr_host "$ZONE_CIDR" 2)"
HOST_R="$(cidr_host "$ZONE_RF_CIDR" 1)"; ZONE_R="$(cidr_host "$ZONE_RF_CIDR" 2)"
HOST_X="$(cidr_host "$ZONE_TG_CIDR" 1)"; ZONE_X="$(cidr_host "$ZONE_TG_CIDR" 2)"

kernel_ge() {
    local k; k="$(uname -r | cut -d- -f1)"
    local maj min; maj="${k%%.*}"; min="${k#*.}"; min="${min%%.*}"
    [ "$maj" -gt "$1" ] 2>/dev/null || { [ "$maj" -eq "$1" ] && [ "$min" -ge "$2" ]; } 2>/dev/null
}
port_free() { if command -v ss >/dev/null 2>&1; then ! ss -Hltn "sport = :$1" 2>/dev/null | grep -q .; else return 0; fi; }
store_kind() { if kernel_ge 6 4; then printf 'tmpfs-noswap'; else printf 'ramfs'; fi; }
has_cake() { modinfo sch_cake >/dev/null 2>&1; }   # modinfo знает и загруженный, и ещё не загруженный модуль

# ── состояние для бота (без секретов) ───────────────────────────────────────
state_write() {   # state_write KEY=VALUE … — слить с прежним; без python — отказ, состояние не затирается
    [ -n "$PY" ] || die "нет python для состояния зоны"
    mkdir -p "$STATE_DIR"; chmod 0755 "$STATE_DIR"
    # временный файл — рядом с состоянием: mv из /tmp в /run — копия между
    # файловыми системами, не атомарная замена
    local tmp; tmp="$(mktemp "$STATE_DIR/.state.XXXXXX")"
    "$PY" - "$STATE" "$tmp" "$@" <<'EOF' || { rm -f "$tmp"; die "состояние зоны не записано"; }
import json, sys
path, out, *kv = sys.argv[1:]
try:
    data = json.load(open(path))
except Exception:
    data = {}
for item in kv:
    k, _, v = item.partition("=")
    data[k] = v
json.dump(data, open(out, "w"), ensure_ascii=False)
EOF
    mv "$tmp" "$STATE"; chmod 0644 "$STATE"
}
state_get() { [ -n "$PY" ] && "$PY" -c 'import json,sys; print(json.load(open(sys.argv[1])).get(sys.argv[2], ""))' "$STATE" "$1" 2>/dev/null || true; }

# ── --plan ──────────────────────────────────────────────────────────────────
cmd_plan() {
    say "store=$(store_kind)"
    if has_cake; then say "cake=yes"; else say "cake=no"; fi
    if [ -d /proc/self/ns ] && [ -e /proc/self/ns/net ]; then say "netns=yes"; else say "netns=no"; fi
    if modinfo amneziawg >/dev/null 2>&1 || grep -qw amneziawg /proc/modules 2>/dev/null; then say "awg=yes"; else say "awg=no"; fi
    local p chosen=""
    for p in $WEBHOOK_PORTS; do if port_free "$p"; then chosen="$p"; break; fi; done
    say "webhook_port=${chosen:-none}"
    if [ -e "$NS" ]; then say "zone=present"; else say "zone=absent"; fi
    if [ -x /usr/sbin/dnsmasq ] || command -v dnsmasq >/dev/null 2>&1; then say "dnsmasq=yes"; else say "dnsmasq=no"; fi
    if command -v conntrack >/dev/null 2>&1; then say "conntrack=yes"; else say "conntrack=no"; fi
    if [ -n "$PY" ]; then say "python=yes"; else say "python=no"; fi
}

# ── --selftest ──────────────────────────────────────────────────────────────
ST_ZONE="awgrsvtst-z"; ST_CLI="awgrsvtst-c"; ST_VH="awgrsvtv0"; ST_VC="awgrsvtv1"; ST_IF="awgrsvtst"
ST_PORT="${RSV_SELFTEST_PORT:-45999}"
st_cleanup() { ip netns del "$ST_ZONE" 2>/dev/null; ip netns del "$ST_CLI" 2>/dev/null; ip link del "$ST_VH" 2>/dev/null; ip link del "$ST_IF" 2>/dev/null; }
cmd_selftest() {
    need_root
    command -v awg >/dev/null 2>&1 || die "нет amneziawg-tools (awg)"
    modprobe amneziawg 2>/dev/null || true
    trap st_cleanup EXIT
    st_cleanup
    local sp spub cp cpub ok_ka=0 ok_sock=0 ok_ping=0
    ip netns add "$ST_ZONE" || die "пространство не создалось"
    ip netns add "$ST_CLI" || die "пространство не создалось"
    ip link add "$ST_VH" type veth peer name "$ST_VC" || die "veth не создался"
    ip link set "$ST_VC" netns "$ST_CLI"
    ip addr add 192.0.2.1/30 dev "$ST_VH"; ip link set "$ST_VH" up
    ip netns exec "$ST_CLI" ip addr add 192.0.2.2/30 dev "$ST_VC"
    ip netns exec "$ST_CLI" ip link set "$ST_VC" up
    ip netns exec "$ST_CLI" ip link set lo up
    sp="$(awg genkey)"; spub="$(printf '%s' "$sp" | awg pubkey)"
    cp="$(awg genkey)"; cpub="$(printf '%s' "$cp" | awg pubkey)"
    ip link add "$ST_IF" type amneziawg || die "интерфейс amneziawg не создался"
    printf '%s' "$sp" | awg set "$ST_IF" private-key /dev/stdin listen-port "$ST_PORT" peer "$cpub" allowed-ips 10.255.77.2/32 \
        || die "awg set на интерфейсе хоста не прошёл"
    ip link set "$ST_IF" netns "$ST_ZONE" || die "перенос интерфейса в пространство не прошёл"
    ip netns exec "$ST_ZONE" ip link set "$ST_IF" name awg0
    ip netns exec "$ST_ZONE" ip addr add 10.255.77.1/30 dev awg0
    ip netns exec "$ST_ZONE" ip link set awg0 up
    ip netns exec "$ST_CLI" ip link add awgc type amneziawg
    if printf '%s' "$cp" | ip netns exec "$ST_CLI" awg set awgc private-key /dev/stdin peer "$spub" allowed-ips 10.255.77.0/30 \
            endpoint "192.0.2.1:$ST_PORT" persistent-keepalive 25-35 2>/dev/null; then ok_ka=1
    else
        printf '%s' "$cp" | ip netns exec "$ST_CLI" awg set awgc private-key /dev/stdin peer "$spub" allowed-ips 10.255.77.0/30 \
            endpoint "192.0.2.1:$ST_PORT" persistent-keepalive 25
    fi
    ip netns exec "$ST_CLI" ip addr add 10.255.77.2/30 dev awgc
    ip netns exec "$ST_CLI" ip link set awgc up
    ip netns exec "$ST_CLI" ping -c1 -W3 10.255.77.1 >/dev/null 2>&1 && ok_ping=1
    if ip netns exec "$ST_ZONE" awg show awg0 latest-handshakes 2>/dev/null | awk '{ if ($2 > 0) found = 1 } END { exit !found }'; then ok_sock=1; fi
    say "RESULT_SOCKET_AT_HOST=$ok_sock"; say "RESULT_KEEPALIVE_RANGE=$ok_ka"; say "RESULT_TUNNEL_PING=$ok_ping"
    [ "$ok_sock" -eq 1 ] && [ "$ok_ka" -eq 1 ]
}

# ── зона-оболочка ───────────────────────────────────────────────────────────
zone_nft() {   # zone_nft "клоны" — таблица зоны; NETMAP отвергнут ядром — та же таблица с маскарадом
    local nm=""; [ -n "${1:-}" ] && nm="$(state_get netmap)"
    zone_nft_load "${1:-}" "$nm" && return 0
    [ -n "$nm" ] || return 1
    zone_nft_load "${1:-}" "" || return 1
    say "ВНИМАНИЕ: nft не принял NETMAP подсетей клонов — устройства основы выходят одним адресом зоны"
    state_write netmap= netmap_why=kernel netmap_miss=
}

link_nets() {   # адреса шлюзовых сторон линков (/32): сторона зоны — первый адрес /30, шлюз — второй
    local f addr base last
    for f in "$LINKS_DIR"/*.conf; do
        [ -f "$f" ] || continue
        addr="$(awk -F'[ =]+' '/^Address/{print $2; exit}' "$f")"; addr="${addr%/*}"
        is_addr4 "$addr" || continue                 # до арифметики ниже
        base="${addr%.*}"; last="${addr##*.}"
        printf '%s.%s/32 ' "$base" "$(( last - last % 4 + 2 ))"
    done
}

tg_path_up() {   # постоянный veth awggx и маршруты к набору Telegram по источнику (таблица TG_TABLE)
    if ! ip link show "$XH" >/dev/null 2>&1; then
        ip link add "$XH" type veth peer name "$XN" || { say "ВНИМАНИЕ: veth $XH не создался — выхода агентов в Telegram нет"; return 0; }
        ip link set "$XN" netns "$ZONE"
    fi
    ip addr replace "$HOST_X/30" dev "$XH"; ip link set "$XH" up
    nsx ip addr replace "$ZONE_X/30" dev "$XN"; nsx ip link set "$XN" up
    local n
    for n in $TG_NETS; do nsx ip route replace "$n" via "$HOST_X" dev "$XN" table "$TG_TABLE"; done
    for n in $(link_nets); do
        # ip rule печатает /32 без маски — сравниваем без неё, иначе копия правила на каждый --shell
        nsx ip rule list | grep -q "from ${n%/32} lookup $TG_TABLE" || nsx ip rule add from "$n" lookup "$TG_TABLE"
    done
    state_write tg=up zone_tg_cidr="$ZONE_TG_CIDR"
}

zone_nft_load() {   # таблица зоны: вход — только канал с линков, DNS и ICMP с клона, вебхук с veth; пересылка — цепочка forward ниже
    local chan="${GUEST_CHANNEL_PORT:-8787}" ifaces="${1:-}" iface="${1%% *}" nm="${2:-}" whp pair
    # выход агентов в Telegram: только пока veth стоит и есть линки — источники одним набором
    local tgsrc=""; if nsx ip link show "$XN" >/dev/null 2>&1; then set -- $(link_nets); [ $# -gt 0 ] && tgsrc="{ $(printf '%s, ' "$@" | sed 's/, $//') }"; fi
    local paddr pnet pport; paddr="$(state_get probe_addr)"; pnet="$(state_get probe_net)"; pport="$(state_get probe_port)"
    case "$pport" in ''|*[!0-9]*) pport=8789 ;; esac
    # всё, что идёт в текст таблицы, — по форме: состояние и окружение называли не мы
    case "$chan" in ''|*[!0-9]*) chan=8787 ;; esac
    is_cidr4 "$paddr" || is_addr4 "$paddr" || paddr=""
    is_cidr4 "$pnet" || pnet=""
    local -a _raw; local _t _ok=""
    read -ra _raw <<<"$ifaces" || true
    for _t in ${_raw[@]+"${_raw[@]}"}; do is_name "$_t" && _ok="$_ok $_t"; done
    ifaces="${_ok# }"; iface="${ifaces%% *}"; _ok=""
    read -ra _raw <<<"$nm" || true
    for _t in ${_raw[@]+"${_raw[@]}"}; do is_cidr4 "${_t%%=*}" && is_cidr4 "${_t#*=}" && _ok="$_ok $_t"; done
    nm="${_ok# }"
    # «iface» — первый интерфейс (его правила именные), «ifset» — все клоны одним набором nft
    local ifset=""; [ -n "$ifaces" ] && ifset="{ $(printf '"%s", ' $ifaces | sed 's/, $//') }"
    whp="$(state_get webhook_port 2>/dev/null)"; case "$whp" in ''|*[!0-9]*) whp="" ;; esac
    # таблица рисуется целиком (delete + create): повторные --shell/--take не дописывают правила;
    # отвергнутая таблица — отказ (прежняя остаётся в зоне, звать дальше нельзя)
    nsx nft -f - <<EOF || return 1
table inet awg_guest
delete table inet awg_guest
table inet awg_guest {
    set admin4 { type ipv4_addr; }
    set private4 { type ipv4_addr; flags interval; elements = { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16 } }
    set tg_out4 { type ipv4_addr; flags interval; elements = { $(printf '%s, ' $TG_NETS | sed 's/, $//') } }
    chain input {
        type filter hook input priority filter; policy drop;
        iifname "lo" accept
        ct state established,related accept
        ct state invalid drop
$( [ -n "$iface" ] && [ -n "$paddr" ] && [ -n "$pnet" ] && printf '        iifname %s ip saddr %s ip daddr %s udp dport %s accept\n' "$ifset" "$pnet" "${paddr%/*}" "$pport" )
        ip saddr 169.254.88.0/24 drop
        ip protocol icmp accept
        iifname "awglink*" tcp dport $chan accept
        iifname "awglink*" drop
$( [ -n "$iface" ] && [ -n "$whp" ] && printf '        iifname "%s" ip daddr %s tcp dport %s accept\n' "$VN" "$ZONE_V" "$whp" )
$( [ -n "$iface" ] && printf '        iifname %s udp dport 53 accept\n        iifname %s tcp dport 53 accept\n' "$ifset" "$ifset" )
    }
    chain forward {
        type filter hook forward priority filter; policy drop;
        ct state established,related accept
        ct state invalid drop
        ip saddr 169.254.88.0/24 drop
$( [ -n "$iface" ] && cat <<EOF2
        iifname $ifset oifname $ifset ip saddr @admin4 accept
        iifname $ifset oifname $ifset drop
        iifname $ifset ip daddr @private4 oifname "$VN" drop
        iifname $ifset oifname { "$VN", "$RN", "awglink*" } accept
EOF2
)
$( [ -n "$iface" ] && printf '        iifname "awglink*" oifname %s ct state established,related accept\n' "$ifset" )
$( [ -n "$tgsrc" ] && printf '        iifname "awglink*" ip saddr %s ip daddr @tg_out4 tcp dport 443 ct state new meter tg_src { ip saddr ct count over 8 } drop\n        iifname "awglink*" oifname "%s" ip saddr %s ip daddr @tg_out4 tcp dport 443 accept\n' "$tgsrc" "$XN" "$tgsrc" )
        iifname "awglink*" drop
    }
$( [ -n "$tgsrc" ] && printf '    chain zone_mss {\n        type filter hook postrouting priority mangle; policy accept;\n        oifname "%s" tcp flags syn tcp option maxseg size set rt mtu\n    }\n' "$XN" )
    chain zone_post {
        type nat hook postrouting priority srcnat; policy accept;
$( for pair in $nm; do printf '        oifname "%s" ip saddr %s snat ip prefix to ip saddr map { %s : %s }\n' "$VN" "${pair%%=*}" "${pair%%=*}" "${pair#*=}"; done )
        oifname { "$VN", "$RN", "$XN" } masquerade
    }
}
EOF
    # адреса админа основы (устройство ↔ устройство в зоне) — из состояния: таблица
    # рисуется заново при --serve и повторном --shell, набор не должен пустеть
    local a
    for a in $(only4 "$(state_get admin)"); do nsx nft add element inet awg_guest admin4 "{ $a }" 2>/dev/null || true; done
}

link_sides_up() {   # стороны постоянных линков шлюзов основы из $LINKS_DIR/<linkname>.conf
    local f name tmp addr sc
    for f in "$LINKS_DIR"/*.conf; do
        [ -f "$f" ] || continue
        name="$(basename "$f" .conf)"
        # awg setconf/syncconf не знают расширений awg-quick (Address и др.) — снять их (quick_strip); срез
        # рядом с конфигом (тот же закрытый каталог), живёт только на время setconf
        sc="$LINKS_DIR/.$name.setconf"
        addr="$(awk -F'[ =]+' '/^Address/{print $2; exit}' "$f")"
        if nsx ip link show "$name" >/dev/null 2>&1; then
            # сторона уже стоит: конфиг мог смениться (новые ключи шлюза основы) — syncconf
            # меняет ключи и пиры на месте, живые сессии с неизменными пирами не рвутся
            ( umask 077; quick_strip < "$f" > "$sc" ) && nsx awg syncconf "$name" "$sc" \
                || say "ВНИМАНИЕ: новый конфиг стороны линка $name не принят — осталась прежняя"
            rm -f "$sc"
            [ -n "$addr" ] && nsx ip addr replace "$addr" dev "$name" 2>/dev/null
            nsx ip link set "$name" up
            continue
        fi
        tmp="awgz$$"
        ip link add "$tmp" type amneziawg || { say "ВНИМАНИЕ: сторона линка $name не создалась"; continue; }
        { ( umask 077; quick_strip < "$f" > "$sc" ) && awg setconf "$tmp" "$sc"; } \
            || { rm -f "$sc"; ip link del "$tmp"; say "ВНИМАНИЕ: конфиг стороны линка $name не принят"; continue; }
        rm -f "$sc"
        ip link set "$tmp" netns "$ZONE"
        nsx ip link set "$tmp" name "$name"
        [ -n "$addr" ] && nsx ip addr add "$addr" dev "$name" 2>/dev/null
        nsx ip link set "$name" up
    done
}

zone_port_floor() {   # порог привилегированных портов в зоне — наименьший из WEBHOOK_PORTS
    # Гость слушает вебхук внутри зоны на порту из WEBHOOK_PORTS (DNAT хоста ведёт туда тот же порт),
    # а у его юнита права на порт ниже 1024 нет (CapabilityBoundingSet без CAP_NET_BIND_SERVICE). Порог
    # задаётся на сетевое пространство, а не на хост: в зоне без права можно занять порт от наименьшего
    # порта вебхука и выше, ниже (53 резолвера зоны и прочее) — по-прежнему только с правом. Право у
    # юнита дало бы процессу, который принимает запросы из сети, любой порт ниже 1024 в зоне — и 53
    local p floor=""
    for p in $WEBHOOK_PORTS; do if [ -z "$floor" ] || [ "$p" -lt "$floor" ]; then floor="$p"; fi; done
    nsx sysctl -qw "net.ipv4.ip_unprivileged_port_start=$floor" 2>/dev/null \
        || say "ВНИМАНИЕ: порог привилегированных портов в зоне не выставлен — гостевой экземпляр не сможет слушать вебхук на порту ниже 1024"
}

cmd_shell() {
    need_root
    shell_up
    say "shell: ok"
}
shell_up() {   # оболочка зоны (--shell; --take, когда её нет): стороны линков — какие есть в $LINKS_DIR, нет — без них
    [ -e "$NS" ] || ip netns add "$ZONE" || die "пространство $ZONE не создалось"
    nsx ip link set lo up
    nsx sysctl -qw net.ipv4.ip_forward=1 2>/dev/null || true
    zone_port_floor
    mkdir -p "$LINKS_DIR"; chmod 0700 "$LINKS_DIR"
    link_sides_up
    tg_path_up
    zone_nft "$(state_ifaces)" || die "nft отверг таблицу зоны"   # после сторон линков: их /30 — источники пути к Telegram
    state_write zone=present
}

# ── хранилище гостя в памяти ────────────────────────────────────────────────
store_size_mb() {   # размер tmpfs хранилища (МБ) из GUEST_STORE_MB: не число или меньше 32 — 32, больше 4096 — 4096
    local mb="${GUEST_STORE_MB:-32}"
    case "$mb" in ''|*[!0-9]*) mb=32 ;; esac
    [ "${#mb}" -le 4 ] || mb=4096                   # длиннее четырёх цифр — заведомо выше верха (и без переполнения в [ ])
    [ "$mb" -ge 32 ] || mb=32
    [ "$mb" -le 4096 ] || mb=4096
    printf '%s' "$mb"
}

store_mount() {
    guest_user_ensure                                # до хранилища: закладки в него — уже от имени гостя
    mkdir -p "$RUN"; chmod 0700 "$RUN"
    local mb; mb="$(store_size_mb)"
    if mountpoint -q "$RUN"; then
        # уже стоит: с GUEST_STORE_MB tmpfs получает новый размер (база теперь известна точнее);
        # ниже занятого ядро не перемонтирует — остаётся прежний; у ramfs размера нет
        if [ -n "${GUEST_STORE_MB:-}" ] && [ "$(stat -f -c %T "$RUN" 2>/dev/null)" = "tmpfs" ]; then
            mount -o "remount,size=${mb}M" "$RUN" 2>/dev/null \
                || say "ВНИМАНИЕ: хранилище гостя не перемонтировано размером ${mb}M — остаётся прежний"
        fi
        return 0
    fi
    if [ "$(store_kind)" = "tmpfs-noswap" ]; then
        mount -t tmpfs -o "size=${mb}M,mode=0700,noswap" tmpfs "$RUN" 2>/dev/null \
            || mount -t ramfs -o mode=0700 ramfs "$RUN" || die "хранилище гостя не смонтировалось"
    else
        mount -t ramfs -o mode=0700 ramfs "$RUN" || die "хранилище гостя (ramfs) не смонтировалось"
    fi
    mkdir -p "$RUN/data" "$RUN/conf" "$RUN/awg"; chmod 0700 "$RUN/data" "$RUN/conf" "$RUN/awg"
}

cmd_store_fresh() {   # хранилище заново пустым перед процессом открытия; диск гостя ($VAR) не трогается
    need_root
    guest_busy && die "гостевой экземпляр работает — хранилище не тронуто"
    if mountpoint -q "$RUN"; then umount -l "$RUN" || die "прежнее хранилище гостя не снято"; fi
    store_mount
    say "store-fresh: $(store_kind)"
}

# ── юниты гостя ─────────────────────────────────────────────────────────────
write_journal_conf() {
    cat > "$JOURNAL_CONF" <<EOF
# awg-bot: журнал гостя — только в памяти
[Journal]
Storage=volatile
RuntimeMaxUse=16M
EOF
}

guest_mem_mb() {   # потолок памяти гостя (МБ) из GUEST_MEMORY_MB: не число или меньше 400 — 400
    # 400 — потолок без базы (rsvzone.GUEST_MEM_FLOOR_MB): полный процесс бота весит около 210 МБ
    local mem="${GUEST_MEMORY_MB:-400}"
    case "$mem" in ''|*[!0-9]*) mem=400 ;; esac
    [ "${#mem}" -le 6 ] || mem=400                  # длиннее шести цифр — мусор (и без переполнения в [ ])
    [ "$mem" -ge 400 ] 2>/dev/null || mem=400
    printf '%s' "$mem"
}

write_units() {   # write_units GUEST_IF
    # MemoryHigh — 4/5 потолка: вес гостя в работе (rsvzone.guest_need_mb), выше которого ядро тормозит
    # процесс, возвращая память; до MemoryMax — четверть. Прежний порог «на 32 ниже потолка» стоял ниже веса
    # процесса — гость замирал в ожидании возврата памяти
    # потолок памяти гостя (МБ) — от размера базы (её копия в tmpfs и в памяти бота): GUEST_MEMORY_MB
    # считает процесс открытия при --take, бот резерва — при своём старте гостя (--guest-mem)
    local mem; mem="$(guest_mem_mb)"
    cat > "$DNS_UNIT" <<EOF
[Unit]
Description=awg-bot: резолвер гостевой зоны резерва
After=network-online.target

[Service]
Type=simple
NetworkNamespacePath=$NS
ExecStart=/usr/sbin/dnsmasq -k --conf-file=$STATE_DIR/dnsmasq.conf
InaccessiblePaths=-/run/awg-core -/run/awg-agent
InaccessiblePaths=$NO_SYSTEMD
ProtectControlGroups=yes
Restart=on-failure
RestartSec=3
EOF
    # перезапуск резолвера по записи списков гостем: гость пишет файл, systemd видит
    # запись и перезапускает резолвер сам — гостю к systemd ходить незачем; файл гостя
    # резолвер не читает — разовый юнит (root) проверяет его и кладёт копию к себе (--dns-apply)
    cat > "$DNS_PATH_UNIT" <<EOF
[Unit]
Description=awg-bot: списки резолвера гостевой зоны записаны

[Path]
PathChanged=$RUN/dnsmasq-rf.conf
Unit=awg-bot-guest-dns-reload.service
EOF
    cat > "$DNS_RELOAD_UNIT" <<EOF
[Unit]
Description=awg-bot: перезапуск резолвера гостевой зоны по новым спискам

[Service]
Type=oneshot
Environment=RSV_ZONE=$ZONE RSV_RUN=$RUN RSV_VAR=$VAR RSV_STATE_DIR=$STATE_DIR RSV_LINKS_DIR=$LINKS_DIR INSTALL_DIR=$INSTALL_DIR
ExecStart=$ZONE_SCRIPT --dns-apply
EOF
    cat > "$UNIT" <<EOF
[Unit]
Description=awg-bot: гость (бот основы в гостевом режиме)
After=network-online.target awg-bot-guest-dns.service
Wants=awg-bot-guest-dns.service

[Service]
Type=simple
NetworkNamespacePath=$NS
User=$GUEST_USER
Group=$GUEST_USER
BindReadOnlyPaths=$STATE_DIR/resolv.conf:/etc/resolv.conf
Environment=AWG_BOT_CONF_DIR=$RUN/conf
Environment=AWG_BOT_DATA_DIR=$RUN/data
Environment=AWG_BOT_ENV=$RUN/env
Environment=AWG_BOT_GUEST=1
Environment=RSV_STATE_DIR=$STATE_DIR
WorkingDirectory=$INSTALL_DIR
ExecStart=$INSTALL_DIR/venv/bin/python -m awgbot
Restart=on-failure
RestartSec=5
TimeoutStopSec=30
TemporaryFileSystem=/etc/awg-bot:ro /var/lib/awg-bot:ro /root:ro /home:ro
InaccessiblePaths=-/etc/amnezia -/etc/awg-gw -/var/backups -/run/awg-core -/run/awg-agent
InaccessiblePaths=$NO_SYSTEMD
ProtectControlGroups=yes
ReadWritePaths=$RUN $VAR
BindReadOnlyPaths=-$STATE_DIR
ProtectSystem=strict
PrivateTmp=yes
NoNewPrivileges=yes
CapabilityBoundingSet=CAP_NET_ADMIN CAP_NET_RAW
AmbientCapabilities=CAP_NET_ADMIN CAP_NET_RAW
LogNamespace=$ZONE
MemorySwapMax=0
MemoryHigh=$(( mem * 4 / 5 ))M
MemoryMax=${mem}M
LimitCORE=0

[Install]
WantedBy=multi-user.target
EOF
    systemctl daemon-reload
}

cmd_guest_mem() {   # потолок памяти гостя заново: база выросла за обслуживание
    need_root
    [ -f "$UNIT" ] || die "юнита гостя нет — зона не поднята"
    local mem; mem="$(guest_mem_mb)"
    # через временный файл, не sed -i: одна запись на любой sed, юнит не остаётся наполовину
    sed -e "s/^MemoryHigh=.*/MemoryHigh=$(( mem * 4 / 5 ))M/" -e "s/^MemoryMax=.*/MemoryMax=${mem}M/" "$UNIT" > "$UNIT.tmp" \
        && mv -f "$UNIT.tmp" "$UNIT" || { rm -f "$UNIT.tmp"; die "потолок памяти гостя не записан"; }
    systemctl daemon-reload
    say "guest-mem: ${mem}M"
}

write_dnsmasq() {   # write_dnsmasq "адреса" "апстримы"
    # гость в зоне резолвит через резолвер зоны, а не через /etc/resolv.conf
    # хоста (stub 127.0.0.53 в зоне — её собственный lo, там никого нет).
    # Всё, что читает root (резолвер, привязка resolv.conf гостю), — в каталоге состояния
    # зоны: гость туда не пишет; в хранилище — только файл его списков
    mkdir -p "$STATE_DIR"; chmod 0755 "$STATE_DIR"
    printf 'nameserver %s\n' "${1%% *}" > "$STATE_DIR/resolv.conf"; chmod 0644 "$STATE_DIR/resolv.conf"
    {
        say "# awg-bot: резолвер гостевой зоны резерва"
        say "no-resolv"; say "no-hosts"; say "bind-interfaces"; say "cache-size=1000"
        local a
        for a in $1; do say "listen-address=$a"; done
        for a in $2; do say "server=$a"; done
        say "conf-file=$STATE_DIR/dnsmasq-rf.conf"
    } > "$STATE_DIR/dnsmasq.conf"
    chmod 0644 "$STATE_DIR/dnsmasq.conf"
    [ -e "$RUN/dnsmasq-rf.conf" ] || guest_put "$RUN" dnsmasq-rf.conf 644 </dev/null
    # списки, с которыми резолвер встанет, — проверенная копия файла гостя; не прошёл — пусто
    dns_lists_take || { : > "$STATE_DIR/dnsmasq-rf.conf"; chmod 0644 "$STATE_DIR/dnsmasq-rf.conf"; }
}

# строка файла списков гостя — та же форма, что у самого гостя (infra/routing/feeds.py, _LINE_OK)
LISTS_PY='
import re, sys
LINE = re.compile(r"(#[^\r\n]*|nftset=/[a-z0-9.-]+/[0-9a-z_#,]+)?")
try:
    text = open(sys.argv[1], "rb").read().decode("utf-8")
except (OSError, UnicodeDecodeError):
    sys.exit(1)
sys.exit(0 if all(LINE.fullmatch(line) for line in text.split("\n")) else 1)
'
dns_lists_take() {   # списки гостя → проверенная копия в каталоге состояния зоны; не прошли — код 1, прежняя цела
    local tmp; tmp="$(mktemp "$STATE_DIR/.dnsmasq-rf.XXXXXX")" || return 1
    if guest_get "$RUN" dnsmasq-rf.conf "$DNS_LISTS_MAX" > "$tmp" && "$PY" -I -c "$LISTS_PY" "$tmp"; then
        chmod 0644 "$tmp" && mv -f "$tmp" "$STATE_DIR/dnsmasq-rf.conf" && return 0
    fi
    rm -f "$tmp"
    return 1
}

cmd_dns_apply() {   # разовый юнит перезапуска резолвера зоны: проверить списки гостя, перезапустить, отметить
    need_root
    [ -n "$PY" ] || die "нет python для проверки списков резолвера зоны"
    mkdir -p "$STATE_DIR"
    if ! dns_lists_take; then
        say "ВНИМАНИЕ: списки резолвера гостевой зоны не приняты (не обычный файл, больше предела или строка не по форме) — резолвер не перезапущен"
        exit 1
    fi
    systemctl restart awg-bot-guest-dns.service || die "резолвер гостевой зоны не перезапущен"
    # отметка — новым файлом и подменой имени: гость отличает её от прежней
    local tmp; tmp="$(mktemp "$STATE_DIR/.dnsmasq-rf.applied.XXXXXX")" || die "отметка перезапуска резолвера не записана"
    if ! { cp "$STATE_DIR/dnsmasq-rf.conf" "$tmp" && chmod 0644 "$tmp" && mv -f "$tmp" "$STATE_DIR/dnsmasq-rf.applied"; }; then
        rm -f "$tmp"; die "отметка перезапуска резолвера не записана"
    fi
    say "dns-apply: ok"
}

state_ifaces() {    # все клоны из состояния; старое состояние знало один
    local i; i="$(state_get ifaces)"; [ -n "$i" ] || i="$(state_get iface)"; printf '%s' "$i"
}

netmap_busy() {   # занятое у хоста: подсети veth зоны и маршруты main, кроме default и уже стоящих блоков на awggv-h
    printf '%s %s ' "$ZONE_CIDR" "$ZONE_RF_CIDR"
    # у маршрутов с типом (blackhole, unreachable, prohibit, throw) первое поле — тип, префикс — второе
    ip -4 route show 2>/dev/null \
        | awk -v vh="$VH" '$1 != "default" && $0 !~ (" dev " vh "( |$)") { printf "%s ", ($1 ~ /^[0-9]/) ? $1 : $2 }'
}

netmap_pool_ok() {   # пул ZONE_POOL — сеть IPv4; иначе NETMAP не ставится (netmap_why=bad_pool), а не падает молча
    "$PY" -c 'import ipaddress, sys; sys.exit(0 if ipaddress.ip_network(sys.argv[1], strict=False).version == 4 else 1)' \
        "$ZONE_POOL" 2>/dev/null
}

netmap_miss() {   # netmap_miss "план" имя=cidr… — клоны, чьей подсети в плане нет (частичный план)
    "$PY" - "$@" <<'PYEOF' 2>/dev/null || true
import ipaddress, sys
have = {p.split("=", 1)[0] for p in sys.argv[1].split()}
out = []
for item in sys.argv[2:]:
    name, _, cidr = item.partition("=")
    try:
        net = str(ipaddress.ip_interface(cidr).network)
    except ValueError:
        net = ""
    if net not in have:
        out.append(name)
print(" ".join(out))
PYEOF
}

netmap_plan() {   # netmap_plan "занятое" CIDR… — «подсеть=блок …»: подсети каждого клона — свой свободный блок ZONE_POOL той же длины
    # пул разобран раньше (netmap_pool_ok): здесь глушится только трассировка самого плана
    "$PY" - "$ZONE_POOL" "$@" <<'PYEOF' 2>/dev/null || true
import ipaddress, sys
pool, out = ipaddress.ip_network(sys.argv[1], strict=False), []
# маршрут хоста внутри блока ip route replace перекрыл бы молча; маршрут шире блока
# проигрывает ему по длине префикса и не мешает (link-local /16 у avahi и NetworkManager)
busy = []
for b in sys.argv[2].split():
    try:
        busy.append(ipaddress.ip_network(b, strict=False))
    except ValueError:
        continue
busy = [r for r in busy if r.version == 4]
for c in sys.argv[3:]:
    try:
        net = ipaddress.ip_interface(c).network
    except ValueError:
        continue                                   # битый адрес — только этот клон без NETMAP
    if net.version != 4 or net.prefixlen < pool.prefixlen or any(net.overlaps(n) for n, _ in out):
        continue                                   # не влезает в пул или повтор — этот клон под маскарадом
    blk = next((b for b in pool.subnets(new_prefix=net.prefixlen)
                if not any(r.subnet_of(b) for r in busy if r.overlaps(b)) and not any(b.overlaps(t) for _, t in out)), None)
    if blk is not None:
        out.append((net, blk))
print(" ".join(f"{n}={b}" for n, b in out))
PYEOF
}

write_setconf() {   # write_setconf IFACE — конфиг для awg setconf: без расширений awg-quick (quick_strip)
    local text; text="$(clone_setconf "$1")" || return 1
    printf '%s\n' "$text" | guest_put "$RUN/awg" "$1.setconf" 600
}
# Срез расширений awg-quick для awg setconf/syncconf — то же правило, что у гостевого экземпляра
# (awgbot/infra/awg/quickstrip.py, strip_quick) и у разбора awg-quick: строка — без пробелов и табуляций
# по краям, ключ — до «=» без комментария; в [Interface] (имя секции и ключи — без учёта регистра)
# уходят Address, MTU, DNS, Table, PreUp, PostUp, PreDown, PostDown и SaveConfig — их setconf не знает
QUICK_PY='
import sys
QUICK = {"address", "mtu", "dns", "table", "preup", "predown", "postup", "postdown", "saveconfig"}
def strip_quick(text):
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    out, interface = [], False
    for raw in lines:
        line = raw.strip(" \t\n")
        key = line.split("#", 1)[0].split("=", 1)[0].strip(" \t\n\r\v\f")
        if key.startswith("["):
            interface = False
        if key.lower() == "[interface]":
            interface = True
        if interface and key.lower() in QUICK:
            continue
        out.append(line + "\n")
    return "".join(out) + "\n"
'
quick_strip() {   # quick_strip < конфиг > срез для awg setconf/syncconf; не утф-8 или нет python — код не 0
    [ -n "$PY" ] || return 1
    "$PY" -I -c "$QUICK_PY"'
try:
    text = sys.stdin.buffer.read().decode("utf-8")
except UnicodeDecodeError:
    sys.exit(1)
sys.stdout.buffer.write(strip_quick(text).encode("utf-8"))
'
}
# строка конфига клона: секция, комментарий, пусто или «Ключ = значение»; закрытый ключ — обязателен
CLONE_PY="$QUICK_PY"'
import re
FORM = re.compile(r"[ \t]*(\[[A-Za-z]+\]|#.*|[A-Za-z0-9]+[ \t]*=.*)?[ \t\r]*")
try:
    text = sys.stdin.buffer.read().decode("utf-8")
except UnicodeDecodeError:
    sys.exit(1)
lines = text.split("\n")
if not all(FORM.fullmatch(line) for line in lines):
    sys.exit(1)
if not any(line.split("=", 1)[0].strip().lower() == "privatekey" for line in lines):
    sys.exit(1)
sys.stdout.buffer.write(strip_quick(text).encode("utf-8"))
'
clone_setconf() {   # clone_setconf IFACE — конфиг клона из хранилища как данные, по форме, срезом quick_strip
    [ -n "$PY" ] || return 1
    guest_get "$RUN/awg" "$1.conf" "$CLONE_CONF_MAX" | "$PY" -I -c "$CLONE_PY"
}

# ── --take ──────────────────────────────────────────────────────────────────
cmd_take() {
    need_root
    # каталоги гостю раздаются последним шагом (guest_hand): при живом госте он подменял бы звенья путей
    guest_busy && die "гостевой экземпляр работает — хранилище не тронуто"
    local iface="${GUEST_IF:-awg0}" addr="${GUEST_ADDR:-}" dns="${GUEST_DNS:-}" ups="${GUEST_UPSTREAMS:-}"
    [ -n "$addr" ] || die "нет GUEST_ADDR"
    # имя клона — часть пути и имя интерфейса, адрес — аргумент ip: по форме, до хранилища
    is_name "$iface" || die "имя интерфейса клона не по форме (GUEST_IF)"
    is_cidr4 "$addr" || die "адрес клона не по форме (GUEST_ADDR)"
    [ -z "${GUEST_PROBE_ADDR:-}" ] || is_cidr4 "${GUEST_PROBE_ADDR:-}" || is_addr4 "${GUEST_PROBE_ADDR:-}" || die "адрес ответчика не по форме (GUEST_PROBE_ADDR)"
    [ -z "${GUEST_PROBE_NET:-}" ] || is_cidr4 "${GUEST_PROBE_NET:-}" || die "подсеть зондов не по форме (GUEST_PROBE_NET)"
    # оболочку ставит --shell, а бот резерва зовёт его, только пока есть стороны линков шлюзов основы:
    # у пары без шлюзов основы (и после перезагрузки хоста до такта бота) её нет — подъём ставит её сам
    # тем же шагом (повтор безвреден), стороны линков — какие есть, нет — без них
    [ -e "$NS" ] || shell_up
    [ -e "$NS" ] || die "зоны-оболочки нет — сначала --shell"
    zone_port_floor                                  # оболочка прежнего выпуска порога не ставила
    store_mount
    # конфиг клона — только из stdin в хранилище в памяти; конфиги дополнительных
    # интерфейсов (окно переезда профилей — второй интерфейс основы) процесс
    # открытия кладёт в $RUN/awg/<имя>.conf сам (GUEST_EXTRA="имя=cidr …").
    # Хранилище — новое (служба хоста смонтировала его пустым перед процессом открытия),
    # гость ещё не запускался: чтения конфигов по пути ниже — до передачи хранилища ему
    guest_put "$RUN/awg" "$iface.conf" 600
    grep -q '^PrivateKey' "$RUN/awg/$iface.conf" || die "в конфиге клона нет ключа"
    # для awg setconf — без расширений awg-quick (quick_strip): их setconf не знает
    write_setconf "$iface" || die "конфиг клона $iface не по форме"
    # veth: гость и пользователи наружу (NAT хоста) и РФ-трафик к шлюзам резерва
    ip link show "$VH" >/dev/null 2>&1 || { ip link add "$VH" type veth peer name "$VN"; ip link set "$VN" netns "$ZONE"; }
    ip link show "$RH" >/dev/null 2>&1 || { ip link add "$RH" type veth peer name "$RN"; ip link set "$RN" netns "$ZONE"; }
    ip addr replace "$HOST_V/30" dev "$VH"; ip link set "$VH" up
    ip addr replace "$HOST_R/30" dev "$RH"; ip link set "$RH" up
    nsx ip addr replace "$ZONE_V/30" dev "$VN"; nsx ip link set "$VN" up
    nsx ip addr replace "$ZONE_R/30" dev "$RN"; nsx ip link set "$RN" up
    nsx ip route replace default via "$HOST_V" dev "$VN"
    # РФ-трафик из зоны: запасной слот гостя — `default dev awggr-n`; хост
    # отвечает на ARP за любой адрес (proxy ARP) и ведёт пакеты в таблицу своего
    # РФ-доступа (линк активного слота), маскарад — в таблице хоста
    sysctl -qw "net.ipv4.conf.$RH.proxy_arp=1" 2>/dev/null || true
    ip rule show | grep -q "iif $RH lookup $RF_TABLE" || ip rule add iif "$RH" lookup "$RF_TABLE" pref 150
    # клоны: создаются у хоста (сокет — у хоста), переносятся в зону под именами основы;
    # первый — основной интерфейс AWG, остальные — интерфейсы окна переезда профилей
    local ifaces="$iface" ports="" pair extra_if extra_addr cidrs="$addr" named="$iface=$addr"
    clone_up "$iface" "$addr" || die "клон $iface не поднялся"
    for pair in ${GUEST_EXTRA:-}; do
        extra_if="${pair%%=*}"; extra_addr="${pair#*=}"
        [ -n "$extra_if" ] && [ -n "$extra_addr" ] && [ "$extra_if" != "$extra_addr" ] || continue
        is_name "$extra_if" && is_cidr4 "$extra_addr" || { say "ВНИМАНИЕ: дополнительный интерфейс не по форме — пропущен"; continue; }
        [ -f "$RUN/awg/$extra_if.conf" ] || { say "ВНИМАНИЕ: конфига $extra_if нет — интерфейс не поднят"; continue; }
        write_setconf "$extra_if" || { say "ВНИМАНИЕ: конфиг $extra_if не по форме — интерфейс не поднят"; continue; }
        clone_up "$extra_if" "$extra_addr" || { say "ВНИМАНИЕ: клон $extra_if не поднялся"; continue; }
        ifaces="$ifaces $extra_if"; cidrs="$cidrs $extra_addr"; named="$named $extra_if=$extra_addr"
    done
    local i; for i in $ifaces; do ports="$ports $(awk '/^ListenPort/{print $3; exit}' "$RUN/awg/$i.conf")"; done
    ports="${ports# }"
    # план NETMAP — до таблицы зоны: она берёт его из состояния (и при каждой перерисовке).
    # Пустой план — причина в netmap_why (bad_pool — пул не разобран, pool — свободного блока
    # нет или подсети не влезают; kernel ставит zone_nft), клоны без блока — netmap_miss
    local nm="" why="" miss=""
    if netmap_pool_ok; then
        nm="$(netmap_plan "$(netmap_busy)" $cidrs)"
        [ -n "$nm" ] || why=pool
    else
        say "ВНИМАНИЕ: пул $ZONE_POOL (reserve.zone_pool) не разобран — подсети клонов идут маскарадом"
        why=bad_pool
    fi
    miss="$(netmap_miss "$nm" $named)"
    [ -z "$nm" ] || [ -z "$miss" ] || say "ВНИМАНИЕ: NETMAP не на все клоны — без блока: $miss (подсеть не влезает в пул или свободного блока нет)"
    state_write admin="$(only4 "${GUEST_ADMIN:-}")" netmap="$nm" netmap_why="$why" netmap_miss="$miss" \
        probe_addr="${GUEST_PROBE_ADDR:-}" probe_net="${GUEST_PROBE_NET:-}" probe_port="${GUEST_PROBE_PORT:-8789}"
    # ответчик кворума гостя — второй адрес клона (тем же /26, что у основы: маршрут на подблок)
    [ -n "${GUEST_PROBE_ADDR:-}" ] && { nsx ip addr replace "${GUEST_PROBE_ADDR:-}" dev "$iface" || say "ВНИМАНИЕ: второй адрес клона ${GUEST_PROBE_ADDR:-} не встал"; }
    zone_nft "$ifaces" || die "nft отверг таблицу зоны"
    # ответы на блоки пула — через veth в зону (иначе хост увёл бы их маршрутом по умолчанию)
    for pair in $(state_get netmap); do ip route replace "${pair#*=}" via "$ZONE_V" dev "$VH"; done
    [ -n "$dns" ] || dns="${addr%/*}"
    for a in $dns; do [ "$a" = "${addr%/*}" ] || nsx ip addr replace "$a/32" dev lo; done
    write_dnsmasq "$dns" "$ups"
    write_journal_conf
    write_units "$iface"
    mkdir -p "$VAR"; chmod 0700 "$VAR"
    mkdir -p "$STATE_DIR"
    guest_hand                                       # всё положено — каталоги гостю, до его запуска
    guest_code_open
    systemctl restart awg-bot-guest-dns.service || say "ВНИМАНИЕ: dnsmasq зоны не поднялся"
    systemctl restart awg-bot-guest-dns-reload.path \
        || say "ВНИМАНИЕ: наблюдение за списками резолвера зоны не запущено — новые списки гостя не применятся"
    [ -f "$RUN/env" ] && systemctl restart awg-bot-guest.service || say "ВНИМАНИЕ: env бота основы ещё не положен — юнит не запущен"
    state_write zone=present phase=taking iface="$iface" port="${ports%% *}" ifaces="$ifaces" ports="$ports" \
        zone_cidr="$ZONE_CIDR" zone_rf_cidr="$ZONE_RF_CIDR" taken_at="$(date -Iseconds)"
    say "take: ok"
}

clone_up() {   # clone_up IFACE CIDR — клон из $RUN/awg/IFACE.setconf: создать у хоста, перенести в зону, адрес, MTU
    local iface="$1" addr="$2" tmp="awgc$$" mtu
    nsx ip link show "$iface" >/dev/null 2>&1 && { nsx ip link del "$iface" 2>/dev/null || true; }
    ip link add "$tmp" type amneziawg || return 1
    awg setconf "$tmp" "$RUN/awg/$iface.setconf" || { ip link del "$tmp"; return 1; }
    ip link set "$tmp" netns "$ZONE" || { ip link del "$tmp"; return 1; }
    nsx ip link set "$tmp" name "$iface"
    nsx ip addr replace "$addr" dev "$iface"
    mtu="$(awk -F'=' '/^[[:space:]]*MTU[[:space:]]*=/{gsub(/ /,"",$2); print $2; exit}' "$RUN/awg/$iface.conf")"
    [ -n "$mtu" ] && nsx ip link set "$iface" mtu "$mtu"
    nsx ip link set "$iface" up
}

cmd_restart_clone() {
    need_root
    local ifaces; ifaces="$(state_ifaces)"; [ -n "$ifaces" ] || die "клона нет"
    # хранилище — гостя: конфиг читается как данные и по форме, срез идёт вводом awg, а не файлом
    # в его каталоге (файл по имени гость подменил бы между записью и чтением)
    local iface text; for iface in $ifaces; do
        is_name "$iface" || continue
        text="$(clone_setconf "$iface")" || die "конфиг клона $iface не прочитан или не по форме"
        nsx ip link set "$iface" down
        printf '%s\n' "$text" | nsx awg setconf "$iface" /dev/stdin || die "конфиг клона $iface не принят"
        nsx ip link set "$iface" up
    done
    say "clone: restarted"
}

# ── --serve ─────────────────────────────────────────────────────────────────
wan_if() { ip -j route show default 2>/dev/null | "$PY" -c 'import json,sys; r=json.load(sys.stdin); print(r[0]["dev"] if r else "")' 2>/dev/null || true; }
cake_on() {
    has_cake || { state_write cake=absent; return 0; }
    local wan; wan="$(wan_if)"; [ -n "$wan" ] || return 0
    local prev; prev="$(tc qdisc show dev "$wan" 2>/dev/null | head -n1 | awk '{print $2}')"
    # повторный --serve: cake уже стоит — прежняя дисциплина записана при первом, не затирать
    if [ "$prev" = "cake" ] && [ "$(state_get cake)" != "on" ]; then
        state_write cake=kept cake_dev= cake_prev=; return 0   # CAKE админа с его параметрами — не трогать
    fi
    [ "$prev" = "cake" ] && [ "$(state_get cake)" = "on" ] && prev="$(state_get cake_prev)"
    # с NETMAP хост видит каждое устройство основы своим адресом — делить и по источнику, и по
    # назначению; без него вся зона — один источник против каждого своего пользователя: только по назначению
    # частичный план (клон без блока — netmap_miss) — его устройства для хоста один адрес: только по назначению
    local iso="dual-dsthost"; [ -n "$(state_get netmap)" ] && [ -z "$(state_get netmap_miss)" ] && iso="triple-isolate"
    tc qdisc replace dev "$wan" root cake besteffort "$iso" nat 2>/dev/null && state_write cake=on cake_dev="$wan" cake_prev="${prev:-none}"
}
cake_off() {
    local dev prev; dev="$(state_get cake_dev)"; prev="$(state_get cake_prev)"
    [ "$(state_get cake)" = "kept" ] && { state_write cake=off; return 0; }
    [ -n "$dev" ] || return 0
    if [ -n "$prev" ] && [ "$prev" != "none" ] && [ "$prev" != "cake" ]; then tc qdisc replace dev "$dev" root "$prev" 2>/dev/null || tc qdisc del dev "$dev" root 2>/dev/null
    else tc qdisc del dev "$dev" root 2>/dev/null; fi
    state_write cake=off cake_dev= cake_prev=
}
cmd_serve() {
    need_root
    [ -n "$(state_get iface)" ] || die "клона нет — сначала --take"
    cake_on
    state_write phase=serving serving_at="$(date -Iseconds)" webhook_port="${WEBHOOK_PORT:-}"
    zone_nft "$(state_ifaces)" || die "nft отверг таблицу зоны"   # вход вебхука с veth — только теперь, когда порт известен
    say "serve: ok"
}

# ── снятие ──────────────────────────────────────────────────────────────────
guest_stop() {
    systemctl stop awg-bot-guest-dns-reload.path 2>/dev/null || true       # сначала наблюдение: гость на остановке не дёргает резолвер
    systemctl stop awg-bot-guest.service 2>/dev/null || true
    systemctl stop awg-bot-guest-dns.service 2>/dev/null || true
    local ifaces; ifaces="$(state_ifaces)"
    local iface; for iface in $ifaces; do nsx ip link del "$iface" 2>/dev/null; done
    while ip rule del iif "$RH" lookup "$RF_TABLE" 2>/dev/null; do :; done
    ip link del "$VH" 2>/dev/null; ip link del "$RH" 2>/dev/null
    zone_nft ""
}
conntrack_flush_ports() {   # записи conntrack по портам клонов: NAT привязан к первому пакету потока —
    local p                  # живые потоки пользователей иначе не попадут под DNAT хвоста
    command -v conntrack >/dev/null 2>&1 || { say "ВНИМАНИЕ: нет conntrack — потоки пользователей, идущие сейчас, пересылки не получат"; return 0; }
    for p in $(state_get ports); do conntrack -D -p udp --orig-port-dst "$p" >/dev/null 2>&1 || true; done
}
cmd_relay() {
    need_root
    guest_stop
    state_write phase=relay relay_to="${RELAY_TO:-}" relay_at="$(date -Iseconds)" iface= ifaces= netmap= netmap_why= netmap_miss=
    say "relay: ok"
}
units_reset() {   # отказ своих юнитов зоны (разовый перезапуск резолвера по спискам и прочие) — прочь из systemd
    # отказавший юнит остаётся в systemd «failed» и после остановки и удаления файла: хост числится degraded,
    # каждый отказ списков гостя — ещё одна такая строка у мониторинга; сбрасываются только имена зоны
    local u
    for u in "$DNS_RELOAD_UNIT" "$DNS_PATH_UNIT" "$DNS_UNIT" "$UNIT"; do
        systemctl reset-failed "$(basename "$u")" 2>/dev/null || true
    done
}
journal_stop() {   # экземпляр журнала гостя (пространство $ZONE) — прочь, если гость не работает
    # юнит гостя с LogNamespace поднимает его сам при следующем старте; при живом госте (остановка не
    # прошла) журнал ему ещё нужен
    systemctl is-active --quiet awg-bot-guest.service && return 0
    systemctl stop "systemd-journald@$ZONE.socket" "systemd-journald-varlink@$ZONE.socket" \
        "systemd-journald@$ZONE.service" 2>/dev/null || true
}
cmd_teardown() {
    need_root
    guest_stop
    journal_stop
    units_reset
    state_write phase=idle iface= ifaces= ports= port= relay_to= webhook_port= netmap= netmap_why= netmap_miss= probe_addr= probe_net=
    say "teardown: ok"
}
cmd_wipe() {
    need_root
    guest_stop
    if mountpoint -q "$RUN"; then umount -l "$RUN" 2>/dev/null || true; fi
    rm -rf "$RUN" "$VAR"
    rm -f "$STATE_DIR/dnsmasq.conf" "$STATE_DIR/dnsmasq-rf.conf" "$STATE_DIR/dnsmasq-rf.applied" "$STATE_DIR/resolv.conf"
    rm -rf /run/log/journal/*."$ZONE" /var/log/journal/*."$ZONE" 2>/dev/null
    rm -f "$UNIT" "$DNS_UNIT" "$DNS_PATH_UNIT" "$DNS_RELOAD_UNIT"; systemctl daemon-reload 2>/dev/null || true
    units_reset                                      # экземпляр журнала гостя стирание оставляет: его снимает снятие зоны
    cake_off
    if [ "$(state_get phase)" = "relay" ]; then
        # пересылка хвоста идёт на хосте по state.json: фаза и адрес основы остаются до конца relay
        state_write webhook_port= wiped_at="$(date -Iseconds)"
    else
        state_write phase=idle iface= ifaces= ports= port= relay_to= webhook_port= netmap= netmap_why= netmap_miss= wiped_at="$(date -Iseconds)"
    fi
    say "wipe: ok"
}
cmd_status() {
    if [ -e "$NS" ]; then say "zone=present"; else say "zone=absent"; fi
    if [ -e "$NS" ] && nsx ip link show "$XN" >/dev/null 2>&1; then say "tg=up"; else say "tg=down"; fi
    say "phase=$(state_get phase)"; say "iface=$(state_get iface)"; say "ifaces=$(state_ifaces)"; say "netmap=$(state_get netmap)"
    say "netmap_why=$(state_get netmap_why)"; say "netmap_miss=$(state_get netmap_miss)"
    if mountpoint -q "$RUN" 2>/dev/null; then say "store=mounted"; else say "store=absent"; fi
    systemctl is-active awg-bot-guest.service >/dev/null 2>&1 && say "guest=active" || say "guest=inactive"
    [ -f "$VAR/rep.bin" ] && say "rep=present" || say "rep=absent"
}

case "${1:-}" in
    --plan) cmd_plan ;;
    --selftest) cmd_selftest ;;
    --shell) cmd_shell ;;
    --store) need_root; store_mount; say "store: $(store_kind)" ;;
    --store-fresh) cmd_store_fresh ;;
    --dns-apply) cmd_dns_apply ;;
    --take) cmd_take ;;
    --serve) cmd_serve ;;
    --restart-clone) cmd_restart_clone ;;
    --guest-mem) cmd_guest_mem ;;
    --relay) cmd_relay ;;
    --relay-flush) need_root; conntrack_flush_ports; say "relay-flush: ok" ;;   # после отрисовки DNAT хвоста ботом и на clone_up (уже без DNAT)
    --teardown) cmd_teardown ;;
    --wipe) cmd_wipe ;;
    --status) cmd_status ;;
    *) say "использование: $0 --plan|--selftest|--shell|--store|--store-fresh|--dns-apply|--take|--serve|--restart-clone|--guest-mem|--relay|--relay-flush|--teardown|--wipe|--status"; exit 2 ;;
esac
