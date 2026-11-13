"""
pairproto.py — сообщения канала пары и гостевого канала: виды, поля, потолки; обе роли.

Оба канала живут внутри туннелей AWG и берут конверт канала шлюзов
(`util/gwlink.pack/unpack`: подпись HMAC, нонсы сессии, добивка) со своими
доменами ключа: канал пары — из закрытого ключа линка пары, гостевой канал —
из PSK постоянного линка шлюза к резерву (ключи — `agent/kernel/chankeys`:
их выводит сторонняя криптобиблиотека). Здесь — только словарь: какие виды
бывают, кто их шлёт, какие поля обязательны и каких размеров, и потолки
частей: пакет и реплика крупнее фидов, поэтому частей больше, чем у канала
шлюзов (`MAX_CHUNKS`), а часть — 64 КБ шифротекста (в hex и base64 конверта
она укладывается в предел строки `MAX_LINE`). Нарезка на части (`chunks`)
остаётся на прежнем модуле `util/pairproto`: тесты подменяют там потолки
`MAX_BLOB`/`MAX_CHUNKS`, и нарезка читает их оттуда; здесь их никто не читает
при вызове — только словарь при импорте.

Разбор тела — `check(kind, body, side)`: вид не с той стороны, нет
обязательного поля, поле не того типа или длиннее потолка — `ProtocolError`.
Сессия рвётся, как у канала шлюзов: единственный источник на том конце — наш
же код, и мусор означает поломку или чужого. Незнакомый вид — `UnknownKind`
(подвид `ProtocolError`): это слово выпуска новее (или снятое прежним), сессия
цела — строка в журнал раз на вид за сессию (`first_unknown`) и пропуск;
иначе любое новое слово рвало бы сессию у прежней стороны на каждом
переподключении.
"""
from __future__ import annotations

from typing import Any

from awgbot.common.gwlink import ProtocolError

PAIR_PROTO = "pair1"
GUEST_PROTO = "rsv1"
MAX_CHUNKS = 256                   # 256 × 64 КБ = 16 МБ — потолок пакета
MAX_LINE = 256 * 1024              # как у канала шлюзов
MAX_NAME = 64                      # имя сервера, имя линка, имя записи DNS
MAX_HOST = 253
MAX_REASON = 200
DEFAULT_PAIR_PORT = 8788                 # порт канала пары в /30 линка (reserve.pair_channel_port)


def pair_hosts(cidr: str) -> tuple[str, str]:
    """(адрес принявшего, адрес пригласившего) в /30 линка пары: первый и
    второй хост — так их раздаёт скрипт линка пары."""
    import ipaddress
    try:
        net = ipaddress.ip_network(cidr, strict=False)
    except ValueError:
        return "", ""
    if net.version != 4 or net.prefixlen != 30:
        return "", ""
    hosts = [str(h) for h in net.hosts()]
    return hosts[0], hosts[1]
MAX_LIST = 64                      # подсети, адреса, слоты в одном сообщении
CHUNK_BYTES = 64 * 1024            # часть шифротекста: в hex 128 К знаков, в конверте (base64) — в предел строки
MAX_BLOB = CHUNK_BYTES * 2         # одна часть шифротекста в hex

# ── словарь видов ─────────────────────────────────────────────────────────────
# (кто шлёт, обязательные поля: имя → (тип, потолок длины/значения или None))

INVITER, ACCEPTOR, BOTH = "inviter", "acceptor", "both"   # канал пары
RESERVE, GATEWAY = "reserve", "gateway"                   # гостевой канал

_S = str
_I = int
_L = list
_D = dict
_B = bool

