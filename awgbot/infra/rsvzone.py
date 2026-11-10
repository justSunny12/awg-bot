"""
rsvzone.py — гостевая зона резерва глазами агента и пути хранилища гостя.
Скрипт зоны (install/reserve-zone-setup.sh) запускает core (`zone.*`): отсюда
ему идут параметры (подсети, клон, адреса), а не команды и не окружение;
долгое (подъём зоны, пакеты) идёт заданием core, итог ждём опросом. Модуль
зовёт и читает состояние.

Состояние зоны (`/run/awg-bot/rsv/state.json`, без секретов) пишет скрипт;
бот читает его файервол хоста (порты клонов — `ports`, первый ещё и в `port`;
порт вебхука, пересылка хвоста по всем портам клонов), счётчики трафика
гостя (сумма по клонам из `ifaces`) и карточки. Клонов два, когда у основы
есть интерфейс окна переезда профилей: его конфиг процесс открытия кладёт в
хранилище сам, `take(extra=…)` передаёт скрипту только имя и адрес. Хранилище гостя (`/run/awg-bot-guest`, tmpfs в памяти) заполняет
процесс открытия (tools/rsvopen.py) — здесь только имена файлов, которые
знают обе стороны: ключ пакета, настройки вебхука, пул адресов Telegram,
отметка «право отвечать в Telegram — у гостя».

Пакеты зоны (`ZONE_TOOLS`: dnsmasq, conntrack) скрипт не ставит — их ставит
`install_tools` (apt-get у core, без вопросов); нет apt-get — ZoneError с тем,
что поставить руками.

Секретное в аргументы не кладётся никогда: конфиг клона core отдаёт скрипту
вводом, ключи — только в файлах хранилища (0600).

Вывод режима при коде 0 никто не пересказывает (процесс открытия — тоже):
строки «ВНИМАНИЕ» скрипта (NETMAP не встал, клон окна не поднялся, нет
conntrack) пишет в журнал предупреждением core, остальное — отладкой здесь.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from awgbot.common import config
from awgbot.util import fsatomic, jsonfile

log = logging.getLogger(__name__)

ZONE = os.environ.get("RSV_ZONE", "awg-guest")
RUN_DIR = Path(os.environ.get("RSV_RUN", "/run/awg-bot-guest"))
VAR_DIR = Path(os.environ.get("RSV_VAR", "/var/lib/awg-bot-guest"))
STATE_DIR = Path(os.environ.get("RSV_STATE_DIR", "/run/awg-bot/rsv"))
STATE_PATH = STATE_DIR / "state.json"
GUEST_SOCK = STATE_DIR / "guest.sock"           # локальный канал бот резерва ↔ гость
OPEN_STATUS = STATE_DIR / "open.status"         # ход процесса открытия (без секретов)
REP_PATH = VAR_DIR / "rep.bin"                  # шифрованный снимок реплики под K
K_FILE = RUN_DIR / "k"                          # ключ пакета в хранилище гостя (hex, 0600)
WEBHOOK_FILE = RUN_DIR / "webhook.json"         # порт, путь, секрет, сертификат вебхука
TG_POOL_FILE = RUN_DIR / "tg_pool.json"         # пул адресов Telegram для слушателя
TG_TAKE_FILE = RUN_DIR / "tg_take"              # отметка: ставить вебхук (факт записи)
HOOK_FOREIGN_FILE = RUN_DIR / "hook_foreign"    # отметка гостя: вебхук не здесь — Telegram у основы (переживает рестарт юнита)


def links_dir(data_dir=None) -> Path:
    """Стороны линков шлюзов основы — по текущему каталогу данных (не фиксируется
    при импорте: тесты и CLI подменяют DATA_DIR позже; вызывающий может передать
    свой config.DATA_DIR); окружение RSV_LINKS_DIR — переопределение."""
    return Path(os.environ.get("RSV_LINKS_DIR") or (Path(data_dir or config.DATA_DIR) / "reserve" / "links"))
GUEST_UNIT = "awg-bot-guest.service"
PHASES = ("idle", "taking", "serving", "relay")

_MB = 1024 * 1024
OPEN_MEM_FLOOR_MB = 192          # процесс открытия: прежний потолок — нижняя граница
GUEST_MEM_FLOOR_MB = 160         # гость: прежний потолок — нижняя граница (скрипт зоны ниже не ставит)
STORE_FLOOR_MB = 32              # хранилище гостя: прежний размер tmpfs — нижняя граница (скрипт зоны ниже не ставит)
STORE_CEIL_MB = 4096             # и верх: больше — заведомо мусор (база бота столько не весит)
PKG_MEM_WARN_BYTES = 64 * _MB    # база основы (без её размера — пакет) больше — карточка резерва предупреждает о памяти


def _mb_up(n: int) -> int:
    return -(-max(0, int(n)) // _MB)


def open_memory_mb(pkg_bytes: int, db_bytes: int = 0, rep_bytes: int = 0) -> int:
    """Потолок памяти процесса открытия (tools/rsvopen.py), не меньше прежних 192 МБ:
    128 МБ + 4 × (пакет + снимок `rep.bin`) + 2 × база.

    База — двоичная часть пакета (util/rsvpkg/seal, формат 2) и база снимка: в памяти
    она только сжатой, распаковка идёт потоком прямо в хранилище. Одновременно в памяти:
    файл пакета (и снимка) целиком, срез шифротекста двоичной части и её расшифровка
    (у NaCl — две копии) — до четырёх копий сжатого (пакет ≤ 16 МБ); база в хранилище
    (tmpfs числится в cgroup записавшего, 1 ×) и журнал SQLite поверх неё, когда
    процесс применяет журнал правок (до 1 ×). 128 МБ — интерпретатор с библиотеками,
    кэш SQLite журнала, части-JSON и прочее. `db_bytes` — размер базы основы (поле
    `db_size` слова `pkg`; снимок `rep.bin` новее пакета — больший из двух), 0 — не
    известен; `rep_bytes` — размер файла `rep.bin` (0 — снимка нет)."""
    return max(OPEN_MEM_FLOOR_MB, 128 + 4 * (_mb_up(pkg_bytes) + _mb_up(rep_bytes)) + 2 * _mb_up(db_bytes))


DB_SIZE_CEIL = STORE_CEIL_MB * _MB   # размер базы из слова `pkg` больше — заведомо мусор: не известен


def db_size_of(v) -> int:
    """Размер базы основы (несжатой) — из слова `pkg` или записи о пакете `rsv_pkg_in`;
    0 — не известен (пакет прежней основы, мусор)."""
    if isinstance(v, bool):
        return 0
    try:
        n = int(v or 0)
    except (TypeError, ValueError):
        return 0
    return n if 0 < n <= DB_SIZE_CEIL else 0


def store_mb(db_bytes: int) -> int:
    """Размер хранилища гостя (tmpfs `RUN_DIR`): до трёх копий базы сразу — `bot.db`,
    `bot.db.prev` (база, подменённая снимком `rep.bin` на старте гостя, остаётся рядом) и
    временная (`rsv-snap-*.db` — копия для снимка `rep.bin`; `.tmp` записи при подмене базы),
    плюс 16 МБ на WAL, списки РФ-доступа, конфиги и сертификат вебхука — 16 МБ + 3 × размер
    базы, не меньше прежних 32 и не больше 4096. `rep.bin` и журнал данных гостя — на диске
    (`VAR_DIR`), в хранилище их нет."""
    return min(STORE_CEIL_MB, max(STORE_FLOOR_MB, 16 + 3 * _mb_up(db_bytes)))


def guest_memory_mb(db_bytes: int) -> int:
    """Потолок памяти гостя: процесс — 96 МБ и копия базы в памяти, плюс
    хранилище гостя целиком (`store_mb`): страницы tmpfs числятся в memory cgroup того, кто
    их записал, — всё, что гость пишет в хранилище (подмена базы, `.prev`, копия снимка, WAL),
    входит в MemoryMax его юнита и без свопа не вытесняется. 96 МБ + размер базы +
    `store_mb`, не меньше прежних 160."""
    return max(GUEST_MEM_FLOOR_MB, 96 + _mb_up(db_bytes) + store_mb(db_bytes))


def rep_sizes(path: Path | None = None) -> tuple[int, int]:
    """(размер файла `rep.bin`, размер его базы из открытого заголовка) — без ключа;
    снимка нет или не того формата — (0, 0)."""
    from awgbot.util.rsvpkg import seal
    p = path or REP_PATH
    try:
        with open(p, "rb") as f:
            head = f.read(64)
            size = os.fstat(f.fileno()).st_size
    except OSError:
        return 0, 0
    db = seal.snapshot_db_size(head)
    return (size, db) if db else (0, 0)


def guest_db_size(extra: int = 0) -> int:
    """Больший из размеров базы, с которой стартует гость: база в хранилище, база снимка
    `rep.bin` (гость подхватит его на старте) и `extra` (реплика, которую кладут сейчас)."""
    try:
        here = (RUN_DIR / "data" / "bot.db").stat().st_size
    except OSError:
        here = 0
    return max(int(here), rep_sizes()[1], int(extra or 0))


def guest_fit(extra: int = 0) -> int:
    """Перед стартом гостя ботом резерва: хранилище и потолок памяти юнита — по базе, с
    которой он стартует сейчас (`guest_db_size`), а не по той, что ушла в пакете:
    за обслуживание база растёт, а реплика при передаче бота и снимок `rep.bin` её
    несут. Хранилище перемонтируется размером `store_mb`, юнит — `--guest-mem` с
    `guest_memory_mb`. Сбой — строка в журнал, старт гостя не срывается (прежний
    потолок лучше, чем гость не поднят). Возвращает потолок, МБ (0 — не записан)."""
    if config.GUEST:
        return 0
    db = guest_db_size(extra)
    mb = guest_memory_mb(db)
    try:
        store(store_mb(db))
        guest_mem(mb)
    except ZoneError as e:
        log.warning("резерв: потолок памяти гостя по базе %d МБ не записан: %s", _mb_up(db), e)
        return 0
    log.info("резерв: потолок памяти гостя %d МБ (база %d МБ)", mb, _mb_up(db))
    return mb


ZONE_TOOLS = ("dnsmasq", "conntrack")            # пакеты, без которых зона не полна (резолвер зоны, сброс хвоста)
DEFAULT_POOL = "169.254.96.0/19"                 # умолчание reserve.zone_pool — то же, что в conf/reserve.yaml и скрипте
_pool_told: set[str] = set()                     # битые значения пула, о которых журнал уже сказал
JOB_POLL_S = 25                                  # шаг опроса итога задания core (`job.wait`), с
# Общий предел ожидания задания — сумма сроков его программ у core (`core/zone/ops.py`) с запасом:
# опрос не идёт вечно, если задание зависло (каждый опрос занимает одно из немногих соединений с core)
TAKE_TOTAL_S = 300                               # подъём зоны: скрипт до 240 с
TOOLS_TOTAL_S = 1260                             # пакеты: apt-get update до 300 с и install до 900 с
GUEST_REFUSED = "гостевой экземпляр зоной резерва не управляет"


class ZoneError(RuntimeError):
    """Скрипт зоны отказал; текст — его последние строки. `code`, `why` — имя и
    причина отказа core, если отказал он (иначе пусто)."""
    code = ""
    why = ""


def _zone():
    from awgbot.infra import coreclient
    return coreclient.zone()


def _zone_pool() -> str:
    """Пул NETMAP из `reserve.zone_pool`: сеть IPv4 — как есть; битое значение (опечатка,
    IPv6) core не передаётся — строка в журнал один раз на значение и умолчание:
    иначе план молча остался бы пустым, а причина «NETMAP не встал» — ложной."""
    import ipaddress
    from awgbot.common import settings
    raw = str(settings.get("reserve.zone_pool", DEFAULT_POOL) or DEFAULT_POOL).strip()
    try:
        net = ipaddress.ip_network(raw, strict=False)
        if net.version != 4:
            raise ValueError("не IPv4")
        return str(net)
    except ValueError as e:
        if raw not in _pool_told:
            _pool_told.add(raw)
            log.warning("резерв: reserve.zone_pool = %r не разобран (%s) — NETMAP подсетей клонов по умолчанию %s",
                        raw, e, DEFAULT_POOL)
        return DEFAULT_POOL


def _nets():
    """Подсети veth зоны, пул NETMAP и таблица РФ-доступа — из настроек на каждый
    вызов, чтобы скрипт и бот не разошлись, если умолчания сменили."""
    from awgbot.core.zone.model import ZoneNets
    try:
        from awgbot.common import settings
        return ZoneNets(str(settings.get("reserve.zone_cidr", "169.254.77.0/30") or "169.254.77.0/30"),   # type: ignore[arg-type]
                        str(settings.get("reserve.zone_rf_cidr", "169.254.77.4/30") or "169.254.77.4/30"),   # type: ignore[arg-type]
                        str(settings.get("reserve.zone_tg_cidr", "169.254.77.8/30") or "169.254.77.8/30"),   # type: ignore[arg-type]
                        _zone_pool(), int(config.ROUTING_TABLE))   # type: ignore[arg-type]
    except Exception:                                     # noqa: BLE001 — настройки недоступны (CLI без conf)
        return ZoneNets("169.254.77.0/30", "169.254.77.4/30", "169.254.77.8/30", DEFAULT_POOL, 100)   # type: ignore[arg-type]


def _call(what: str, call):
    """Вызов core; отказ — `ZoneError` словами. Ветка гостя — у вызывающих, до обращения."""
    from awgbot.infra import corewords
    from awgbot.proto.errors import RemoteError
    try:
        return call()
    except RemoteError as e:
        text = corewords.refusal(what, e)
        if e.data.get("tail"):
            text += f" — {e.data.get('tail')}"
        err = ZoneError(text)
        err.code, err.why = e.name, str(e.data.get("why") or "")
        raise err from None
    except ValueError as e:
        raise ZoneError(f"{what}: {e}") from None


def _script_result(mode: str, got) -> str:
    """Итог режима: отказ скрипта — `ZoneError` с хвостом; код 0 — вывод (отладкой в журнал)."""
    if not got.ok:
        raise ZoneError("\n".join(got.out.splitlines()[-4:]) or f"скрипт зоны --{mode} отказал")
    for line in got.out.splitlines():
        if line.strip() and not line.startswith("ВНИМАНИЕ"):     # предупреждения core уже записал
            log.debug("резерв: зона --%s: %s", mode, line)
    return got.out


def _job(what: str, started, total_s: int) -> str:
    """Дождаться итога задания core опросом `job.wait` (факта `job.done` у агента
    пока нет); не дождались за `total_s` — `ZoneError` (задание core этим не снимается)."""
    import time
    from awgbot.infra import coreclient
    deadline = time.monotonic() + total_s
    while True:
        job = _call(what, lambda: coreclient.job().wait(started.job, JOB_POLL_S))
        if job.done:
            break
        if time.monotonic() >= deadline:
            raise ZoneError(f"{what}: задание не закончилось за {total_s // 60} мин")
    if not job.ok:
        raise ZoneError("\n".join(job.out.splitlines()[-4:]) or job.how or f"{what}: не удалось")
    return job.out


def run(mode: str, *, env: dict | None = None, stdin: str | None = None, timeout: int = 0) -> str:
    """Прежний вид вызова по имени режима — для путей без своих аргументов
    (`shell`, `teardown`, `wipe`, `relay-flush`, `status`); сроки держит core."""
    if config.GUEST:
        raise ZoneError(GUEST_REFUSED)
    m = mode.lstrip("-")
    nets = _nets()
    if m == "relay-flush":
        return _script_result(m, _call("зона", lambda: _zone().relay_flush(nets)))
    if m in ("shell", "teardown", "wipe"):
        if m == "shell":
            return shell()
        return _script_result(m, _call("зона", lambda: getattr(_zone(), m)(nets)))
    if m == "status":
        return "\n".join(f"{kv.key}={kv.value}" for kv in _call("зона", lambda: _zone().status(nets)))
    raise ZoneError(f"режим --{m} зовётся своей функцией")


def plan() -> dict:
    """`--plan`: store, cake, netns, awg, webhook_port, zone."""
    if config.GUEST:
        return {"error": GUEST_REFUSED}
    try:
        return {kv.key: kv.value for kv in _call("зона", lambda: _zone().plan(_nets()))}
    except ZoneError as e:
        return {"error": str(e)}


def status() -> dict:
    if config.GUEST:
        return {"error": GUEST_REFUSED}
    try:
        return {kv.key: kv.value for kv in _call("зона", lambda: _zone().status(_nets()))}
    except ZoneError as e:
        return {"error": str(e)}


def install_tools(names: list[str]) -> str:
    """Поставить недостающие пакеты зоны (apt-get, без вопросов) — заданием core.
    Нет apt-get — ZoneError с тем, что поставить руками."""
    if config.GUEST:
        return ""
    want = [n for n in names if n in ZONE_TOOLS]
    if not want:
        return ""
    try:
        started = _call("пакеты зоны", lambda: _zone().install_tools(tuple(want)))   # type: ignore[arg-type]
    except ZoneError as e:
        if (e.code, e.why) == ("unavailable", "apt"):
            raise ZoneError("нет apt-get — поставь руками: " + " ".join(want)) from None
        raise
    _job("пакеты зоны", started, TOOLS_TOTAL_S)
    return " ".join(want)


def state(path: Path | None = None) -> dict:
    """Состояние зоны из state.json; нет файла — пусто (phase=idle). Путь берётся в
    момент вызова (не при импорте) — подмена STATE_PATH в тестах доходит сюда."""
    return jsonfile.read_dict(path or STATE_PATH)


def phase() -> str:
    p = str(state().get("phase") or "idle")
    return p if p in PHASES else "idle"


def zone_addr(cidr: str = "") -> str:
    """Адрес зоны в veth (второй хост /30): сюда DNAT вебхука."""
    import ipaddress
    cidr = cidr or str(state().get("zone_cidr") or "169.254.77.0/30")
    try:
        hosts = list(ipaddress.ip_network(cidr, strict=False).hosts())
        return str(hosts[1]) if len(hosts) >= 2 else ""
    except ValueError:
        return ""


def shell() -> str:
    """Зона-оболочка: пространство, таблица, стороны линков шлюзов основы из
    reserve/links/; порт гостевого канала (routing.link_channel_port) — во вход таблицы зоны."""
    if config.GUEST:
        raise ZoneError(GUEST_REFUSED)
    from awgbot.common import settings
    port = int(settings.get_int("app.routing.link_channel_port", 8787) or 8787)
    return _script_result("shell", _call("зона", lambda: _zone().shell(_nets(), port)))


def store(size_mb: int = 0) -> str:
    """Смонтировать хранилище гостя (до записи в него); size_mb — его размер (`store_mb`):
    уже смонтированный tmpfs core перемонтирует этим размером; 0 — умолчание скрипта
    (32 МБ), смонтированное не трогается."""
    if config.GUEST:
        raise ZoneError(GUEST_REFUSED)
    return _script_result("store", _call("хранилище гостя", lambda: _zone().store_mount(_nets(), int(size_mb))))


def clone_of(iface: dict):
    """Клон параметрами core из проверенного поля `ifaces[]` части VPN пакета —
    то же, что раньше собирал текстом `pkgvpn.clone_conf`."""
    from awgbot.core.iface.model import Opt
    from awgbot.core.zone.model import Clone, ClonePeer
    from awgbot.util.rsvpkg import vpn as pkgvpn
    opts = tuple(Opt(k, str(iface.get("obf", {}).get(k, ""))) for k in pkgvpn._OBFUSCATION_KEYS
                 if iface.get("obf", {}).get(k) and pkgvpn._OBF_VALUE.match(str(iface["obf"][k])))
    peers = tuple(ClonePeer(p["pub"], p.get("psk") or None, p["ip"])
                  for p in list(iface.get("peers", [])) + list(iface.get("probes", []) if iface.get("probe_resp") else []))
    return Clone(iface["name"], iface["addr"], int(iface["port"]), iface["priv"],
                 int(iface["mtu"]) if iface.get("mtu") else None, opts, peers)


def take(clone, *, extras=(), dns: list[str], upstreams: list[str], admin: list[str],
         channel_port: int = 0, probe_addr: str = "", probe_port: int = 0, memory_mb: int = 0, store_size_mb: int = 0) -> str:
    """Клон из параметров (`clone_of`), veth, dnsmasq и юниты гостя — заданием core;
    `extras` — клоны дополнительных интерфейсов основы (окно переезда профилей),
    их конфиги core кладёт в хранилище сам. probe_addr — второй адрес клона (cidr)
    для ответчика кворума бота основы. memory_mb — потолок памяти юнита гостя
    (`guest_memory_mb`), store_size_mb — размер хранилища гостя (`store_mb`); 0 — умолчания скрипта."""
    if config.GUEST:
        raise ZoneError(GUEST_REFUSED)
    started = _call("зона", lambda: _zone().take(
        _nets(), clone, tuple(extras), tuple(dns), tuple(upstreams), tuple(admin),
        int(channel_port) or None, str(probe_addr) or None, int(probe_port) or None, int(memory_mb), int(store_size_mb)))
    return _job("зона", started, TAKE_TOTAL_S)


def serve(webhook_port: int) -> str:
    if config.GUEST:
        raise ZoneError(GUEST_REFUSED)
    return _script_result("serve", _call("зона", lambda: _zone().serve(_nets(), int(webhook_port) or None)))


def relay(to: str) -> str:
    if config.GUEST:
        raise ZoneError(GUEST_REFUSED)
    return _script_result("relay", _call("зона", lambda: _zone().relay(_nets(), to)))


def relay_flush() -> str:
    """Записи conntrack по портам клонов — прочь, когда DNAT хвоста уже в таблице
    хоста (иначе поток, пришедший между relay и перерисовкой, завёл бы запись без NAT)."""
    if config.GUEST:
        raise ZoneError(GUEST_REFUSED)
    return _script_result("relay-flush", _call("зона", lambda: _zone().relay_flush(_nets())))


def teardown() -> str:
    if config.GUEST:
        raise ZoneError(GUEST_REFUSED)
    return _script_result("teardown", _call("зона", lambda: _zone().teardown(_nets())))


def wipe() -> str:
    if config.GUEST:
        raise ZoneError(GUEST_REFUSED)
    return _script_result("wipe", _call("зона", lambda: _zone().wipe(_nets())))


def guest_mem(memory_mb: int) -> str:
    """Потолок памяти юнита гостя заново (`--guest-mem` у core), как при `take`."""
    if config.GUEST:
        raise ZoneError(GUEST_REFUSED)
    return _script_result("guest-mem", _call("юнит гостя", lambda: _zone().guest_mem(_nets(), int(memory_mb))))


def guest_unit_active() -> bool:
    """Юнит гостя жив; core не ответил — нет."""
    if config.GUEST:
        return False
    try:
        return bool(_call("юнит гостя", lambda: _zone().guest_active()))
    except ZoneError:
        return False


def guest_start() -> tuple[bool, str]:
    """Юнит гостя — запустить у core (сброс прежнего отказа и старт); (ok, причина)."""
    if config.GUEST:
        return False, GUEST_REFUSED
    try:
        _call("юнит гостя", lambda: _zone().guest_start())
    except ZoneError as e:
        return False, str(e)
    return True, ""


def guest_stop() -> tuple[bool, str]:
    if config.GUEST:
        return False, GUEST_REFUSED
    try:
        _call("юнит гостя", lambda: _zone().guest_stop())
    except ZoneError as e:
        return False, str(e)
    return True, ""


def read_json(path: Path) -> dict:
    return jsonfile.read_dict(path)


def write_private(path: Path, data: bytes | str, mode: int = 0o600) -> None:
    """Файл хранилища гостя: 0600 с первого байта, атомарно, с fsync (util/fsatomic)."""
    fsatomic.write_atomic(path, data, mode)


def write_private_with(path: Path, fill, mode: int = 0o600):
    """То же, что write_private, но содержимое пишет `fill(f)` — потоком (база из пакета
    или снимка распаковывается прямо в файл, без копии в памяти). Возвращает то, что
    вернул `fill`; сбой — временный файл прочь, прежний на месте; rep.bin и пакет
    переживают крах хоста (fsync файла и каталога)."""
    return fsatomic.write_stream(path, fill, mode)


def open_status_write(step: str, **fields) -> None:
    """Ход процесса открытия для бота резерва: шаг, время, причина отказа."""
    from awgbot.util import timeutil
    try:
        data = {"step": step, "at": timeutil.now_iso(), **{k: str(v) for k, v in fields.items()}}
        jsonfile.write(OPEN_STATUS, data, None)           # секретов нет — права прежнего файла (нового — 0644)
    except OSError:
        pass


def open_status() -> dict:
    return read_json(OPEN_STATUS)
