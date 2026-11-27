"""
config.py — фасад конфигурации AWG-бота.

Значения вынесены в conf/*.yaml по разделам (app, subscription, limits, grace,
pause, quiet_hours, monitoring). Этот модуль грузит «холодную» часть — то, что
меняется только с рестартом (топология, пути, режим запуска) — в имена
модульного уровня. «Горячие» ключи (сроки, лимиты, тихие часы, расписания) код
читает через awgbot.common.settings и подхватывает без рестарта; список — в конце
файла.

Секреты (BOT_TOKEN, ADMIN_ID) — только из окружения/env, НЕ из yaml (yaml в git).
Крипто-материал сервера (обфускация, ключи, psk, порт) — не тут, его читает live
из конфига интерфейса infra/awg/ (единый источник истины).
"""
from __future__ import annotations

import os
from pathlib import Path
import yaml

from awgbot.common import clock as _zone_mod
from awgbot.common import conflayout as _conflayout

# ─────────────────────────────────────────────────────────────────────────────
# Пути (FHS: код в /opt, состояние в /var/lib, конфиг/секреты в /etc)
# ─────────────────────────────────────────────────────────────────────────────
# Состояние и конфиг ВЫНЕСЕНЫ из папки кода: перемещение/обновление кода их не
# трогает, а установщик/детект работают по фиксированным путям. Для разработки
# и нестандартных инсталляций всё переопределяется переменными окружения; при их
# отсутствии берём FHS-путь, а если его нет (запуск из исходников) — локальную
# папку в КОРНЕ репозитория (config.py лежит в awgbot/common/ → корень = parents[2]).
BASE_DIR = Path(__file__).resolve().parents[2]


def _resolve_dir(env_var: str, fhs: str, dev: Path) -> Path:
    v = os.environ.get(env_var)
    if v:
        return Path(v)
    return Path(fhs) if Path(fhs).exists() else dev


# conf/*.yaml редактируются установщиком → живут в /etc (переживают обновление кода)
_CONF_FHS = "/etc/awg-bot/conf"
CONF_DIR = _resolve_dir("AWG_BOT_CONF_DIR", _CONF_FHS, BASE_DIR / "conf")
# Раскладка по каталогам частей (common/conflayout): каталоги частей — соседи прежнего
# conf/, а его самого после переноса может не быть. Тогда настройки — там, а не в шаблонах
# поставки, куда свёл бы запасной путь разработки.
if not os.environ.get("AWG_BOT_CONF_DIR") and _conflayout.parts_root(_CONF_FHS) is not None:
    CONF_DIR = Path(_CONF_FHS)
_PARTS_ROOT = _conflayout.parts_root(CONF_DIR)  # None — прежняя раскладка: всё в CONF_DIR
# БД и бэкапы — состояние в /var/lib (каталог заводит установщик; для dev — ./data).
# runtime/main/ создаёт подкаталоги при старте.
DATA_DIR = _resolve_dir("AWG_BOT_DATA_DIR", "/var/lib/awg-bot", BASE_DIR / "data")
DB_PATH = DATA_DIR / "bot.db"
BACKUP_DIR = DATA_DIR / "backups"


def _read_yaml(path: Path) -> dict:
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _load_yaml(name: str) -> dict:
    """Прочитать conf/<name>.yaml → dict (пустой при отсутствии/пустоте); в раскладке по
    частям — тот же вид, собранный из файлов частей по таблице раскладки."""
    if _PARTS_ROOT is not None:
        return _conflayout.assemble(name, {f: _read_yaml(_PARTS_ROOT / f) for f in _conflayout.files(name)})
    return _read_yaml(CONF_DIR / f"{name}.yaml")


