"""Общий каркас тестов.

ВАЖНО: конфтест грузится pytest'ом ДО тестовых модулей — здесь ставится шим
enum.StrEnum для Python < 3.11 (проект боево работает на 3.12, но CI/песочница
может быть на 3.10). Без шима `from enum import StrEnum` в awgbot.agent.enums упадёт
на импорте. Это тест-окруженческий костыль, не правка кода.
"""
import enum
import os
from pathlib import Path
import sys

# ── один экземпляр модуля ─────────────────────────────────────────────────────
# pytest грузит этот файл как «conftest», а тестовые модули берут из него
# помощников как `from tests.conftest import …` — без псевдонима Python
# выполнил бы файл второй раз: вторая копия conf процесса (_CONF_COPY), и
# settings смотрели бы в неё, а автоматические сторожа первой копии
# стерегли бы не ту папку (старт агента снимал ключи из общего app.yaml, и
# соседние тесты воркера падали — в зависимости от порядка).
if __name__ == "conftest":
    sys.modules.setdefault("tests.conftest", sys.modules[__name__])

# ── шим StrEnum (py3.10) — до любого импорта awgbot ──────────────────────────
if not hasattr(enum, "StrEnum"):
    class StrEnum(str, enum.Enum):          # noqa: D401 — минимальный эквивалент 3.11+
        def __str__(self) -> str:           # члены печатаются как их строковое значение
            return str(self.value)
    enum.StrEnum = StrEnum

# ── корень репо на sys.path (дублирует pytest pythonpath, для надёжности) ─────
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

# Временные каталоги тестов (tmp_path) — свои у каждого рабочего дерева. Без этого все деревья делят
# `pytest-of-<user>` в общем $TMPDIR, и выход точечного прогона в соседнем дереве (retention_count = 1 в
# pytest.ini) стирал каталоги упавших тестов только что кончившегося прогона этого — разбирать было нечего.
# Корень — не --basetemp: тот стирается целиком при старте, и два прогона одного дерева рвали бы друг
# другу каталоги; под PYTEST_DEBUG_TEMPROOT pytest ведёт прежние нумерованные pytest-N с блокировкой
# идущего прогона. Свой корень, заданный снаружи, и --basetemp (очередь полных прогонов) — главнее.
# Имя короткое: путь tmp_path длиннее на него, а unix-сокету тестов на macOS дано не больше 104 байт.
def _tree_temproot(root: str) -> str:
    import hashlib
    import tempfile
    tag = hashlib.sha256(os.path.realpath(root).encode()).hexdigest()[:10]
    return os.path.join(tempfile.gettempdir(), f"awgt-{tag}")


if not os.environ.get("PYTEST_DEBUG_TEMPROOT"):
    os.makedirs(_tree_temproot(_ROOT), mode=0o700, exist_ok=True)
    os.environ["PYTEST_DEBUG_TEMPROOT"] = _tree_temproot(_ROOT)

# Сеть закрыта — до любого импорта awgbot (модуль, взявший ссылку на
# socket.getaddrinfo при импорте, иначе держал бы настоящую): tests/netguard.py,
# проверка по тестам — автоматическая фикстура _no_network ниже.
from tests import netguard as _netguard             # noqa: E402
_netguard.install()

# Ключ подписи выпусков тестам не положен: сборка внутри теста идёт без подписи, а инструмент подписи
# без явного тестового семени (AWG_RELEASE_SEED) связку ключей сборщика не читает — отказывает.
os.environ["AWG_RELEASE_NO_KEYCHAIN"] = "1"
os.environ.setdefault("AWG_BUILD_UNSIGNED", "1")

# Секреты, которые config.validate() требует всегда (чтобы импорт config и часть
# тестов не спотыкались о них). Реальные значения тестам не нужны.
os.environ.setdefault("BOT_TOKEN", "12345:test-token")
os.environ.setdefault("ADMIN_ID", "1")

# Пояс «хоста» тестов — закреплён: в шаблоне conf/app.yaml ключа timezone нет,
# и без закрепления пояс бота был бы поясом машины разработки — эталоны с
# меткой «(UTC+5)» разъехались бы на машине в другом поясе. Пояс — тот, что
# стоит на живых хостах, чтобы эталоны показывали то, что увидит человек.
import time as _time                                # noqa: E402
os.environ["TZ"] = "Asia/Yekaterinburg"
_time.tzset()

import pytest  # noqa: E402

# settings читает conf/*.yaml в горячий кэш; мигрированные точки (лимиты, пауза,
# grace, тихие часы, пороги алертов) идут через settings.get, поэтому кэш нужен
# инициализировать теми же conf-файлами, что читает config.py — иначе get вернёт
# дефолты вместо репозиторных значений и часть тестов разъедется.
from awgbot.common import config as _config          # noqa: E402
from awgbot.common import settings as _settings       # noqa: E402

# КОПИЯ conf, а не сам каталог репозитория: settings.set_value пишет в файл, и
# тест, дошедший до записи (финал переезда переставляет основной интерфейс),
# молча правил бы conf/app.yaml в рабочем дереве. Один раз это уже случилось.
import pathlib                                      # noqa: E402
import shutil as _shutil                            # noqa: E402
SH = _shutil.which("dash") or "sh"                   # на шлюзе sh — dash: проверяем им, где он есть
import tempfile as _tempfile                        # noqa: E402
_CONF_COPY = pathlib.Path(_tempfile.mkdtemp(prefix="awg-bot-conf-"))
import atexit as _atexit                            # noqa: E402
_atexit.register(_shutil.rmtree, _CONF_COPY, True)  # иначе тысячи каталогов в $TMPDIR
for _f in pathlib.Path(_config.CONF_DIR).glob("*.yaml"):
    _shutil.copy2(_f, _CONF_COPY / _f.name)
_settings.init(_CONF_COPY)

# Состояние поколения AmneziaWG тоже пишется файлом рядом с conf — уводим его
# в ту же копию, чтобы прогон не оставлял awg.state в корне проекта.
from awgbot.infra import awglock as _awglock        # noqa: E402
_awglock.STATE_PATH = _CONF_COPY / "awg.state"

# Каталог conf рабочего дерева — запоминаем при загрузке conftest, до любых
# подмен config.CONF_DIR и перезагрузок модуля config в тестах.
_REPO_CONF = pathlib.Path(_config.CONF_DIR).resolve()
# строковые формы для сторожа: в teardown ФС не трогаем — тест мог подменить
# Path.stat/os.readlink, и его monkeypatch к этому моменту ещё не откатан
_REPO_CONF_NAMES = {os.path.abspath(str(_config.CONF_DIR)), str(_REPO_CONF)}

# ── ключи состояния: у каждого, что трогает продукт, есть владелец ───────────
# Шов состояния (agent/kernel/state.py) в строгом режиме отказывает на ключе без
# записи в реестре владения: весь набор — сторож «новый ключ записан у владельца».
# Допуск ниже — ключи, которые кладут САМИ ТЕСТЫ (произвольное имя, чтобы
# проверить хранилище, кэш, слияние), продукт их не знает. Перечень задаётся
# только здесь и только сужается: ключ продукта сюда не идёт — его место в
# awgbot/proto/owners.toml у того, кто его пишет.
from awgbot.agent.kernel import state as _kstate    # noqa: E402
TEST_STATE_KEYS: tuple[str, ...] = (
    # хранилище и транзакции: произвольный ключ ради самой записи
    "k", "missing", "probe_json", "probe_missing",              # integration/test_db.py
    "t_a", "t_b", "t_c", "t_d",                                 # integration/test_db_core_tx.py
    "x", "o2", "after",                                         # integration/test_tx_immediate.py
    "probe_k",                                                  # unit/test_state_writes.py
    "perf_probe",                                               # unit/test_perf_batch.py
    # реплика пакета: выдуманные ключи, которые ехать не должны
    "updates_seen", "restore_pending", "reserve_new_feature_4_1", "gw_join",
    "GW_BOT_TOKEN", "GW_BOT_TOKEN_2",                           # integration/test_rsvpkg_bot.py
    "gwcfg_mail_hint",                                          # unit/test_gw_cfg_decide.py: ключ, которого у решения нет
)
_kstate.set_strict(True, TEST_STATE_KEYS)