PAIR_KINDS: dict[str, tuple[str, dict[str, tuple[type, int | None]]]] = {
    # сопряжение — до кода
    "hello":        (ACCEPTOR, {"pair": (_S, 16), "eph": (_S, 64), "name": (_S, MAX_NAME), "version": (_S, 24),
                                "caps": (_L, 16), "gen": (_I, None), "ports": (_L, 4), "seen": (_S, MAX_HOST),
                                "bot": (_S, MAX_NAME), "gw": (_B, None), "nonce": (_S, 32),
                                "floor": (_S, 24)}),          # линия совместимости стороны (как в `st`)
    "pair_eph":     (INVITER, {"eph": (_S, 64), "name": (_S, MAX_NAME), "version": (_S, 24), "caps": (_L, 16),
                               "gen": (_I, None), "ports": (_L, 4), "bot": (_S, MAX_NAME), "gw": (_B, None),
                               "floor": (_S, 24)}),
    "pair_wrong":   (INVITER, {"left": (_I, None)}),
    "pair_refused": (BOTH, {"reason": (_S, MAX_REASON)}),     # принявший — после кода: причина, по которой пары не будет
    # тела конвертов под ключом сопряжения разбирает common/pairid1 (check_pair_ok, check_pair_admin):
    # администратор — описателем идентичности
    "pair_ok":      (INVITER, {"sealed": (_S, 4096)}),
    "pair_admin":   (ACCEPTOR, {"sealed": (_S, 4096)}),
    # обычная сессия
    "st":           (BOTH, {"ready": (_B, None), "name": (_S, MAX_NAME), "version": (_S, 24), "caps": (_L, 16),
                            "gen": (_I, None), "ports": (_L, 4), "self": (_S, MAX_HOST), "out": (_S, 16),
                            "in": (_S, 16), "pkg": (_D, None), "admin_id": (_I, None),
                            "admin_opened": (_B, None), "gw": (_B, None),
                            "healthy": (_B, None), "can_return": (_B, None), "in_kind": (_S, 16), "mem_free": (_I, None), "online": (_I, None), "in_by": (_S, 8),
                            "in_tg": (_S, 8),   # бот второй стороны у меня: forced (захват без её released) | wait (VPN без бота)
                            "in_keep": (_D, None),   # {k, why, at}: приём сорвался после смены записи её процессом открытия
                            "zone": (_S, 120), "jrn": (_D, None), "quo": (_D, None), "rfp": (_D, None),
                            "exposed": (_D, None),     # {share|code: m_gen} — ключ основы мне известен без её K
                            "tg_pult": (_S, 32),       # Telegram моего бота у меня, пользователи у тебя (пульт): с какого момента
                            # id1: администратор описателем идентичности (common/idwire). Форму проверяет
                            # приём (не по форме — как без поля, сессия цела), поэтому потолка длины здесь нет;
                            # `admin_id` остаётся обязательным — без него сторона прежнего выпуска рвёт сессию
                            "admin": (_L, None),
                            # линия совместимости стороны: матрица направлений сверяет её с настоящей линией
                            # второго сервера; прежняя сторона поля не шлёт и незнакомое поле пропускает
                            "floor": (_S, 24),
                            # где я тебя вижу: адрес без порта, с которого ядро видит вторую сторону
                            "you": (_S, MAX_HOST)}),
    "ping":         (BOTH, {"n": (_S, 32)}),
    "pong":         (BOTH, {"n": (_S, 32)}),
    "slots":        (BOTH, {"slots": (_L, MAX_LIST)}),
    "slots_ok":     (BOTH, {"slots": (_L, MAX_LIST)}),
    "pkg":          (BOTH, {"gen": (_I, None), "fp": (_S, 64), "i": (_I, None), "n": (_I, None),
                            "blob": (_S, MAX_BLOB), "jrn": (_D, None), "mf": (_S, 16),
                            "db_size": (_I, None)}),   # размер базы основы (несжатой) — потолки зоны
    "pkg_ok":       (BOTH, {"gen": (_I, None), "fp": (_S, 64)}),
    "pkg_bad":      (BOTH, {"gen": (_I, None), "reason": (_S, MAX_REASON)}),
    "ask":          (BOTH, {"case": (_S, 8), "since": (_S, 32), "kind": (_S, 8)}),   # кандидат кворума: case = "q",
                                                                                    # kind = dead | rf (Р6)
    "ask_no":       (BOTH, {"reason": (_S, 16)}),
    # переезд кнопкой: `go_req` — запусти процесс открытия и дай разовый ключ; `open_eph` —
    # его публичная часть и идентификатор открытия; `go` — ключ пакета конвертом к нему
    # (`sealed` + `oid`); `k` открытым — только от основы прежнего выпуска
    "go_req":       (BOTH, {"gen": (_I, None), "kind": (_S, 16), "ttl": (_I, None)}),
    "open_eph":     (BOTH, {"gen": (_I, None), "eph": (_S, 64), "oid": (_S, 16)}),
    "go":           (BOTH, {"k": (_S, 64), "gen": (_I, None), "kind": (_S, 16), "ttl": (_I, None),
                            "sealed": (_S, 384), "oid": (_S, 16)}),   # конверт: 48 + JSON (K, gen до 10 цифр, oid) ≤ 162 байт
    "up":           (BOTH, {"oid": (_S, 16)}),              # oid (ret1) — к какому открытию слово
    "down":         (BOTH, {"reason": (_S, MAX_REASON), "rec": (_B, None)}),   # rec — запись на мне, верни её себе
    "released":     (BOTH, {"gen": (_I, None), "i": (_I, None), "n": (_I, None), "blob": (_S, MAX_BLOB),
                            "epoch": (_I, None), "last": (_I, None),
                            # unmoved — сколько записей хвоста из открытия гость так и не перенёс (возврат с
                            # журналом). Форму проверяет приём (не по форме — как без поля, сессия цела),
                            # поэтому вид здесь любой; стороне без новой формы канала поле не кладётся
                            "unmoved": (object, None)}),
    "taken":        (BOTH, {"oid": (_S, 16)}),
    "blocks":       (BOTH, {"addrs": (_L, 4096)}),
    "back_req":     (BOTH, {}),
    "back":         (BOTH, {}),
    "relay":        (BOTH, {"until": (_S, 32)}),
    "wiped":        (BOTH, {}),
    "evict":        (BOTH, {}),
    "resume":       (BOTH, {}),                              # ret1: возврат сорвался у основы — гость снова у резерва
    "gone":         (BOTH, {}),
    "pult_back":    (BOTH, {"at": (_S, 32)}),               # pult1: основа отдаёт Telegram своего бота гостю (отметка пульта из st)
    # кворум резерва (quo1): состав линии и подтверждение, конфиг зонда второму серверу, точки и
    # ящики ключа, взгляд голосующего, эпоха и роль держателя, плановая пауза лидера
    "qmem":         (BOTH, {"l": (_S, 1), "g": (_I, None), "members": (_L, MAX_LIST)}),
    "qmem_ok":      (BOTH, {"l": (_S, 1), "g": (_I, None)}),
    "qprobe":       (BOTH, {"l": (_S, 1), "g": (_I, None), "conf": (_S, 4096)}),
    "qkeys":        (BOTH, {"l": (_S, 1), "m_gen": (_I, None), "q_gen": (_I, None), "thr": (_I, None), "x": (_I, None),
                            "y": (_S, 64), "qbox": (_S, 256), "c_gen": (_I, None), "cy": (_S, 64), "cbox": (_S, 256),
                            "mf": (_S, 16), "qf": (_S, 16)}),
                    # thr — порог многочлена: имя «t» занято конвертом канала (вид сообщения, gwlink.pack)
    "qkeys_ok":     (BOTH, {"l": (_S, 1), "m_gen": (_I, None), "q_gen": (_I, None), "c_gen": (_I, None), "mf": (_S, 16),
                            "qf": (_S, 16)}),
                    # mf — отпечаток `M` (rsvkeys.m_print) рядом с m_gen, qf — многочлена (rsvkeys.q_print) рядом с
                    # q_gen: номера после восстановления из копии не уникальны
    "qview":        (BOTH, {"l": (_S, 1), "g": (_I, None), "w": (_S, 8), "since": (_S, 32), "e": (_I, None), "i": (_D, None)}),
    "qstate":       (BOTH, {"l": (_S, 1), "e": (_I, None), "holder": (_S, 8), "r": (_S, 8)}),
    "qpause":       (BOTH, {"l": (_S, 1), "until": (_S, 32), "dur": (_I, None)}),   # dur — секунды паузы: часы
                                                                                     # сторон могут расходиться
    # журнал данных (jrn1, util/rsvjrn): линия — db_line базы, чьи это данные; записи — под K
    # с открытым заголовком (rsvjrn.event). jev/jack/jneed/jstale — события держателя линии,
    # jcnt/jcack — пачки счётчиков стороны a (основа) или b (клон на резерве)
    "jev":          (BOTH, {"line": (_S, 16), "e": (_I, None), "from": (_I, None), "n": (_I, None),
                            "blob": (_S, MAX_BLOB)}),
    "jack":         (BOTH, {"line": (_S, 16), "i": (_I, None)}),
    "jneed":        (BOTH, {"line": (_S, 16), "from": (_I, None)}),
    "jstale":       (BOTH, {"line": (_S, 16), "e": (_I, None), "F": (_I, None)}),
    "jcnt":         (BOTH, {"line": (_S, 16), "side": (_S, 1), "s": (_I, None), "blob": (_S, MAX_BLOB)}),
    "jcack":        (BOTH, {"line": (_S, 16), "side": (_S, 1), "s": (_I, None)}),
    # хвост старой эпохи: бывший держатель → держатель (события под K частями); ответ — числа и,
    # если перебазировал гость, полный список спорного под K (частями)
    "jtail":        (BOTH, {"line": (_S, 16), "e": (_I, None), "F": (_I, None), "part": (_I, None), "parts": (_I, None),
                            "blob": (_S, MAX_BLOB)}),
    "jtail_ok":     (BOTH, {"line": (_S, 16), "e": (_I, None), "F": (_I, None), "moved": (_I, None),
                            "disputed_n": (_I, None), "more": (_I, None), "part": (_I, None), "parts": (_I, None),
                            "blob": (_S, MAX_BLOB)}),
    # резерв → основа, ждущей правки бота на резерве после «вернуть без резерва» (С9, st.jrn.mine.c9):
    # журнала гостя эпохи e у меня после last нет (last — последняя его запись этой эпохи на диске, 0 — нет ни одной)
    "jc9none":      (BOTH, {"line": (_S, 16), "e": (_I, None), "last": (_I, None)}),
}