# ─────────────────────────────────────────────────────────────────────────────
# Секреты из .env (минимальный парсер, без зависимости от dotenv)
# ─────────────────────────────────────────────────────────────────────────────
def _load_env_file(path: Path) -> None:
    """KEY=VALUE из .env, не перезатирая реальное окружение (приоритет у него —
    удобно для systemd EnvironmentFile)."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


# Секреты в норме приходят от systemd (EnvironmentFile=/etc/awg-bot/env → уже в
# окружении). Здесь — запасной путь для ручного запуска: грузим первый найденный
# из AWG_BOT_ENV / /etc/awg-bot/env / ./.env (реальное окружение приоритетнее —
# _load_env_file использует setdefault).
ENV_PATH: Path | None = None            # какой env-файл загружен (для бэкапа)
for _env_path in (os.environ.get("AWG_BOT_ENV"), "/etc/awg-bot/env", str(BASE_DIR / ".env")):
    if _env_path and Path(_env_path).exists():
        _load_env_file(Path(_env_path))
        ENV_PATH = Path(_env_path)
        break

BOT_TOKEN: str = os.environ.get("BOT_TOKEN", "")
# Номер Telegram администратора. Пока служба работает, истина — основная привязка администратора в
# идентичности: `config.ADMIN_ID` читается через поставщика, которого регистрирует вход службы
# (`admin_source_set`), — второй аккаунт и смена аккаунта действуют сразу, без перезапуска. Поставщика
# нет или участника ещё нет (команда терминала, первый старт, тесты) — значение окружения; файл
# окружения при смене на ходу подправляет служба (зеркало: его читают команды и установщик).
_ENV_ADMIN_ID: int = int(os.environ["ADMIN_ID"]) if os.environ.get("ADMIN_ID") else 0
_admin_source = None                    # () -> int: номер из идентичности; 0 — не знает


def admin_source_set(source) -> None:
    """Поставщик номера администратора из идентичности (`None` — снять)."""
    global _admin_source
    _admin_source = source


def admin_env() -> int:
    """Номер администратора из окружения установки (без поставщика)."""
    return _ENV_ADMIN_ID


def admin_env_put(tg_id: int) -> None:
    """Окружение процесса — по записанному зеркалу (файл пишет вызывающий)."""
    global _ENV_ADMIN_ID
    _ENV_ADMIN_ID = int(tg_id)
    os.environ["ADMIN_ID"] = str(int(tg_id))


_admin_failed_at = 0.0


def _admin_source_failed(e: Exception) -> None:
    """Поставщик номера администратора отказал — в журнал, не чаще раза в минуту."""
    global _admin_failed_at
    import logging
    import time
    now = time.monotonic()
    if now - _admin_failed_at >= 60 or not _admin_failed_at:
        _admin_failed_at = now
        logging.getLogger("awgbot.config").warning(
            "номер администратора из идентичности не прочитан (%s: %s) — беру из окружения", type(e).__name__, e)


def __getattr__(name: str) -> int:
    if name != "ADMIN_ID":
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    source = _admin_source
    if source is not None:
        try:
            got = int(source() or 0)
        except Exception as e:          # noqa: BLE001 — поставщик не ответил: значение окружения, как без него
            got = 0
            _admin_source_failed(e)
        if got:
            return got
    return _ENV_ADMIN_ID

# Секреты шифрования бэкапов и креды почты в env не живут: их держит БД, а
# задают с экранов бота (Резервное копирование → Шифрование; E-mail). Прежняя
# схема с BACKUP_KEY/BACKUP_PASSPHRASE и EMAIL_RESUME_* в env переносилась в БД
# до v2.10.0 — минимальной поддерживаемой версии; переноса больше нет.

# ── Обновления бота (self-update из ПУБЛИЧНОГО GitHub-репо) ───────────────────
# Бот раз в сутки (и на старте) смотрит релизы репо, находит СЛЕДУЮЩУЮ версию за
# установленной (__version__) и уведомляет; по кнопке качает ассет, сверяет
# sha256 (GitHub отдаёт его в assets[].digest) и зовёт `awg-bot update`. Репо
# публичный → анонимный GET, никаких токенов. Фича «спит» только если наша версия
# не найдена среди тегов релизов (нерелизная сборка) — это решает сам модуль.
from awgbot import __version__ as _version_mod  # noqa: E402
INSTALLED_VERSION = _version_mod.__version__
_updates = _load_yaml("updates")
UPDATES_REPO: str = _updates.get("repo", "justSunny12/awg-bot")
UPDATES_ASSET_NAME: str = _updates.get("asset_name", "awg-bot.tgz")
# Метаданные релиза (адресаты, минимумы, поколение, условия на другую роль) —
# второй ассет рядом с поставкой: читается до скачивания (agent/updates/github/meta.py).
UPDATES_META_ASSET_NAME: str = _updates.get("meta_asset_name", "awg-bot-release.json")
# Расписание проверки (poll_schedule/poll_hour/poll_minute) — hot, читается в
# scheduler через settings.get, не здесь.


def validate() -> None:
    """Проверка обязательных параметров. Зовётся из runtime/main/ при старте (импорт
    модуля тестами/скриптами не требует заполненного конфига).

    Секреты — из окружения/.env; топология — из yaml (/etc/awg-bot/conf, генерит
    установщик). Пусто → падаем с указанием, ЧТО и ГДЕ задать."""
    admin = globals().get("ADMIN_ID", _ENV_ADMIN_ID)      # подменённое тестом — как есть, иначе окружение
    # Шлюзу ни то ни другое не обязательно: без токена он работает без бота (настройки ведёт
    # сервер AWG, вопросы — командой на шлюзе), а администратора называет идентичность агента —
    # сопряжение и принятый раздел документа, не окружение установки
    secrets = () if ROLE == "gateway" else (("BOT_TOKEN", BOT_TOKEN), ("ADMIN_ID", admin))
    missing_secrets = [n for n, v in secrets if not v]
    if missing_secrets:
        raise RuntimeError(
            "Не заданы обязательные переменные окружения: " + ", ".join(missing_secrets) +
            ". Укажи их в /etc/awg-bot/env (или в файле .env).")

    if ROLE not in ("client", "gateway"):
        raise RuntimeError(
            f"Неизвестная role={ROLE!r} в app.yaml. Допустимо: client (бот при "
            f"awg-сервере) или gateway (агент на шлюзе маршрутизации).")
    if GUEST and ROLE != "client":
        raise RuntimeError("Гостевой режим (AWG_BOT_GUEST / app.guest) — только у основного бота, не у агента.")

    # Топология — обязательные ключи yaml, СВОИ у каждой роли: шлюзу не нужен
    # ни server_host, ни порт — он не выдаёт конфигов. Требовать их у агента
    # значило бы заставлять установщика выдумывать значения, которые никто
    # никогда не прочтёт.
    if ROLE == "gateway":
        return
    checks = [
        ("server_host", SERVER_HOST, "app.yaml: network.server_host"),
        ("server_port", SERVER_PORT, "app.yaml: network.server_port"),
    ]
    missing_conf = [where for _, val, where in checks if not val]
    if missing_conf:
        raise RuntimeError(
            "Не заданы обязательные параметры конфига: " + "; ".join(missing_conf) +
            ". Заполните их (обычно это делает установщик).")


# ─────────────────────────────────────────────────────────────────────────────
# app.yaml — инфраструктура
# ─────────────────────────────────────────────────────────────────────────────
_app = _load_yaml("app")

# Пояс показа: ключ timezone (необязателен) или пояс хоста — common/clock.py.
# Пояс хранения — отдельно и постоянный (util/timeutil: UTC+3).
_zone = _zone_mod.resolve(str(_app.get("timezone") or ""))
TZ, TZ_NAME, TZ_SOURCE = _zone.tz, _zone.name, _zone.source
TZ_HOST_NAME, TZ_BAD_VALUE, TZ_HOST_KNOWN = _zone.host_name, _zone.bad_value, _zone.host_known

# ── Роль установки (docs/ROADMAP.md, п.7) ────────────────────────────────────
# "client"  — обычный бот при awg-сервере (всё, что было всегда);
# "gateway" — агент на шлюзе условной маршрутизации: наблюдаемость линка и
#             железа, свой Telegram-токен, никакой механики пользователей.
# Дефолт — client: боевой app.yaml при обновлении не мигрирует, и отсутствие
# ключа обязано означать «сервер, который обновился».
ROLE = str(_app.get("role") or "client").strip().lower()
# Гостевой режим — тот же основной бот, но запущенный на резерве с данными
# основы (взаимный резерв серверов): признак — переменная AWG_BOT_GUEST юнита
# гостя или `guest: true` в его app.yaml (его собирает процесс открытия). Не
# новая роль: пользователи и админ основы видят тот же бот; отличия — в старте,
# планировщике и отказах хостовых сервисов (runtime/main/guest.py).
GUEST: bool = (str(os.environ.get("AWG_BOT_GUEST", "") or "").strip().lower() in ("1", "true", "yes")
               or bool(_app.get("guest")))

_gw = _app.get("gateway", {})
# Интерфейс линка до ВПС и каталог его конфига — те же, что у скриптов обвязки.
GW_LINK_IF = _gw.get("link_interface", "awglink")
GW_CONF_DIR = _gw.get("conf_dir", "/etc/amnezia/amneziawg")
GW_LINK_CONF = f"{GW_CONF_DIR}/{GW_LINK_IF}.conf"
# Юнит, реассертящий обвязку шлюза (ставит routing-gw-setup.sh).
GW_UNIT = _gw.get("unit", "awg-link-gw.service")
# Подсеть пользователей ВПС — для проверки MASQUERADE. Пустая строка выключает
# ровно эту проверку (агент честно скажет об этом в докторе), остальным она не
# нужна: подсеть живёт в юните шлюза, а дублировать её сюда руками — ещё одно
# место, где она замерзает. Задавать стоит, когда установщик научится сам.
GW_CLIENT_SUBNET = _gw.get("client_subnet", "")
# Туннель шлюза к ВПС (аплинк) — по нему шлюз является устройством
# админа в основном боте и по его ключу помечается как шлюз. Пусто —
# автоопределение: не-линк awg-интерфейс с тем же хостом Endpoint, что у линка.
GW_UPLINK_IF: str = _gw.get("uplink_interface", "") or ""

_awg = _app.get("awg", {})

# Идентификатор протокола для приложения AmneziaVPN. Уезжает в vpn:// полями
# формата приложения (domain/configgen.py) и разбирается на телефоне
# пользователя. Зашит во все выданные ссылки: менять его нельзя НИКОГДА, кроме
# как одновременно с перевыпуском всех ссылок (переезд профилей, docs/ROADMAP.md).
PROTOCOL_ID = _awg.get("protocol_id") or "amnezia-awg2"
AWG_INTERFACE = _awg.get("interface", "awg0")
# Каталог awg-quick на хосте, как в шаблоне conf/app.yaml.
AWG_DIR = _awg.get("conf_dir", "/etc/amnezia/amneziawg")
CONF_PATH = f"{AWG_DIR}/{AWG_INTERFACE}.conf"
PSK_PATH = f"{AWG_DIR}/wireguard_psk.key"

# ── Переезд профилей (docs/ROADMAP.md, п.3) ─────────────────────────────────
# Второй интерфейс с новыми параметрами, поднятый рядом со старым на время
# переезда. ПУСТОЕ значение ⇒ переезда нет вовсе: рычаг не показывается, строки
# прогресса нет, всё идёт по-старому. Ровно как routing.gw_interface — там та же
# конвенция и тот же аварийный рубильник: очистил ключ, перезапустил бота.
#
# Само наличие ключа переезд НЕ начинает: он лишь делает рычаг доступным.
MIGRATION_INTERFACE: str = _awg.get("migration_interface", "")
# Своя подсеть у второго интерфейса — не украшение: комплекты пиров тогда не
# пересекаются, аллокатор нового конфига видит только свои адреса, и забота
# «двойной комплект должен помещаться в /24» исчезает вовсе.
MIGRATION_SUBNET_PREFIX: str = _awg.get("migration_subnet_prefix", "")
# DNS двойников в окне переезда (резолвер на новом интерфейсе); горячее чтение
# через settings в configgen.dns_for — здесь дефолт для старта.
MIGRATION_DNS: str = _awg.get("migration_dns", "") or ""

# ── Протокольные лимиты Telegram (НЕ настройки: их задаёт не наш конфиг) ─────
# Текст сообщения — 4096, подпись к медиа — 1024, вложений в альбоме — 10.
# Разница между 4096 и 1024 не наша прихоть: 4096-символьная подпись существует,
# но это привилегия Premium-АККАУНТА, а у бота премиума не бывает. Поэтому
# объявление с картинками короче объявления без них — и сказать об этом надо
# ДО того, как админ напишет текст, а не после.
TG_TEXT_MAX = 4096
TG_CAPTION_MAX = 1024
TG_ALBUM_MAX = 10

_net = _app.get("network", {})
SUBNET_PREFIX = _net.get("subnet_prefix", "10.8.1")
# subnet_cidr здесь не загружается: экран сервера и переезд читают его через
# settings, скрипты обвязки — из app.yaml напрямую.
# .2 — первый адрес пользователей новой раскладки (.1 занимает сам сервер).
# Дефолт 1 достался от прежней раскладки с сервером на .0 и отдал бы первому
# пользователю адрес сервера.
IP_HOST_START = _net.get("ip_host_start", 2)
IP_HOST_END = _net.get("ip_host_end", 254)

# Порт SSH хоста — дефолт для таблицы файервола (nftguard) и пер-пирного
# фильтра из туннеля (reconcile_ssh_access). Оба читают его горячо через
# settings; здесь — запасное значение. Порт меняется кнопкой «Изменить порт»
# в разделе «Доступ по SSH» (infra/sshd): она правит и sshd, и app.yaml.
SSH_PORT = int(_net.get("ssh_port", 22))


# Деплой-топология этого хоста. Источник истины — yaml в /etc/awg-bot/conf:
# установщик генерит валидные значения под ответы админа, в эксплуатации админ
# правит их руками (на холодную; переживают обновление кода — код и conf в разных
# каталогах). env для топологии НЕ используется (env — только секреты). Обязательные
# ключи проверяет validate() при старте: пусто → падаем с внятным сообщением.
SERVER_HOST = _net.get("server_host", "")
SERVER_PORT = int(_net.get("server_port") or 0)

# ── Условная маршрутизация ─────────────────────
# Топология фичи — холодная (класс 3): имена наборов, цепочки и таблиц вплавлены
# в реконсиляцию, менять их на горячую нечем. Пороги (потолок списка, свежесть
# хендшейка) — горячие, читаются через settings.get в точке использования.
#
# ROUTING_ENABLED=False (пустой gw_interface) ⇒ фича спит целиком: UI её не
# показывает, реконсиляция не трогает инфраструктуру. Это и аварийный рубильник:
# очистил ключ, перезапустил бота — маршрутизация выключена у всех разом.
_rt = _app.get("routing", {})
ROUTING_GW_INTERFACE: str = _rt.get("gw_interface", "")
ROUTING_ENABLED: bool = bool(ROUTING_GW_INTERFACE)
ROUTING_CLIENT_SUBNET = _rt.get("client_subnet", f"{SUBNET_PREFIX}.0/24")


def routing_client_subnets() -> list[tuple[str, str]]:
    """Подсети пользователей и их интерфейсы: [(подсеть, интерфейс), ...].

    Функция, а не константа: на время переезда профилей подсетей две, и обе
    нуждаются в маршруте и MASQUERADE. Проверять только старую значило бы
    молчать ровно про тех, кто уже переехал.

    Вторая появляется, только когда заданы ОБА ключа переезда: интерфейс без
    подсети проверять нечем, подсеть без интерфейса не к чему привязать.
    """
    pairs = [(ROUTING_CLIENT_SUBNET, AWG_INTERFACE)]
    if MIGRATION_INTERFACE and MIGRATION_SUBNET_PREFIX:
        pairs.append((f"{MIGRATION_SUBNET_PREFIX}.0/24", MIGRATION_INTERFACE))
    return pairs
ROUTING_TABLE = int(_rt.get("table", 100))
ROUTING_FWMARK = int(_rt.get("fwmark", 1))
# Слоты шлюзов: порты и /30 линков по номеру слота.
# Второй порт — не 443 (его держит первый линк); 8443 так же теряется среди
# QUIC-подобного. Больше двух слотов — смысл только при трёх площадках.
ROUTING_LINK_PORTS: list[int] = [int(p) for p in (_rt.get("link_ports") or [443, 8443])]
ROUTING_LINK_CIDRS: list[str] = [str(c) for c in (_rt.get("link_cidrs") or ["10.99.99.0/30", "10.99.99.4/30"])]
ROUTING_GATEWAYS_MAX = int(_rt.get("gateways_max", 2))
# Служебное пространство адресов в туннеле для локальных сетей шлюзов (/12, по
# /16 на слот). Холодное и без экрана: смена меняет адреса всех сетей во всех
# конфигах. Здесь — строка как есть; разбор, проверка и умолчание —
# util/lanspace.space().
ROUTING_LAN_SPACE: str = str(_rt.get("lan_space") or "").strip()

# Имена наборов и цепочек — КОНСТАНТЫ, а не настройка. Админу менять их незачем,
# а сама возможность менять создаёт рассинхрон при обновлении: боевой yaml не
# мигрирует (seed_conf копирует только отсутствующие файлы целиком), поэтому
# однажды прописанное имя переживает смену схемы, и бот начинает искать набор,
# которого больше никто не создаёт. Именно так и вышло при переходе
# ru_base → vpn_base: инфраструктура была исправна, а бот смотрел не туда.
# Оставшиеся в старых yaml ключи set_*/chain/nat_chain просто игнорируются.
ROUTING_SET_USER_PREFIX = "vpn_u"      # набор пользователя N: база + его личные → vpn_u<N>
ROUTING_SET_SRC_PREFIX = "rt_src_u"    # адреса устройств пользователя N → rt_src_u<N>
ROUTING_CHAIN = "AWGBOT_RT"            # маркировка на хосте
ROUTING_DNSMASQ_CONF = _rt.get("dnsmasq_conf", "/etc/dnsmasq.d/awgbot-routing.conf")
ROUTING_DNSMASQ_SERVICE = _rt.get("dnsmasq_service", "dnsmasq")
# Источники базовых списков. Дефолты ЗАШИТЫ в код, а не только в шаблон yaml:
# боевой конфиг при обновлении не мигрирует, и ключ, добавленный в шаблон позже,
# до сервера не доезжает — функция молча остаётся без списков. Один раз мы на
# это уже наступили с именами наборов. В yaml их можно переопределить, но
# отсутствие ключа больше ничего не ломает.
_ITDOG = "https://raw.githubusercontent.com/itdoginfo/allow-domains/main"
# Единственная модель: НА ШЛЮЗ ИДЁТ ТОЛЬКО ТО, ЧТО В НАБОРЕ. Набор перечисляет
# российские сервисы, которым нужен российский адрес; всё прочее выходит
# зарубежным адресом обычным путём.
#
# Обратная модель («на шлюз всё, чего нет в наборе») существовала и упразднена:
# через канал шлюза шёл почти весь трафик по объёму, и его полоса становилась
# общим потолком для всех пользователей. Плюс промах списка там ломал
# ЗАГРАНИЧНЫЙ сервис — молча, потому что связать «сайт не открывается» с
# маршрутизацией почти невозможно. Здесь промах ломает российский сервис, и он
# жалуется вслух: «этот адрес не из России».
#
# Источники дополняют друг друга: пересечение всего 9 доменов из 39, вместе
# покрывают 638.
#   • itdoginfo/allow-domains Russia/outside-* — формат dnsmasq-ipset наш парсер
#     читает как есть. Короткий, но точный: госуслуги, налоговая, РЖД, почта.
#   • UnRKN/ru-blocklist — «РУ-сайты и приложения, не работающие с VPN».
#     Крупнее: банки, маркетплейсы, VK, Яндекс, hh, 2GIS.
ROUTING_LISTS_HOME_URLS = list(_rt.get("lists_home_urls") or [
    f"{_ITDOG}/Russia/outside-dnsmasq-ipset.lst",
    "https://raw.githubusercontent.com/UnRKN/ru-blocklist/main/ru-blocklist.txt",
])



def routing_denylist() -> list[str]:
    """Домены, запрещённые к добавлению в личный список.

    Собственная инфраструктура попадает сюда АВТОМАТИЧЕСКИ, а не переписыванием
    руками в yaml: увести в туннель хост бота или IMAP-ящик email-выхода из
    паузы — это запереть себя, причём тем сильнее, чем нужнее выход. Ручные
    записи из conf добавляются сверху.

    Функция, а не константа: почтовые хосты приходят из email.yaml, который
    заполняет визард уже после первого импорта config.
    """
    out = {d.strip().lower().lstrip(".") for d in (_rt.get("denylist") or []) if d}
    from awgbot.common import settings as _settings
    for host in (SERVER_HOST, _settings.get("email.imap_host", ""), _settings.get("email.smtp_host", "")):
        host = (host or "").strip().lower()
        # только домены: IP в списке бессмысленен (принимаем лишь доменные имена)
        if host and not host.replace(".", "").isdigit():
            out.add(host)
    return sorted(out)

_cc = _app.get("client_config", {})
DNS1 = _cc.get("dns1", "1.1.1.1")
DNS2 = _cc.get("dns2", "1.0.0.1")
MTU = _cc.get("mtu", 1376)
# Диапазон, а не число: фиксированные 25 секунд — метроном, видный без
# расшифровки (см. conf/app.yaml). Дефолт обязан быть таким же, как шаблон.
KEEPALIVE_SECONDS = _cc.get("keepalive_seconds", "25-35")
CLIENT_ALLOWED_IPS = _cc.get("allowed_ips", "0.0.0.0/0, ::/0")
SERVER_NAME = _cc.get("server_name", "Сервер 1")

# ПРИМЕЧАНИЕ: hot-параметры (лимиты, пауза, grace, тихие часы, пороги алертов,
# частота монитора, расписания планировщика/обновлений) БОЛЬШЕ НЕ ЖИВУТ здесь —
# они читаются в точке использования через settings.get из горячего кэша
# conf/*.yaml (см. awgbot/common/settings.py), чтобы применяться без рестарта.
# В config остаётся только то, что вплавлено в инициализацию (класс 3): деплой,
# таймзона, секреты, а также немногое, что читается на старте и меняется редко.

_sch = _app.get("scheduler", {})
WATCHER_DEBOUNCE_SECONDS = _sch.get("watcher_debounce_seconds", 2)

_mis = _app.get("misfire_grace", {})
MISFIRE_GRACE_INTERVAL_SECONDS = _mis.get("interval_seconds", 120)
MISFIRE_GRACE_EXPIRY_SECONDS = _mis.get("expiry_seconds", 300)
MISFIRE_GRACE_CRON_SECONDS = _mis.get("cron_seconds", 3600)

MISSING_SWEEPS_THRESHOLD = _app.get("missing_sweeps_threshold", 2)

_hist = _app.get("history", {})
HISTORY_RETENTION_YEARS = _hist.get("retention_years", 2)
HISTORY_PURGE_BATCH_SIZE = _hist.get("purge_batch_size", 500)
HISTORY_ACTION_LOG_DAYS = _hist.get("action_log_days", 730)


# ─────────────────────────────────────────────────────────────────────────────
# subscription.yaml
# ─────────────────────────────────────────────────────────────────────────────
_sub = _load_yaml("subscription")
PERIOD_CHOICES = _sub.get("period_choices", ["day", "week", "month", "year", "never"])
PERIOD_LABELS = _sub.get("period_labels", {})
NOTIFY_THRESHOLDS_MINUTES = [tuple(x) for x in _sub.get("notify_thresholds_minutes", [])]


# ─────────────────────────────────────────────────────────────────────────────
# bot_identity.yaml — публичное имя и описания бота (маскирующие формулировки)
# ─────────────────────────────────────────────────────────────────────────────
_bi = _load_yaml("bot_identity")
BOT_NAME = _bi.get("name", "")
BOT_DESCRIPTION = _bi.get("description", "")
BOT_SHORT_DESCRIPTION = _bi.get("short_description", "")


# Только собственные имена модуля: без фильтра сюда попадали os, Path, yaml и
# ZoneInfo, и `from config import *` тащил чужие модули в чужое пространство имён.
_REEXPORTED = {"os", "Path", "ZoneInfo", "yaml", "annotations"}
__all__ = [name for name in dir()
           if not name.startswith("_") and name not in _REEXPORTED]