# событие не по каталогу — отказ на месте выпуска, а не запасной шаблон администратору
from awgbot.agent.kernel import events as _kevents  # noqa: E402
_kevents.strict_by_default(True)

# хранилище бота ставит себя в шов прежних слоёв при импорте (в бою — сборка процесса с ботом):
# тесты, которые зовут следы интерфейса через базу, не зависят от того, импортировал ли кто-то бота
import awgbot.bot.store  # noqa: E402,F401


@pytest.fixture(autouse=True)
def _no_real_env_file(monkeypatch):
    """Файл окружения установки тестам не положен: служба сводит его с идентичностью (номер
    администратора), и на машине, где он есть (стенд, хост разработки), тест переписал бы настоящий.
    Кому файл нужен — подставляет свой во временном каталоге."""
    from awgbot.common import config as _config
    monkeypatch.setattr(_config, "ENV_PATH", None)


@pytest.fixture(autouse=True)
def _admin_source_does_not_leak():
    """Поставщик номера администратора из идентичности — один на процесс (`config.admin_source_set`):
    тест, дошедший до старта службы, оставлял его соседям по воркеру, и следующий тест читал
    `config.ADMIN_ID` из чужой, уже закрытой базы — администратор переставал быть администратором.
    После теста поставщик — как до него."""
    from awgbot.common import config as _config
    before = _config._admin_source
    yield
    _config.admin_source_set(before)


@pytest.fixture(autouse=True)
def _state_keys_have_owners():
    """Отказ шва мог быть проглочен (`except Exception` в такте, в обработчике):
    тест прошёл бы, а ключ остался без владельца. Шов помнит отказы — после
    теста их быть не должно."""
    _kstate.refused.clear()
    yield
    left = sorted(set(_kstate.refused))
    _kstate.refused.clear()
    assert not left, (f"ключи состояния без владельца: {left} — запиши форму в awgbot/proto/owners.toml "
                      "у того, кто ключ пишет (ключ самого теста — в TEST_STATE_KEYS)")


def pytest_addoption(parser):
    """--update-screens: эталоны экранов (tests/screens/*.txt) перезаписываются
    снятым, а не сравниваются. Дифф эталона — в коммите, вычитка — по нему."""
    parser.addoption("--update-screens", action="store_true", default=False,
                     help="перезаписать эталоны экранов tests/screens/*.txt вместо сравнения")


def restore_settings() -> None:
    """Вернуть горячий кэш настроек во временную копию conf.

    Тест, который переключал settings.init на свой tmp, обязан звать это в
    finally/teardown — а НЕ settings.init(config.CONF_DIR): иначе следующий
    тест того же процесса, дошедший до set_value, перепишет conf/ репозитория.
    """
    _settings._on_change.clear()
    _settings.init(_CONF_COPY)


def _repo_conf_digest() -> dict[str, str]:
    import hashlib
    return {f.name: hashlib.sha256(f.read_bytes()).hexdigest()
            for f in sorted(_REPO_CONF.glob("*.yaml"))}


# ─────────────────────────────────────────────────────────────────────────────
# Интеграционные фикстуры: временная БД, фейковый awg-слой, Services
# ─────────────────────────────────────────────────────────────────────────────
@pytest.fixture()
def db(tmp_path):
    """Настоящая SQLite-БД во временном файле (со схемой и служебным пользователем)."""
    from awgbot.infra.db import Database
    database = Database(str(tmp_path / "bot.db"))
    database.init_schema()
    yield database
    database.close()


def pytest_configure(config):
    config.addinivalue_line("markers", "jrn_raw(reason): тест законно пишет мимо журнала данных резерва "
                                       "(сырое соединение, подмена файла базы) — сторож эквивалентности его не сверяет")
    config.addinivalue_line("markers", "real_dns: настоящее чтение записей util/dnsapi (тест сам подменяет сокет "
                                       "и резолвер) — без подставного «сеть недоступна» conftest")
    config.addinivalue_line("markers", "resolve_pool: настоящий потолок разрешения имён util/nets (пул потоков "
                                       "на тест) — без прямого вызова conftest")


def _script_tmp_roots() -> list[pathlib.Path]:
    """Куда кладёт временное mktemp без шаблона у скрипта без своего TMPDIR:
    на macOS — личный временный каталог пользователя (getconf, мимо TMPDIR);
    иначе — и TMPDIR процесса, и /tmp: скрипт, которому тест дал окружение без
    TMPDIR (`env={"PATH": …}`), кладёт tmp.* в /tmp, даже когда у pytest свой
    TMPDIR (на стенде — /var/tmp/awglab-tmp)."""
    import subprocess
    import sys
    if sys.platform == "darwin":
        try:
            out = subprocess.run(["getconf", "DARWIN_USER_TEMP_DIR"], capture_output=True, text=True,
                                 timeout=5).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return []
        return [pathlib.Path(out)] if out else []
    roots = [pathlib.Path(os.environ.get("TMPDIR") or "/tmp"), pathlib.Path("/tmp")]
    return list(dict.fromkeys(roots))


def _script_tmp_names(root: pathlib.Path | None) -> set[str]:
    try:
        return {p.name for p in root.glob("tmp.*")} if root else set()
    except OSError:
        return set()


def pytest_sessionstart(session):
    """Сторож мусора: что лежало в каталогах временного скриптов до прогона."""
    if hasattr(session.config, "workerinput"):          # воркер xdist — сторож у контроллера
        return
    session.config._awg_tmp_before = {root: _script_tmp_names(root) for root in _script_tmp_roots()}


def pytest_terminal_summary(terminalreporter, config):
    """Новые tmp.* в каталогах временного скриптов за прогон — строкой в итоге
    (не провалом: их мог оставить и параллельный прогон другого дерева).
    Скрипт под тестом без своего TMPDIR и mktemp из tests.conftest (tmp_env)
    кладёт временное туда, и всё, что он не убрал, копится между прогонами."""
    for root, before in (getattr(config, "_awg_tmp_before", None) or {}).items():
        new = sorted(_script_tmp_names(root) - before)
        if new:
            terminalreporter.write_line(
                f"сторож временного: за прогон в {root} появилось {len(new)} tmp.* "
                f"({', '.join(new[:5])}{'…' if len(new) > 5 else ''}) — скрипту под тестом нужен tmp_env")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    if call.when == "call":
        item._jrn_call_failed = outcome.get_result().failed     # сторожу эквивалентности: тело упало — не сверять