# виды журнала: по каналу пары разбирает journal/route (`reserve_jrn_in`), по локальному каналу
# гостя — те же имена (guestctl)
JRN_KINDS: tuple[str, ...] = ("jev", "jcnt", "jack", "jneed", "jstale", "jcack", "jtail", "jtail_ok", "jc9none")

GUEST_KINDS: dict[str, tuple[str, dict[str, tuple[type, int | None]]]] = {
    "hello":  (GATEWAY, {"slot": (_I, None), "caps": (_L, 16), "nonce": (_S, 32)}),
    "state":  (RESERVE, {"state": (_S, 16), "move": (_I, None), "reason": (_S, MAX_REASON), "e": (_I, None)}),
    "ping":   (BOTH, {"n": (_S, 32)}),                    # проба по подозрению — с любой стороны
    "pong":   (BOTH, {"n": (_S, 32)}),
    # кворум (quo1): взгляд шлюза, опрос и слова кандидата, точка ключа кворума, пауза, эпоха
    "qview":  (GATEWAY, {"l": (_S, 1), "g": (_I, None), "w": (_S, 8), "since": (_S, 32), "e": (_I, None), "i": (_D, None)}),
    "qask":   (RESERVE, {"l": (_S, 1), "g": (_I, None)}),
    "qtake":  (RESERVE, {"l": (_S, 1), "e": (_I, None)}),
    "qrel":   (RESERVE, {"l": (_S, 1), "e": (_I, None)}),
    "qneed":  (RESERVE, {"l": (_S, 1), "q_gen": (_I, None), "since": (_S, 32), "qf": (_S, 16)}),
    "qshare": (GATEWAY, {"l": (_S, 1), "q_gen": (_I, None), "x": (_I, None), "y": (_S, 64), "qf": (_S, 16)}),
    "qpause": (RESERVE, {"l": (_S, 1), "until": (_S, 32), "dur": (_I, None)}),
    "qstate": (RESERVE, {"l": (_S, 1), "e": (_I, None), "holder": (_S, 8), "r": (_S, 8)}),
}