@pytest.fixture(autouse=True)
def _jrn_equivalence(request, tmp_path_factory):
    """Сторож эквивалентности журнала (tests/jrnequiv.py): при AWG_JRN_EQUIV=1
    на каждом интеграционном тесте с базой копия базы на начало теста, догнанная
    тем, что база получила за тест (события держателя; применённое, откаты хвоста
    и записи без события по устройству журнала — образами строк), должна дать те
    же решения, маски и данные хоста, что живая база. В обычном прогоне выключен;
    что режим жив, сторожит tests/unit/test_jrn_equiv_mode.py."""
    from tests import jrnequiv
    if (not jrnequiv.enabled() or "db" not in request.fixturenames
            or "integration" not in request.node.path.parts or request.node.get_closest_marker("jrn_raw")):
        yield
        return
    database = request.getfixturevalue("db")
    if not hasattr(database, "_connection"):            # «db» — параметр теста, а не база
        yield
        return
    # режим триггеров соединения базы — тот, что был при его открытии (гость или основа);
    # подмена config.GUEST посреди теста уже открытого соединения не меняет
    guest = bool(getattr(_config, "GUEST", False))
    copy = str(tmp_path_factory.mktemp("jrn-equiv") / "copy.db")
    jrnequiv.start(database, copy, guest)
    path = database.path
    try:
        yield
    finally:
        try:
            failed = getattr(request.node, "_jrn_call_failed", True)     # тело упало или не дошло — сверять нечего
            problems = [] if failed else jrnequiv.check(path, copy, guest)
        finally:
            jrnequiv.stop()
    if problems:
        pytest.fail(jrnequiv.FAIL_HEAD + " — следующий получил бы другую базу:\n  " + "\n  ".join(problems),
                    pytrace=False)


@pytest.fixture()
def fake_awg(monkeypatch):
    """Замена awg-слоя (exec) на in-memory фейк. Патчим модуль
    awgbot.infra.awg — тот же объект, что видит services. AwgError оставляем
    настоящим, чтобы `except awg.AwgError` в коде работал.

    Возвращает объект состояния: .blocked (set IP), .peers,
    .occupied (живые IP из «конфига»), .started_at.
    """
    import threading
    import types

    from awgbot.infra import awg
    from awgbot.domain import configgen

    state = types.SimpleNamespace(
        blocked=set(), peers={}, occupied=set(),
        started_at="2026-01-01T00:00:00+03:00",
        _n=0, privpub={},
        fw_admin_ips=None,          # с какими адресами админа модуль файервола сверял таблицу (None — не звал)
        fw_applied=0,               # сколько раз ставили принятую таблицу (agent/firewall/_put.put)
        fw_calls=0,
        fw_transit=None,            # линки транзита, с которыми звали сверку таблицы
    )
    server_params = {
        "obfuscation": {k: str(i) for i, k in enumerate(configgen._OBF_ORDER)},
        "listen_port": 43125, "server_pubkey": "SRVPUB==", "psk": "PSK==",
    }

    def gen_keypair():
        state._n += 1
        priv, pub = f"priv{state._n}", f"pub{state._n}"
        state.privpub[priv] = pub
        return priv, pub

    def _set(name, fn):
        monkeypatch.setattr(awg, name, fn, raising=False)

    monkeypatch.setattr(awg, "mutation_lock", threading.Lock(), raising=False)
    _set("read_occupied_ips", lambda iface=None: set(state.occupied))
    _set("gen_keypair", gen_keypair)
    _set("pubkey_of", lambda priv: state.privpub.get(priv, f"derived-{priv}"))
    _set("read_server_params", lambda force=False, iface=None: {
        **server_params, "obfuscation": dict(server_params["obfuscation"])})
    _set("add_peer", lambda pub, psk, ip, iface=None: state.peers.__setitem__(pub, (psk, ip)))
    _set("remove_peer", lambda pub, iface=None: state.peers.pop(pub, None))
    _set("block_ip", lambda addr: state.blocked.add(addr))
    _set("unblock_ip", lambda addr: state.blocked.discard(addr))
    _set("is_blocked", lambda addr: addr in state.blocked)
    _set("service_started_at", lambda: state.started_at)
    # «сервер лежит» тесты изображают подменой services.server_ok — свой рычаг
    # здесь не нужен
    _set("awg_responding", lambda: True)
    _set("remove_legacy_ssh_gate", lambda: False)
    # файервол: таблицу ведёт модуль агента; в тестах фильтр «включён», а сверка
    # записывает, с какими адресами админа её звали
    from awgbot.agent.firewall import _put
    from awgbot.agent.firewall.ops import Firewall
    from awgbot.infra import nftguard

    def _fw_sync(self):
        state.fw_admin_ips = sorted(self.p.sources.admin_addrs())
        state.fw_transit = list(self.p.sources.transit_links())    # линки слотов с VPN-транзитом
        state.fw_calls += 1
        return "ok"
    _fw_sync.__annotations__ = dict(Firewall.sync.__annotations__)   # подпись — по договору: её сверяет сборка исполнителя
    _fw_sync.__globals__.setdefault("Synced", __import__("awgbot.agent.firewall.model", fromlist=["Synced"]).Synced)
    monkeypatch.setattr(nftguard, "enabled", lambda: True)
    monkeypatch.setattr(Firewall, "sync", _fw_sync)
    monkeypatch.setattr(nftguard, "wan_ifaces", lambda: [])          # маршруты хоста тесту не нужны
    # постановка принятой таблицы целиком (включение фильтра, порт линка слота): сама
    # таблица уходит в core (в тестах — `LocalCore` над подставным хостом, ядро —
    # `core_inproc.guard`)
    real_put = _put.put

    def _fw_put(fw, spec):
        state.fw_applied += 1
        return real_put(fw, spec)
    monkeypatch.setattr(_put, "put", _fw_put)
    return state


@pytest.fixture()
def fake_routing(monkeypatch, tmp_path):
    """Замена слоя условной маршрутизации (таблица транзита, ip, dnsmasq) на фейк.

    Возвращает состояние: .sets {имя: [члены]} (общие `vpn_base` и `rt_src`,
    свои `vpn_u<N>`/`rt_src_u<N>` — у профиля с личным списком), .chain
    (пары правил маркировки (набор устройств, набор назначений) по порядку;
    None — правила ещё не ставились), .conf (текст dnsmasq), .conf_writes,
    .marking, .probe (вердикт зонда живости: 'ok' | 'path' | 'down').
    Имена наборов (`base_set`, `src_all`, `user_set`, `src_set`, `set_ref`) —
    настоящие.
    RoutingError оставляем настоящим — код его ловит.
    """
    import threading
    import types

    from awgbot.infra import routing
    from awgbot.common import config as _config

    # Кэш базового списка — имя ровно то, которое читает код (_routing_cache).
    # Раньше здесь лежали routing-subnets.lst и routing-domains.lst от двух
    # упразднённых источников: файлы никто не читал, и все тесты про
    # маршрутизацию молча шли с пустым базовым списком.
    _cache = tmp_path / "routing-cache"
    _cache.mkdir()
    (_cache / "routing-tun_domains.lst").write_text("gosuslugi.ru\n", encoding="utf-8")
    monkeypatch.setattr(_config, "DATA_DIR", _cache)

    state = types.SimpleNamespace(
        sets={}, chain=None, conf=None, conf_writes=0,
        marking=None, probe="ok", enabled=True,
        dns={},                       # домен → IPv4, что ответит dnsmasq бота на досев
        asked=[],                     # досев: (адрес dnsmasq, домен, таймаут) по порядку
        # Счётчики пира линка. По умолчанию мир такой: пользователи через линк
        # ходят (tx растёт), обратно не приходит ничего (rx стоит) — то есть
        # спрос есть, улик прохождения нет, и вердикт активного слота решает
        # зонд, как во всех тестах автомата. Тесты про простой ставят шаги
        # сами.
        link_rx=0, link_tx=0, link_rx_step=0, link_tx_step=1 << 20,
        lanmap=None, lanmap_applies=[],   # таблица адресов в туннеле: текст в «ядре», история применений
    )

    def replace_members(name, kind, members, current=None):
        state.sets[name] = list(members)

    def ask_dnsmasq(server, domain, timeout):
        # Досев: бот спрашивает dnsmasq, а адреса в набор кладёт dnsmasq по своей
        # строке nftset= из записанного конфига (самая длинная подходящая —
        # домен и его поддомены), как от запроса устройства; бот набор не трогает.
        # Ссылка на набор — «4#inet#awg_bot_route#имя»; ссылка на чужую таблицу
        # в наш набор не пишет
        state.asked.append((server, domain, timeout))
        ips = list(state.dns.get(domain, []))
        best, sets_ = -1, []
        for line in (state.conf or "").splitlines():
            if not line.startswith("nftset=/"):
                continue
            *doms, refs = line[len("nftset=/"):].split("/")
            for d in doms:
                if (domain == d or domain.endswith("." + d)) and len(d) > best:
                    best = len(d)
                    sets_ = [r.split("#")[3] for r in refs.split(",")
                             if r.split("#")[:3] == ["4", "inet", "awg_bot_route"]]
        for name in sets_:
            have = state.sets.setdefault(name, [])
            have.extend(ip for ip in ips if ip not in have)
        return bool(ips)

    def ensure_set(name, kind, exists=False):
        # создать, не трогая содержимое — так бот обращается с доменными
        # наборами, которые наполняет не он
        state.sets.setdefault(name, [])

    def write_conf(text, path=None):
        changed = text != state.conf
        state.conf = text
        if changed:
            state.conf_writes += 1
        return changed

    def _set(name, fn):
        # подмена — на ту часть пакета, где имя определено: соседи зовут его
        # через объект модуля, и пакетный routing.X читает оттуда же
        part = next((m for m in routing._PARTS if name in vars(m)), routing.base)
        monkeypatch.setattr(part, name, fn, raising=False)

    # Горячий выключатель функции (settings) и работоспособность инфраструктуры
    # (self_check) — разные слои, но в тестах ими удобно управлять одним флагом:
    # state.enabled=False означает «функции нет», откуда бы это ни следовало.
    from awgbot.common import settings as _settings
    _orig_get_bool = _settings.get_bool

    def _get_bool(key, default=None):
        if key == "app.routing.enabled":
            return state.enabled
        return _orig_get_bool(key, default)

    monkeypatch.setattr(_settings, "get_bool", _get_bool)

    monkeypatch.setattr(routing.base, "mutation_lock", threading.RLock(), raising=False)
    _set("self_check", lambda force=False: (state.enabled, "ок" if state.enabled else "выключена"))
    _set("available", lambda: state.enabled)
    _set("replace_members", replace_members)
    _set("ensure_set", ensure_set)
    _set("invalidate_self_check", lambda: None)
    _set("ask_dnsmasq", ask_dnsmasq)
    # Сигнатуры двойников повторяют настоящие ВКЛЮЧАЯ iface: интерфейсов на
    # время переезда два, и двойник без этого параметра молча разошёлся бы с
    # боевым кодом ровно на той правке, ради которой параметр и появился.
    # контракт настоящей: (тело, ошибка) — ровно одно из двух непусто; умолчание
    # таймаута — как у настоящей (10 с), больше — провал теста (правило «наружу
    # ≤ 10 с»): pytest.fail — BaseException, широкий except вызывающего его не глотает
    def _fetch(url, timeout=10):
        if timeout > 10:
            pytest.fail(f"routing.fetch({url!r}) с таймаутом {timeout} с — больше 10 с", pytrace=False)
        return None, "заглушка: источник не настроен", 0
    _set("fetch", _fetch)
    _set("destroy_set", lambda name: state.sets.pop(name, None))
    _set("list_sets", lambda: sorted(state.sets))
    _set("snapshot_sets", lambda only=None: {k: set(v) for k, v in state.sets.items()})
    # Сигнатура ровно как у настоящей: был период двух моделей, и заглушка
    # принимала лишний mark_in_set. Лишний параметр в двойнике опаснее, чем
    # кажется, — он делает зелёным вызов, который в бою упал бы на TypeError.
    # Правила — пары наборов по порядку, как их получит core.
    _set("rebuild_chain", lambda pairs: setattr(state, "chain", [(str(s), str(d)) for s, d in pairs]))
    _set("ensure_route", lambda iface="": None)
    _set("set_marking_enabled", lambda on: setattr(state, "marking", on))
    _set("probe_gateway", lambda target, *a, **k: state.probe)
    _set("ensure_policy", lambda active_iface="", slots=(): None)
    _set("switch_active", lambda iface: None)
    _set("ping_peer", lambda iface="", **k: None)          # пинг до шлюза по линку
    _set("ensure_slot_policy", lambda slot_id, iface, via="": None)
    _set("link_handshake_age", lambda iface="": 30)      # линк жив; тесты про отвал переопределяют

    def link_peer_state(iface=""):
        # Возраст берём ЧЕРЕЗ модуль: тесты про отвал линка переопределяют
        # link_handshake_age, и снимок обязан следовать за ними, а не
        # застывать на значении, снятом при сборке фикстуры.
        state.link_rx += state.link_rx_step
        state.link_tx += state.link_tx_step
        return {"age": routing.link_handshake_age(iface),
                "rx": state.link_rx, "tx": state.link_tx}

    _set("link_peer_state", link_peer_state)
    _set("drop_slot_policy", lambda slot_id, iface="": None)
    _set("ensure_mss_clamp", lambda iface="": None)
    # таблица адресов в туннеле (inet awg_lan_map): текст последней постановки
    # (рендер — тот же, что у core); None — таблицы в «ядре» нет. `put` — как у
    # исполнителя: тот же текст — ничего, новый — постановка, пустой — снятие
    def lanmap_put(entries, space, prefixes):
        text = routing.lanmap.render(entries, space, prefixes)
        if text == (state.lanmap or ""):
            return False
        state.lanmap = text or None
        if text:
            state.lanmap_applies.append(text)
        return True
    monkeypatch.setattr(routing.lanmap, "put", lanmap_put)
    monkeypatch.setattr(routing.lanmap, "present", lambda: state.lanmap is not None)
    _set("link_peer_endpoint", lambda iface="": None)    # внешний IP шлюза из эндпоинта пира
    _set("hook_present", lambda: bool(state.marking))
    _set("write_dnsmasq_conf", write_conf)

    def put_lists(lists):
        # конфиг резолвера — тем же сборщиком, что у core: тесты сверяют его текст
        from awgbot.core.route import lists as core_lists
        from awgbot.core.route.model import DomainList
        return write_conf(core_lists.render(core_lists.body_of(
            [DomainList(name, tuple(domains)) for name, domains in lists])))

    _set("put_domain_lists", put_lists)
    return state


@pytest.fixture()
def services(db, fake_awg, fake_routing):
    """Services поверх временной БД и фейковых awg/routing."""
    from awgbot.domain.services import Services
    return Services(db)


# ─────────────────────────────────────────────────────────────────────────────
# Харнесс хендлеров: фейковые aiogram Bot / Message / CallbackQuery / FSMContext.
# Тестируем тела хендлеров прямым вызовом (роутинг/фильтры покрыты smoke, гвард —
# отдельными тестами middleware). Все исходящие вызовы записываются в bot.records.
# ─────────────────────────────────────────────────────────────────────────────
import itertools as _itertools

_msg_ids = _itertools.count(1000)


class FakeUser:
    def __init__(self, uid, username=None, first_name="U"):
        self.id = uid
        self.username = username
        self.first_name = first_name
        self.full_name = first_name
        self.is_bot = False


class FakeChat:
    def __init__(self, cid, ctype="private"):
        self.id = cid
        self.type = ctype