_SIDES = {
    PAIR_PROTO: {INVITER: (INVITER, BOTH), ACCEPTOR: (ACCEPTOR, BOTH)},
    GUEST_PROTO: {RESERVE: (RESERVE, BOTH), GATEWAY: (GATEWAY, BOTH)},
}


def kinds_for(proto: str) -> dict[str, tuple[str, dict[str, tuple[type, int | None]]]]:
    if proto == PAIR_PROTO:
        return PAIR_KINDS
    if proto == GUEST_PROTO:
        return GUEST_KINDS
    raise ValueError(f"неизвестный канал {proto!r}")


# поля, которых может не быть (добавлены внутри линии; отсутствие — ложь/пусто)
OPTIONAL: dict[str, frozenset[str]] = {"st": frozenset({"healthy", "can_return", "in_kind", "mem_free", "online", "in_by", "zone",
                                                     "jrn", "quo", "rfp", "exposed", "in_tg", "in_keep",
                                                     "tg_pult", "floor", "admin", "you"}),
                                   "pair_eph": frozenset({"floor"}),
                                   "down": frozenset({"rec"}),
                                   "ask": frozenset({"kind"}), "up": frozenset({"oid"}), "taken": frozenset({"oid"}),
                                  "state": frozenset({"reason", "e"}), "qview": frozenset({"i"}),
                                  "go": frozenset({"ttl", "k", "sealed", "oid"}), "go_req": frozenset({"ttl"}),
                                  "pkg": frozenset({"jrn", "mf", "db_size"}), "released": frozenset({"epoch", "last", "unmoved"}),
                                  "qkeys": frozenset({"q_gen", "thr", "y", "qbox", "mf", "qf"}),   # многочлен — пока кворум линии решает
                                  "qkeys_ok": frozenset({"mf", "qf"}),
                                  # qf — отпечаток многочлена рядом с q_gen; шлюз прежней версии его не шлёт
                                  "qneed": frozenset({"qf"}), "qshare": frozenset({"qf"}),
                                  "jstale": frozenset({"F"}), "qpause": frozenset({"dur"}),
                                  # hello обычной сессии несёт только nonce (и seen); поля сопряжения — у hello с pair
                                  "hello": frozenset({"pair", "eph", "name", "version", "caps", "gen", "ports", "seen", "bot", "gw"})}