class FakeBot:
    """Записывает исходящие вызовы. records — список кортежей ('вид', ...)."""
    def __init__(self):
        self.records = []

    async def send_message(self, chat_id, text, reply_markup=None, **kw):
        self.records.append(("send_message", chat_id, text))
        return FakeMessage(text=text, chat_id=chat_id, bot=self)

    async def edit_message_reply_markup(self, chat_id=None, message_id=None, reply_markup=None, **kw):
        self.records.append(("edit_markup", chat_id, message_id))

    async def edit_message_text(self, text, chat_id=None, message_id=None, **kw):
        self.records.append(("edit_message_text", chat_id, text))

    async def send_photo(self, chat_id, photo, caption=None, reply_markup=None, **kw):
        self.records.append(("send_photo", chat_id, caption, photo))
        return FakeMessage(caption=caption, chat_id=chat_id, bot=self, photo=[photo])

    async def send_media_group(self, chat_id, media, **kw):
        self.records.append(("send_media_group", chat_id, media))
        return [FakeMessage(chat_id=chat_id, bot=self) for _ in media]

    async def delete_message(self, chat_id, message_id, **kw):
        self.records.append(("delete_message", chat_id, message_id))

    async def delete_messages(self, chat_id, message_ids, **kw):
        # пакетное удаление — для тестов раскладываем в те же записи, что и поштучное
        self.records.append(("delete_messages", chat_id, list(message_ids)))
        for mid in message_ids:
            self.records.append(("delete_message", chat_id, mid))

    async def me(self):
        import types as _t
        return _t.SimpleNamespace(username="test_bot", id=999, is_bot=True, first_name="Bot")


class FakeMessage:
    def __init__(self, text=None, chat_id=1, user_id=1, bot=None, caption=None,
                 username=None, message_id=None, photo=None, html_text=None):
        self.text = text
        self.caption = caption
        # html_text — то, что отдаёт aiogram, собрав entities обратно в HTML.
        # КАК У НАСТОЯЩЕГО Message: text or caption (у aiogram это одно поле на
        # оба случая, а html_caption не существует ВОВСЕ — фейк, у которого он
        # был, прятал AttributeError боевого кода). Тесты про разметку передают
        # html_text явно.
        self.html_text = html_text if html_text is not None else (text if text is not None else caption)
        self.photo = photo       # None или список PhotoSize (в фейке — маркер truthy)
        self.message_id = message_id if message_id is not None else next(_msg_ids)
        self.chat = FakeChat(chat_id)
        self.from_user = FakeUser(user_id, username=username)
        self.bot = bot
        self.sent = []           # что этот объект «ответил»
        self.deleted = False     # убрали ли сообщение из чата (секреты)

    async def answer(self, text, reply_markup=None, **kw):
        self.sent.append(("answer", text, reply_markup))
        if self.bot:
            self.bot.records.append(("answer", self.chat.id, text))
        return FakeMessage(text=text, chat_id=self.chat.id, user_id=self.from_user.id, bot=self.bot)

    async def answer_photo(self, photo, caption=None, reply_markup=None, **kw):
        self.sent.append(("photo", caption, reply_markup))
        if self.bot:
            self.bot.records.append(("photo", self.chat.id, caption))
        return FakeMessage(caption=caption, chat_id=self.chat.id, user_id=self.from_user.id,
                           bot=self.bot, photo=["fake"])

    async def edit_media(self, media, reply_markup=None, **kw):
        self.sent.append(("edit_media", getattr(media, "caption", None), reply_markup))
        if self.bot:
            self.bot.records.append(("edit_media", self.chat.id))
        self.photo = ["fake"]
        return self

    async def answer_document(self, document, caption=None, **kw):
        self.sent.append(("document", caption, None))
        if self.bot:
            self.bot.records.append(("document", self.chat.id, caption))
        return FakeMessage(chat_id=self.chat.id, bot=self.bot)

    async def answer_animation(self, animation, caption=None, **kw):
        self.sent.append(("animation", caption, None))
        if self.bot:
            self.bot.records.append(("animation", self.chat.id, caption))
        return FakeMessage(chat_id=self.chat.id, bot=self.bot)

    async def edit_text(self, text, reply_markup=None, **kw):
        self.sent.append(("edit_text", text, reply_markup))
        if self.bot:
            self.bot.records.append(("edit_text", self.chat.id, text))
        return self

    async def edit_reply_markup(self, reply_markup=None, **kw):
        if self.bot:
            self.bot.records.append(("edit_reply_markup", self.chat.id))
        return self

    async def delete(self):
        self.deleted = True
        if self.bot:
            self.bot.records.append(("delete", self.chat.id))


class FakeCallback:
    def __init__(self, data="", message=None, user_id=1, bot=None):
        self.data = data
        self.message = message
        self.from_user = FakeUser(user_id)
        self.bot = bot
        self.answers = []        # (text, show_alert)

    async def answer(self, text=None, show_alert=False, **kw):
        self.answers.append((text, show_alert))


class FakeState:
    """Минимальный FSMContext: тестируемым хендлерам достаточно этих методов."""
    def __init__(self):
        self._data = {}
        self._state = None

    async def clear(self):
        self._data = {}
        self._state = None

    async def set_state(self, state=None, **k):
        self._state = getattr(state, "state", state)    # State → "Group:name"

    async def get_state(self):
        return self._state

    async def update_data(self, **kw):
        self._data.update(kw)

    async def get_data(self):
        return dict(self._data)

    async def set_data(self, data):
        self._data = dict(data)


def last_screen(nav: "FakeMessage") -> tuple[str, list[str]]:
    """Последний экран, нарисованный поверх nav (edit_text): текст и подписи
    кнопок. Для e2e-тестов «что показали», а не «показали ли что-то»."""
    shown = [s for s in nav.sent if s[0] == "edit_text"]
    assert shown, "экран не отрисован (edit_text не было)"
    _, text, markup = shown[-1]
    labels = [b.text for row in markup.inline_keyboard for b in row] if markup else []
    return text or "", labels


@pytest.fixture()
def fake_bot():
    return FakeBot()


@pytest.fixture()
def make_active_client(services):
    """Фабрика: создать пользователя и сразу активировать инвайт. Возвращает Client."""
    def _make(name="Клиент", tg_id=1000, period_kind="year", device_limit=3,
              traffic_limit=0):
        created = services.create_client(name, device_limit, period_kind, traffic_limit)
        res = services.activate_client(created.invite_code, tg_id)
        assert res.ok, res.reason
        return res.client
    return _make


# ── переезд профилей: второй интерфейс настроен и отвечает ───────────────────
from awgbot.infra import awg as _awg               # noqa: E402


@pytest.fixture()
def mig(monkeypatch, services, fake_awg):
    """Переезд настроен, второй интерфейс отвечает. Возвращает состояние фейка:
    .peers_by_iface — что реально ушло на сервер."""
    import types
    monkeypatch.setattr(_config, "AWG_INTERFACE", "awg0")
    monkeypatch.setattr(_config, "MIGRATION_INTERFACE", "awg1")
    monkeypatch.setattr(_config, "MIGRATION_SUBNET_PREFIX", "10.9.1")

    state = types.SimpleNamespace(peers_by_iface={}, removed=[], blocked=set())

    def add_peer(pub, psk, ip, iface=None):
        state.peers_by_iface.setdefault(_awg.iface_of(iface), {})[pub] = ip

    def remove_peer(pub, iface=None):
        state.removed.append((pub, _awg.iface_of(iface)))
        state.peers_by_iface.get(_awg.iface_of(iface), {}).pop(pub, None)

    monkeypatch.setattr(_awg, "add_peer", add_peer)
    monkeypatch.setattr(_awg, "remove_peer", remove_peer)
    monkeypatch.setattr(_awg, "read_occupied_ips", lambda iface=None: set())
    monkeypatch.setattr(_awg, "block_ip", lambda ip: state.blocked.add(ip))
    monkeypatch.setattr(_awg, "unblock_ip", lambda ip: state.blocked.discard(ip))
    return state


# Первый autouse файла — раньше monkeypatch (его берут autouse ниже), значит
# и откат после него: в teardown чужие подмены open/stat уже сняты.
@pytest.fixture(autouse=True)
def _shared_conf_back_after_the_test():
    """Копия conf — одна на процесс: тест, дошедший до settings.set_value
    (финал переезда переписывает network.subnet_cidr на подсеть второго
    интерфейса), оставлял её соседям по воркеру. Под xdist сосед — любой: у
    агента в тесте канала документ вёз «чужую» подсеть пользователей и
    перезапускал обвязку. После теста файлы копии — как до него."""
    def snap() -> dict[str, bytes]:
        out = {}
        for name in sorted(os.listdir(_CONF_COPY)):
            if name.endswith(".yaml"):
                fd = os.open(os.path.join(_CONF_COPY, name), os.O_RDONLY)
                try:
                    out[name] = b"".join(iter(lambda: os.read(fd, 1 << 16), b""))
                finally:
                    os.close(fd)
        return out
    before = snap()
    yield
    # Тест переключил кэш на свой conf (tmp) и не вернул — следующий тест
    # воркера писал бы settings.set_value туда, мимо отката ниже, и значение
    # доживало бы до соседей. Этот autouse снимается последним — после
    # собственных фикстур теста, так что их возврат уже прошёл.
    cur = _settings._conf_dir
    if cur is not None and os.path.abspath(str(cur)) != os.path.abspath(str(_CONF_COPY)):
        restore_settings()
    try:
        after = snap()
    except OSError:
        return
    if after == before:
        return
    for name, raw in before.items():
        if after.get(name) != raw:
            (_CONF_COPY / name).write_bytes(raw)
    if _settings._conf_dir is not None and os.path.abspath(str(_settings._conf_dir)) == str(_CONF_COPY):
        restore_settings()


# ── Telegram в тестах закрыт ─────────────────────────────────────────────────
# Настоящий aiogram.Bot в коде создаётся не только на старте: ввод токена бота
# шлюза сразу спрашивает у Telegram getMe (runtime/gwbotme). Тест, дошедший до
# такого места, без этой заглушки уходил бы в api.telegram.org — медленно,
# зависимо от сети и с токеноподобной строкой наружу. Любой запрос настоящей
# сессии падает сетевой ошибкой: для кода это «Telegram не ответил», и путь
# отказа у всех таких мест обязан это переживать.
@pytest.fixture(autouse=True)
def _argon2_is_cheap_in_tests(monkeypatch):
    """argon2id MODERATE — ~256 МБ и сотни мс на каждую фразу: в прогоне это
    гигабайты памяти на десяти воркерах и самые долгие тесты. В тестах — MIN;
    боевые константы проверяет tests/unit/test_secrets_params.py по исходнику."""
    from nacl import pwhash
    from awgbot.util import secrets_util as _su
    monkeypatch.setattr(_su, "_OPS", pwhash.argon2id.OPSLIMIT_MIN)
    monkeypatch.setattr(_su, "_MEM", pwhash.argon2id.MEMLIMIT_MIN)


@pytest.fixture(autouse=True)
def _reserve_zone_has_everything(monkeypatch):
    """Чего не хватает гостевой зоне (reserve/compat.zone_why) — по плану
    настоящего скрипта зоны машины прогона: на машине без dnsmasq (и без
    пространств имён) направление «ко мне» закрылось бы в каждом тесте пары.
    Здесь зоне всего хватает — и памяти тоже (машина прогона не обязана держать
    гостевой экземпляр); причины проверяет tests/unit/test_reserve_zone_why.py
    настоящей функцией (её ссылка взята при импорте, до подмены)."""
    from awgbot.domain.services.reserve import compat as _compat
    monkeypatch.setattr(_compat, "zone_why", lambda db_bytes=0: "")
    monkeypatch.setattr(_compat, "mem_available_mb", lambda: None)


@pytest.fixture(autouse=True)
def _reserve_zone_tools_present(monkeypatch):
    """Пакеты гостевой зоны (dnsmasq, conntrack) — по плану настоящего скрипта
    зоны машины прогона: на машине без dnsmasq каждое включение готовности и
    каждое сопряжение в тестах запускало бы фоновую установку. Здесь пакеты
    на месте, а apt-get не запускается никогда — ни настоящий, ни по ошибке
    теста. Установку проверяют tests/unit/test_rsvzone_install_tools.py и
    tests/integration/test_reserve_zone_tools.py настоящими функциями (их
    ссылки взяты при импорте, до подмены)."""
    from awgbot.domain.services.reserve import invite as _invite
    from awgbot.infra import rsvzone as _rz
    monkeypatch.setattr(_invite.ReserveInviteMixin, "reserve_tools_missing", lambda self: [])

    def _no_apt(names, timeout=900):
        raise _rz.ZoneError("в тестах apt-get не запускается")
    monkeypatch.setattr(_rz, "install_tools", _no_apt)


@pytest.fixture(autouse=True)
def _telegram_reachable_without_network(monkeypatch):
    """Здоровье основы (reserve/outbound.reserve_healthy) спрашивает TCP до
    api.telegram.org:443 — в прогоне сети нет и ходить в неё нельзя: Telegram
    «достижим». Саму пробу проверяет tests/integration/test_reserve_fsm_review.py
    подменой сокета (ссылка на метод взята при импорте, до подмены)."""
    from awgbot.domain.services.reserve import outbound as _out
    monkeypatch.setattr(_out.ReserveOutboundMixin, "_tg_reachable", lambda self: True)


@pytest.fixture(autouse=True)
def _reserve_zone_paths_in_tmp(tmp_path_factory, monkeypatch):
    """Пути гостевой зоны резерва (infra/rsvzone) — во временном каталоге
    каждого теста. На хосте, где зона жила (стенд гоняет сценарии зоны перед
    набором, s01 кончается фазой relay), настоящий /run/awg-bot/rsv/state.json
    иначе попадал в файервол хоста (collect.guest_zone → правила пересылки
    хвоста в чужом тесте), а open.status, rep.bin и хранилище гостя читались и
    писались мимо теста. `state()` берёт путь умолчанием аргумента — его
    подменяем отдельно."""
    from awgbot.infra import rsvzone as _rz
    root = tmp_path_factory.mktemp("rsvzone")
    run, var, st = root / "run", root / "var", root / "state"
    for name, val in (("RUN_DIR", run), ("VAR_DIR", var), ("STATE_DIR", st), ("STATE_PATH", st / "state.json"),
                      ("GUEST_SOCK", st / "guest.sock"), ("OPEN_STATUS", st / "open.status"),
                      ("REP_PATH", var / "rep.bin"), ("K_FILE", run / "k"), ("WEBHOOK_FILE", run / "webhook.json"),
                      ("TG_POOL_FILE", run / "tg_pool.json"), ("TG_TAKE_FILE", run / "tg_take"),
                      ("HOOK_FOREIGN_FILE", run / "hook_foreign"), ("HOOK_SET_FILE", run / "hook_set")):
        monkeypatch.setattr(_rz, name, val)
    monkeypatch.setattr(_rz.state, "__defaults__", (st / "state.json",))
    # потолок памяти гостя перед его стартом (`guest_fit`) — перемонтирование хранилища и правка
    # юнита скриптом зоны: под root на стенде настоящий юнит гостя переписывался бы из чужого
    # теста; сам механизм проверяют тесты с подставным скриптом (host в test_reserve_hosting)
    monkeypatch.setattr(_rz, "guest_fit", lambda extra=0: 0)
    # файл гостю при живом госте кладёт служба хоста (`zone.guest_put`) по своим путям зоны, а не по
    # путям этого теста: здесь — тем же именем и с теми же правами в каталог теста. Саму операцию и
    # дорогу до неё проверяют свои тесты (test_guest_nonroot_core, test_guest_nonroot_put)
    from awgbot.core.zone.ops import GUEST_FILES as _gf
    from awgbot.util import fsatomic as _fa

    def _guest_put(name, data):
        where = {"rep.bin": _rz.REP_PATH, "tg_pool.json": _rz.TG_POOL_FILE, "tg_take": _rz.TG_TAKE_FILE}[name]
        _fa.write_atomic(where, data, _gf[name][2])
    monkeypatch.setattr(_rz, "guest_put", _guest_put)
    # стороны линков шлюзов основы (rsvzone.links_dir) — по DATA_DIR в момент вызова;
    # тест, не подменивший DATA_DIR, писал их в data/ рабочего дерева, и соседний тест
    # файервола видел чужие порты во входе хоста
    monkeypatch.setenv("RSV_LINKS_DIR", str(root / "links"))