# необязательное только в канале пары: вид `hello` есть и у гостевого канала, а OPTIONAL делят оба —
# поле пары, названное там, меняло бы словарь гостевого канала, который шлюзы 4.2.x знают как есть
PAIR_OPTIONAL: dict[str, frozenset[str]] = {"hello": frozenset({"floor"})}

# поля гостевого канала сверх словаря, который шлюзы и серверы 4.2.x знают как есть (GUEST_KINDS и
# OPTIONAL сняты в эталон провода байт в байт): все необязательны. Прежний приёмник незнакомое поле
# пропускает — `check` берёт только названные поля; шлюз прежней версии поля не шлёт — приём без
# него тот же, что прежде
GUEST_EXTRA: dict[str, dict[str, tuple[type, int | None]]] = {
    "qview": {"le": (_I, None)},   # эпоха, которую сервер AWG назвал в последнем ответе на пробу кворума
}


# виды гостевого канала сверх того же словаря: вид шлётся только стороне, назвавшей в `hello`
# возможность вида (шлюз прежней версии её не называет и слова не получает; получи он его —
# пропустил бы как незнакомое, сессия цела). `addr` — адрес сервера AWG, с которого его видит
# второй сервер пары по линку пары (IPv4 без порта): подсказка шлюзу, чей сервер сменил адрес
GUEST_EXTRA_KINDS: dict[str, tuple[str, dict[str, tuple[type, int | None]]]] = {
    "addr": (RESERVE, {"ip": (_S, 15)}),
}


class UnknownKind(ProtocolError):
    """Вид, которого этот выпуск не знает: пропуск с журналом, сессия цела."""


UNKNOWN_LOG_MAX = 32                     # незнакомых видов в журнал за сессию — не больше


def first_unknown(seen: set[str], kind: str) -> bool:
    """Незнакомый вид `kind` в этой сессии впервые (и предел видов не выбран) —
    писать в журнал; `seen` — множество сессии, отметка ставится здесь."""
    if kind in seen or len(seen) >= UNKNOWN_LOG_MAX:
        return False
    seen.add(kind)
    return True


def check(proto: str, kind: str, body: dict[str, Any], sender: str) -> dict[str, Any]:
    """Проверить тело сообщения вида `kind` от стороны `sender`; вернуть тело
    без служебных полей конверта. Незнакомый вид — UnknownKind, неверное тело
    известного — ProtocolError."""
    spec = kinds_for(proto).get(kind)
    if spec is None and proto == GUEST_PROTO:
        spec = GUEST_EXTRA_KINDS.get(kind)
    if spec is None:
        raise UnknownKind(f"неизвестный вид сообщения {kind[:32]!r}")
    who, fields = spec
    allowed = _SIDES[proto].get(sender)
    if allowed is None or who not in allowed:
        raise ProtocolError(f"сообщение {kind!r} не с той стороны")
    extra = GUEST_EXTRA.get(kind, {}) if proto == GUEST_PROTO else {}
    out: dict[str, Any] = {}
    for name, (typ, cap) in {**fields, **extra}.items():
        if name not in body:
            if name in OPTIONAL.get(kind, ()) or name in extra \
                    or (proto == PAIR_PROTO and name in PAIR_OPTIONAL.get(kind, ())):
                continue                                   # поле появилось позже первого выпуска линии
            raise ProtocolError(f"в {kind!r} нет поля {name!r}")
        val = body[name]
        if typ is _I and isinstance(val, bool) or not isinstance(val, typ):
            raise ProtocolError(f"поле {name!r} в {kind!r} не того вида")
        if cap is not None and isinstance(val, (str, list)) and len(val) > cap:
            raise ProtocolError(f"поле {name!r} в {kind!r} длиннее предела")
        out[name] = val
    return out