@pytest.fixture(autouse=True)
def _fresh_join_presses():
    """Память «уже нажато» кнопок подключения шлюза — модульная: у каждого
    теста своя (FakeMessage повторяет номера сообщений)."""
    from awgbot.bot.handlers.settings import gwmark
    gwmark._PRESSED.clear()
    yield
    gwmark._PRESSED.clear()


@pytest.fixture(autouse=True)
def _broadcast_cooldown_off_the_boot_clock(monkeypatch):
    """Анти-дабл-тап рассылки (broadcast/send.py) сравнивает time.monotonic() с
    отметкой прошлой отправки, а без отметки — с нулём: на машине, загруженной
    меньше 30 с назад (холодная ВМ стенда), первая же рассылка теста отвечала
    «Только что уже отправляли». Часы кулдауна — настоящие со сдвигом на сутки:
    итог не зависит от uptime, двойное нажатие внутри теста по-прежнему
    отсекается. Память отправок — своя у каждого теста (под xdist сосед по
    процессу с тем же набором адресатов иначе попадал в кулдаун)."""
    import time as _time
    import types
    from awgbot.bot.handlers.admin.broadcast import send, targets
    real = _time.monotonic
    monkeypatch.setattr(send, "time", types.SimpleNamespace(monotonic=lambda: real() + 86400.0))
    targets._last_broadcast_at.clear()
    yield
    targets._last_broadcast_at.clear()


@pytest.fixture(autouse=True)
def _no_channel_listener_from_a_neighbour(monkeypatch):
    """Слушатель канала процесса (linkserver._server) — модульный: такт живости
    и join_job заводят его на сервисах своего теста, и он переживал тест.
    Сосед по процессу (под xdist — любой) звал join_close через него — на
    чужих сервисах с настоящим скриптом линка: на Linux «--rollback не
    отработал» вместо «подключение отменено». У каждого теста — свой (никакого)."""
    from awgbot.runtime import linkserver
    monkeypatch.setattr(linkserver, "_server", None)


@pytest.fixture(autouse=True)
def _fresh_pair_outbox(monkeypatch):
    """Очередь неушедших слов канала пары (pairlink._outbox) — модульная: слово,
    не ушедшее в одном тесте, ушло бы первой сессией соседа. У каждого теста — своя."""
    from awgbot.runtime import pairlink
    monkeypatch.setattr(pairlink, "_outbox", {})


@pytest.fixture(autouse=True)
def _routing_package_not_shadowed():
    """Сторож: тест не оставил в пакете awgbot.infra.routing имени его части.

    Пакет отдаёт имена частей через __getattr__ (подмена на части видна через
    routing.X). monkeypatch.setattr(routing, "X", …) на самом пакете при
    откате кладёт в пакет прежнее значение навсегда — и это значение могло
    быть подменой fake_routing: соседи по процессу (под xdist — любые)
    получают заглушку вместо настоящей функции. Виновника роняем, имя убираем."""
    from awgbot.infra import routing
    before = set(vars(routing))
    yield
    stray = [n for n in set(vars(routing)) - before if any(n in vars(p) for p in routing._PARTS)]
    for n in stray:
        delattr(routing, n)
    if stray:
        pytest.fail(f"тест подменил {stray} на пакете awgbot.infra.routing — подменяй на части, где имя определено")


@pytest.fixture(autouse=True)
def _settings_never_on_repo_conf():
    """Сторож: после теста кэш настроек не смотрит в conf/ рабочего дерева.

    Иначе следующий тест процесса (под xdist — любой), пишущий настройку,
    молча правит conf/app.yaml репозитория. Виновника роняем сразу и
    возвращаем кэш в копию, чтобы не заразить соседей.
    """
    yield
    cur = _settings._conf_dir
    if cur is not None and os.path.abspath(str(cur)) in _REPO_CONF_NAMES:
        restore_settings()
        pytest.fail("тест оставил settings на conf/ репозитория — "
                    "возвращай кэш через tests.conftest.restore_settings()")


@pytest.fixture(autouse=True)
def _backup_dir_is_temporary(monkeypatch, tmp_path_factory):
    """Каталог копий — временный: старт агента (run_gateway) стирает в нём
    файлы копий прежних версий, а по умолчанию это data/backups рабочего дерева."""
    monkeypatch.setattr(_config, "BACKUP_DIR", tmp_path_factory.mktemp("backups"))


@pytest.fixture(autouse=True)
def _shared_conf_keeps_the_server_template():
    """Старт агента (run_gateway) снимает из conf ключи расписания копий —
    в прогоне это общая копия conf процесса: соседние тесты сервера читают
    её дальше. Снял — копия app.yaml возвращается из рабочего дерева."""
    yield
    app = _CONF_COPY / "app.yaml"
    try:
        lost = "backup_day" not in app.read_text(encoding="utf-8")
    except OSError:
        return
    if lost:
        _shutil.copy2(_REPO_CONF / "app.yaml", app)
        if _settings._conf_dir is not None and os.path.abspath(str(_settings._conf_dir)) == str(_CONF_COPY):
            restore_settings()


@pytest.fixture(scope="session", autouse=True)
def _repo_conf_untouched():
    """Сторож на сессию: файлы conf/*.yaml репозитория после прогона те же.

    Ловит запись в conf/ любым путём, не только через кэш settings.
    """
    before = _repo_conf_digest()
    yield
    after = _repo_conf_digest()
    changed = sorted(n for n in before.keys() | after.keys() if before.get(n) != after.get(n))
    assert not changed, f"прогон тестов изменил conf/ репозитория: {changed}"


@pytest.fixture(autouse=True)
def _no_network():
    """Тест не выходит в сеть (tests/netguard.py): попытка разрешить имя или
    соединиться не с петлёй — немедленная ошибка в коде и провал теста здесь,
    даже если код ошибку поймал. Попытки до теста (хвост чужого потока) — не его."""
    _netguard.take()
    yield
    tried = _netguard.take()
    if tried:
        pytest.fail("тест выходил в сеть — подменяй резолвер или сокет:\n  " + "\n  ".join(dict.fromkeys(tried)),
                    pytrace=False)


@pytest.fixture(autouse=True)
def _names_resolve_at_once(request, monkeypatch):
    """Имена в тестах — без сети и без ожидания (tests/netguard.py): чтение
    записей DNS «сеть недоступна» сразу (кроме метки real_dns), разрешение с
    потолком — в потоке теста, а не в общем пуле процесса (кроме метки
    resolve_pool: там настоящий потолок на своём пуле теста)."""
    if not request.node.get_closest_marker("real_dns"):
        _netguard.quiet_dns(monkeypatch)
    if request.node.get_closest_marker("resolve_pool"):
        pool = _netguard.real_resolve_pool(monkeypatch)
        yield
        pool.shutdown(wait=False, cancel_futures=True)
        return
    _netguard.resolve_at_once(monkeypatch)
    yield


@pytest.fixture(autouse=True)
def core_inproc():
    """Core для прежнего кода — в том же процессе, над подставным хостом
    (tests/corekit.py, `LocalCore`). Без него `awgbot.infra.coreclient` пошёл бы
    на сокет `/run/awg-core/core.sock`: на машине разработки его нет, и каждый
    вызов блокировок ждал бы свой срок, пережидая «перезапуск» core; на хосте,
    где core стоит, тест ставил бы блокировки в настоящее ядро. Для всех тестов,
    а не по запросу: блокировки доходят до core из сервисов (сверка блокировок
    после перезапуска), которые зовут сотни тестов, не зная об этом. Core
    собирается при первом вызове — тест, который его не зовёт, ничего не
    платит. Тест получает объект по имени фикстуры: `.kernel` — ядро,
    `.core` — собранный core, `.calls` — вызванные операции."""
    from awgbot.infra import coreclient
    from tests.corekit import LocalCore
    local = LocalCore()
    coreclient.use(local)
    yield local
    coreclient.use(None)


@pytest.fixture(autouse=True)
def _guest_user_is_the_test(monkeypatch):
    """Пользователь гостевого экземпляра (владелец закладок службы хоста в его
    каталогах, единственный, кого пускает локальный канал гостя) — в тестах сам
    процесс теста: на машине разработки и на стенде пользователя `awg-guest`
    нет, а закладка с чужим владельцем без root не встанет. Поиск пользователя по
    имени и отказ чужому проверяют свои тесты."""
    import os
    from awgbot.core.zone import ops as zone_ops
    from awgbot.infra import rsvzone as _rz
    monkeypatch.setattr(zone_ops, "guest_ids", lambda: (os.getuid(), os.getgid()))
    monkeypatch.setattr(_rz, "guest_ids", lambda: (os.getuid(), os.getgid()))
    monkeypatch.setattr(_rz, "GUEST_SOCK_OWNER", os.getuid())      # сокет канала кладёт сам тест, не root


@pytest.fixture(autouse=True)
def _no_telegram_network(monkeypatch):
    from aiogram.client.session.aiohttp import AiohttpSession
    from aiogram.exceptions import TelegramNetworkError

    async def _closed(self, bot, method, timeout=None):
        raise TelegramNetworkError(method=method, message="сеть в тестах закрыта")

    monkeypatch.setattr(AiohttpSession, "make_request", _closed)


# ── подмены команд и скрипты поставки: без проверки первого запуска ──────────
#
# macOS проверяет каждый НОВЫЙ исполняемый файл при первом запуске (~0,4 с на
# файл). Тест, который заводит шесть подмен (systemctl, nft, dig…) и извлекает
# скрипт поставки, тратил на это секунды с разбросом — отсюда плавающие
# таймауты ожиданий. Ссылка на уже проверенный файл и запуск через `sh`
# проверку не проходят вовсе — на этом и построено.

_FAKE_RUNNER_TEXT = '#!/bin/sh\n# подмена команды в тестах: тело — рядом с именем вызова\n. "$0.body"\n'


def _fake_runner() -> Path:
    """Один прогретый исполняемый файл на пользователя — тела подмен он
    подключает через `.`, так что `$0`, `$@` и `exit` ведут себя как у
    обычного скрипта."""
    import tempfile
    d = Path(tempfile.gettempdir()) / f"awgbot-tests-{os.getuid()}"
    runner = d / "fake-run.sh"
    if not (runner.is_file() and runner.read_text(encoding="utf-8") == _FAKE_RUNNER_TEXT):
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / f"fake-run.{os.getpid()}.tmp"
        tmp.write_text(_FAKE_RUNNER_TEXT, encoding="utf-8"); tmp.chmod(0o755)
        (d / "fake-run.sh.body").write_text("exit 0\n", encoding="utf-8")
        os.replace(tmp, runner)
    import subprocess
    subprocess.run([str(runner)], capture_output=True)             # прогрев — проверка один раз
    return runner


def fake_cmd(path, body: str) -> Path:
    """Подмена команды для прогона: `path` — ссылка на прогретый файл, тело —
    в `<path>.body` (ведущий `#!/bin/sh` отбрасывается). Повторный вызов на то
    же имя переписывает тело. Возвращает путь тела."""
    path = Path(path)
    if body.startswith("#!"):
        body = body.split("\n", 1)[1] if "\n" in body else ""
    bodyf = path.with_name(path.name + ".body")
    bodyf.write_text(body, encoding="utf-8")
    if not path.is_symlink():
        path.symlink_to(_fake_runner())
    return bodyf


# mktemp без шаблона на macOS берёт личный временный каталог пользователя
# (confstr), мимо TMPDIR; GNU mktemp слушает TMPDIR, а без него — /tmp. Скрипт
# поставки, чьё временное после exec убирать уже некому, или оборванный тестом
# оставлял там tmp.* на каждый прогон — сотни за неделю. Подмена даёт шаблон из
# TMPDIR, когда его нет; с шаблоном — настоящий mktemp как есть.
_MKTEMP_IN_TMPDIR = (
    'for _a in "$@"; do case "$_a" in -*) ;; *) PATH=/usr/bin:/bin exec mktemp "$@" ;; esac; done\n'
    'PATH=/usr/bin:/bin exec mktemp "$@" "${TMPDIR:-/tmp}/tmp.XXXXXXXXXX"\n')


def fake_mktemp(bin_dir) -> Path:
    """`mktemp` в `bin_dir`, который и на macOS кладёт временное в TMPDIR:
    тест ставит в окружение скрипта TMPDIR в свой каталог и `bin_dir` в PATH."""
    return fake_cmd(Path(bin_dir) / "mktemp", _MKTEMP_IN_TMPDIR)


def tmp_env(tmp_path, bin_dir=None, path: str = "/usr/bin:/bin") -> dict:
    """Окружение подпроцесса, чьё временное остаётся в каталоге теста:
    TMPDIR=<tmp_path>/tmpdir и mktemp, который его слушает, первым в PATH."""
    bin_dir = Path(bin_dir) if bin_dir else Path(tmp_path) / "tmpbin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    fake_mktemp(bin_dir)
    tmpdir = Path(tmp_path) / "tmpdir"; tmpdir.mkdir(exist_ok=True)
    return {"PATH": f"{bin_dir}:{path}", "TMPDIR": str(tmpdir)}


@pytest.fixture(autouse=True)
def _sh_scripts_via_interpreter(monkeypatch):
    """Скрипты поставки, извлечённые тестом в файл (`*.sh`), код запускает
    напрямую — на macOS каждый такой новый файл проходит проверку первого
    запуска. Здесь прямой запуск заменяется `sh <файл>`: `$0` тот же, проверки
    нет. Только для macOS; подмены `subprocess.run` самих тестов это не трогает."""
    import subprocess
    import sys
    if sys.platform != "darwin":
        return
    real = subprocess.run

    def run(*args, **kw):
        argv = args[0] if args else kw.get("args")
        if (isinstance(argv, (list, tuple)) and argv and isinstance(argv[0], str)
                and argv[0].endswith(".sh") and "/" in argv[0] and os.path.isfile(argv[0])
                and not os.path.islink(argv[0])):
            argv = ["/bin/sh", *argv]
            if args:
                args = (argv, *args[1:])
            else:
                kw["args"] = argv
        return real(*args, **kw)
    monkeypatch.setattr(subprocess, "run", run)
