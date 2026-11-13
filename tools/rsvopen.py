#!/usr/bin/env python3
"""
tools/rsvopen.py — процесс открытия: пакет переезда основы → гостевая зона
резерва с её ботом и клоном VPN. Единственный код на резерве, который видит
`M`, `K` и части пакета; бот резерва его только просит запустить: временный
юнит awg-bot-rsvopen с песочницей ставит служба хоста (`zone.open_start`,
свойства в одном месте — core/zone/opener.py `sandbox_props`: MemoryMax от
размера базы основы и пакета (open_memory_mb, не меньше 192M), без swap и
дампов, PrivateTmp, ProtectHome, ProtectSystem=strict, NoNewPrivileges, запись
— только хранилище гостя, /var/lib/awg-bot-guest, /run/awg-bot/rsv и каталог
входа службы хоста; каталог данных резерва подменён пустым
(TemporaryFileSystem), виден только reserve/guest.pkg и журнал второй стороны
(BindReadOnlyPaths); /etc/awg-bot/env недоступен, в окружении нет
BOT_TOKEN/ADMIN_ID резерва, AWG_BOT_ENV=/dev/null). Хранилище гостя бот
монтирует сам до запуска юнита (в пространстве хоста: смонтированное внутри
песочницы хосту и юнитам гостя не видно), каталоги записи создаёт служба хоста; шаг
`store` здесь монтирует его, только если этого ещё нет (ручной запуск), и
растит под базу (rsvzone.store_mb — до записи и при --take по базе после
журнала). База — двоичная часть пакета `db` (или база снимка `rep.bin`): её
размер известен до распаковки, распаковка идёт потоком прямо в
`data/bot.db` хранилища — полной копии базы в памяти процесса нет. Ход
бот читает по /run/awg-bot/rsv/open.status (шаг, время, причина — без
секретов; до запуска бот пишет туда `launching`, после — `launched`), stderr
процесса — в /run/awg-bot/rsv/rsvopen.err: кончился без `done`/`fail` —
бот срывает открытие сразу, хвостом stderr в причине. Руками — `awg-bot
reserve open` (root, без песочницы; на непустом хранилище — отказ).

    awg-bot reserve open --input <файл> [--line <файл>]   так запускает служба хоста
    echo '<JSON>' | awg-bot reserve open                 руками: вход — stdin

Вход — файл, названный службой хоста (`--input`, в её каталоге в памяти):
процесс читает его и удаляет; вторая строка — файл `--line`, он появляется,
когда бот резерва передал конверт. Без `--input` (ручной запуск) — вход
первой строкой stdin, вторая строка — следующей строкой stdin.

Вход (один из ключей ключа плюс поля зоны):
    {"qpoints": [[x, "hex"], …], "qbox": "hex"}   t точек многочлена Mq и ящик кворума
    {"code": "…", "cpoint": [x, "hex"], "cbox": "hex"}   аварийный код + точка резерва прямой Mc и ящик кода
    {"k": "hex"}                             ключ пакета (ручной запуск: K открытым)
    {"await_k": true}                        переезд кнопкой: процесс выпускает разовую
                                             пару X25519, пишет её публичную часть и
                                             идентификатор открытия в open.status (шаг
                                             `eph`) и ждёт второй строки
                                             {"sealed": "hex"} — конверт с K от основы
                                             (не дольше K_WAIT_S); закрытая часть живёт
                                             только в памяти процесса
    "target_ip": "203.0.113.7"               адрес этого сервера для записи DNS
    "dns": {provider…}                       настройка провайдера (K-путь: конверт недоступен)
    "set_record": true|false                 менять ли запись (по умолчанию — да, если есть чем)
    "webhook_port": 443, "self_host": "…"    порт вебхука и собственный адрес резерва
    "tg_pool": ["149.154.160.0/20", …]       пул адресов Telegram для слушателя (нет — пул
                                             файервола хоста: ядро и выученное)
    "channel_port": 8787                     порт канала шлюзов (пересылка в зону)

Шаги и строки хода (stdout и open.status): `m` → `k` → `parts` → `store`
(conf, data — база и кэш списков РФ-доступа `routing-<вид>.lst` из части
`lists`: источники списков гостю недоступны, — меню чатов основы из части `ui` (база из
`rep.bin` — следы гостя из того же снимка) файлом приёма хранилища бота гостя
(common/uihand: гость продолжает меню, а не рисует их заново), ключ, вебхук, пул; после журнала —
env: токен бота основы и номер её администратора по базе) → `clone_up`
(--take: клон, veth, dnsmasq, юнит бота основы) → `record_try` → `record_set` → `record_fact` → `done`; отказ — `fail
<причина>`, код 1. При готовом `k` вместо `m` → `k` — шаг `k_given`; по конверту — `eph` → `k_sealed`. Ждёт
факта записи у авторитетного сервера до 30 минут; по факту кладёт отметку
`tg_take` — гость ставит вебхук. Отказ после смены записи (факт
за 30 минут не наступил, любой сбой дальше) несёт поля `record=set`, `name`, `ip`:
бот резерва зону тогда не снимает и доделывает не сделанное сам.
Исход смены записи неизвестен: перед запросом к провайдеру — шаг-намерение
`record_try{name, ip, limit}` (`limit` — срок доставки правки на авторитетные
серверы, dnsapi `apply_wait_s`: 5 минут у API-провайдеров); запрос кончился
исключением (таймаут, ответ не дошёл или не разобран) — это не «запись не
сменена»: сразу читается авторитетный ответ, адрес уже мой — `record_set` и
`record_fact` как обычно; нет — шаг `record_wait{name, ip, limit, why}`, клоны
стоят, авторитетный ответ раз в минуту ± 40 % до `limit` от `record_try`
(последнее чтение — на самом пределе): появился — `record_set`, `record_fact`;
нет — `fail DNS-запись не подтвердилась за N мин: …` без поля `record` (прежний
срыв со снятием зоны). Отказ «вручную» (`NotSupported`: запроса не было) и явный
отказ провайдера (`dnsapi.Refused`: 4xx с разобранным телом, DuckDNS «KO», DynDNS2
badauth/nohost/abuse…, зона или запись не найдены) — исход известен: сразу
`fail DNS-запись: …` (`record_try` перед ним остаётся, он безвреден). Любой сбой между `record_try` и итогом несёт поля
`record=try`, `name`, `ip`, `limit`: процесс погиб или отказал посреди
неизвестного — ожидание факта доводит бот резерва по open.status той же
логикой (agent/reserve/move/inbound_recwait). Без записи (`set_record`
false, нет `target_ip` или провайдера — переезд кнопкой и по согласию основы:
запись меняет она) — `done record=skipped` после `clone_up`, отметку тогда
ставит поле `tg_take: true` во входе (иначе её даёт бот резерва по локальному
каналу). Аварийный путь (по точкам кворума или коду: `M` собран здесь) записи без
провайдера не пропускает: `target_ip` есть, `set_record` не false, а в
конверте DNS провайдера нет («вручную») — `fail DNS-запись сервера
настраивается вручную — аварийный переезд невозможен` (менять запись, кроме этого
процесса, некому). Клоны — всех интерфейсов пакета: первый (основной) идёт конфигом
в stdin скрипта зоны, конфиги остальных (интерфейс окна переезда профилей)
процесс кладёт в хранилище (`awg/<имя>.conf`) после шага `store` и называет
скрипту в GUEST_EXTRA («имя=cidr …»); `clone_up` пишет их список в поле
`ifaces`. В app.yaml гостя второй интерфейс — `awg.migration_interface` с
`migration_subnet_prefix` из его адреса: гость ведёт
устройства на обоих. reserve.yaml гостя — цифры кворума основы из части
`app_guest` пакета, разобранные заново (agent/reserve/package/bot.py
guest_reserve_norm: только числа известных ключей); раздела нет — умолчания.
Снимок `rep.bin` новее пакета (перезагрузка резерва во время обслуживания)
— база гостя из него, а не из пакета. Пакет-снимок журнала (часть
`jrn`) — база гостя по журналу (util/rsvjrn/opener): снимок + события основы
из `reserve/jrn/` (виден только на чтение) + журнал данных гостя + пачки
счётчиков, строка эпохи (переезд кнопкой — гость следует за основой до
передачи бота; аварийный — держатель); `rep.bin` на этом пути не читается.
Разрыв журнала при сборке (не прочитано записей, не встало событий) — полями
`jgap` и `jlost` в шагах `clone_up` и `done`: бот резерва говорит о нём
админу резерва и основе, а не молчит; там же, когда не ноль, — записи гостя,
отложенные хвостом (`jtail`), события основы — её хвост (`jbtail`), записи гостя
за разрывом его журнала (`jggap`): их бот резерва пишет строкой журнала. Части
пакета — `pkg4` (common/pairid1 PKG_PARTS; прежняя версия записи — отказ до разбора);
настройки частей `conf.agent`, `conf.bot`, `app_guest` раскладываются гостю
таблицей пакета обратно (agent/reserve/package/conftable), наборы ложатся в
хранилище только с именами из белого списка (CONF_FILES): имя из пакета второй
стороны путём не становится. Номер администратора гостя — по базе после журнала
(infra/rsvproc/guestadmin: основная привязка Telegram участника с ролью
администратора); привязки нет — отказ до подъёма зоны. `M` и
настройка провайдера DNS (с токеном) отбрасываются, как только сделали своё;
TTL записи — в `pkg.json` хранилища (гость держит по нему паузу перед
«переподключи VPN»): из конверта DNS, а на пути с `k` — из поля `dns.ttl`
входа (бот резерва кладёт туда `ttl` из `go` основы).

Токен бота основы из части `conf.bot` — одна строка без пробелов, не длиннее 128
знаков (он ложится строкой в env юнита гостя); иначе отказ «токен бота в
пакете не того вида».

Ничего открытого наружу не возвращает: ни ключей, ни частей; память с `M` и
`K` затирается по выходу насколько это возможно в Python.

Части без `M`, `K`, конверта и токена провайдера — ход и отказ, аргументы и вход
(файл или stdin), настройки гостя, номер администратора по базе, сертификат
вебхука (выпускает служба хоста), пул Telegram — в infra/rsvproc; здесь —
снятие ключей, разбор частей пакета, запись секретов в хранилище и запись DNS.
"""
from __future__ import annotations

import json
import os
import random
import secrets
import sys
import time

from awgbot.infra.rsvproc.status import OpenError, _RECORD, _fail, _fail_err, _step
from awgbot.infra.rsvproc.intake import _args, _read_input, _read_line_within, store_fresh_check
from awgbot.infra.rsvproc.guestconf import DEFAULT_TG_POOL, _guest_app_yaml, _host_pool, _make_cert  # noqa: F401
from awgbot.infra.rsvproc.guestconf import write_conf, write_lists, write_ui
from awgbot.infra.rsvproc.guestadmin import NoAdmin, admin_tg
from awgbot.infra.rsvproc.record import FACT_RETRY_S, auth_has, wait_unknown

TARGET_WAIT_S = 30 * 60
FACT_POLL_S = (15, 40)
K_WAIT_S = 120                  # конверт с K от основы после публикации разового ключа

# имена процесса для вызывающих и подмен — и вынесенные в infra/rsvproc (берут их по-прежнему отсюда)
__all__ = ["main", "run", "OpenError", "recover_keys", "await_sealed_k", "fill_store", "guest_env", "set_record", "wait_fact",
           "auth_has", "wait_unknown", "DEFAULT_TG_POOL", "TARGET_WAIT_S", "FACT_POLL_S", "FACT_RETRY_S", "K_WAIT_S"]


# файлы от службы хоста (аргументы `--input`, `--line`); нет — ручной запуск: вход и вторая строка — stdin
_INPUT_FILE: str | None = None
_LINE_FILE: str | None = None


def await_sealed_k(pkg_gen: int, budget_s: float = K_WAIT_S) -> bytes:
    """Переезд кнопкой: разовая пара X25519 → публичная часть и идентификатор
    открытия в open.status (шаг `eph`; бот резерва отдаёт их основе) → вторая
    строка {"sealed": hex} (файлом от службы хоста, при ручном запуске — строкой
    stdin) → `K`. Закрытая часть — только здесь, в памяти; конверт с чужим
    поколением или идентификатором не открывается."""
    from awgbot.util.rsvpkg import seal
    priv, pub = seal.new_eph()
    oid = secrets.token_hex(seal.OID_LEN // 2)
    try:
        _step("eph", pkg_gen=pkg_gen, eph=pub.hex(), oid=oid)
        line = _read_line_within(budget_s, _LINE_FILE)
        if not line:
            raise OpenError("ключ пакета от основы не пришёл за 2 минуты")
        try:
            obj = json.loads(line)
            sealed = bytes.fromhex(str((obj or {}).get("sealed") or ""))
        except (ValueError, AttributeError) as e:
            raise OpenError("ключ пакета не того вида") from e
        if not sealed:
            raise OpenError("ключ пакета пуст")
        try:
            return seal.open_sealed_k(priv, sealed, pkg_gen, oid)
        except seal.PackageError as e:
            raise OpenError(str(e)) from e
    finally:
        priv = None                                            # noqa: F841 — закрытая часть дальше не нужна


def _point(item) -> tuple[int, bytes]:
    try:
        x, y = int(item[0]), bytes.fromhex(str(item[1]))
    except (TypeError, ValueError, IndexError) as e:
        raise OpenError("точка не того вида", pre_m=True) from e
    if not 1 <= x <= 255:
        raise OpenError("точка не того вида", pre_m=True)
    return x, y


def recover_keys(data: dict, blob: bytes) -> tuple[bytes | None, bytes]:
    """(M или None, K) по входу: точки ключа кворума с ящиком, код с точкой и ящиком, или K.
    Отказы до сборки `M` (точки, код, ящик не открылся) — `pre_m`; ящик открылся, а пакет
    не снялся — `M` уже известен, признака нет."""
    from awgbot.util import rsvkeys
    from awgbot.util.rsvpkg import seal
    if data.get("k"):
        try:
            k = bytes.fromhex(str(data["k"]))
        except ValueError as e:
            raise OpenError("ключ пакета не hex", pre_m=True) from e
        if len(k) != seal.K_LEN:
            raise OpenError("ключ пакета не той длины", pre_m=True)
        return None, k
    if data.get("qpoints") and data.get("qbox"):
        # кворум: t точек многочлена ключа кворума → Mq → ящик → M
        pts = [_point(p) for p in list(data["qpoints"])]
        if len(pts) < 2 or len({x for x, _ in pts}) != len(pts):
            raise OpenError("точек ключа кворума мало или они одной точки", pre_m=True)
        odd: list[int] = []
        try:
            # порог известен (поле thr) и точек больше — сборка по t точкам с проверкой ящиком:
            # одна битая точка среди лишних открытие не срывает
            m = rsvkeys.recover_m_quorum(pts, bytes.fromhex(str(data["qbox"])), int(data.get("thr") or 0), odd)
        except ValueError as e:
            raise OpenError(f"ключ кворума не собрался: {e}", pre_m=True) from e
        for x in odd:
            # x точки шлюза — слот + 1 (rsvkeys.gateway_x); точка x = 1 — второго сервера; stderr — в rsvopen.err
            who = f"шлюза {x - 1}" if x != rsvkeys.RESERVE_X else "второго сервера"
            print(f"точка {who} не сходится с многочленом ключа кворума — ключ собран без неё", file=sys.stderr, flush=True)
        try:
            return m, seal.open_k(blob, m)
        except seal.PackageError as e:
            raise OpenError(f"ключ пакета: {e}") from e
    if data.get("code") and data.get("cpoint") and data.get("cbox"):
        # кворум: код + точка резерва прямой аварийного ключа → Mc → ящик → M
        try:
            m = rsvkeys.recover_m_code(str(data["code"]), _point(data["cpoint"]), bytes.fromhex(str(data["cbox"])))
        except ValueError as e:
            raise OpenError(f"аварийный код: {e}", pre_m=True) from e
        try:
            return m, seal.open_k(blob, m)
        except seal.PackageError as e:
            raise OpenError(f"ключ пакета: {e}") from e
    raise OpenError("нет ни точек ключа кворума, ни кода с ящиком, ни ключа пакета", pre_m=True)


def _db_from_snapshot(k: bytes, pkg_gen: int):
    """`rep.bin` новее пакета → (его база — seal.Packed, время снимка, следы интерфейса гостя из
    того же снимка или None); нет или старее — (None, "", None)."""
    from awgbot.infra import rsvzone
    from awgbot.util.rsvpkg import seal
    try:
        blob = rsvzone.guest_read(rsvzone.REP_PATH)      # диск гостя — его: читается как данные, не по ссылке
    except OSError:
        return None, "", None
    try:
        snap, db = seal.snapshot_open(k, blob)
    except seal.PackageError:
        return None, "", None
    if int(snap.get("pkg_gen") or 0) < int(pkg_gen):
        return None, "", None
    ui = snap.get("ui")
    return db, str(snap.get("at") or ""), (ui if isinstance(ui, dict) else None)


def _journal(k: bytes, jrn: dict, *, button: bool) -> dict:
    """База гостя по журналу: снимок уже в хранилище — события, счётчики, эпоха."""
    from awgbot.common import config
    from awgbot.infra import rsvzone
    from awgbot.util.rsvjrn import event, opener
    try:
        res = opener.build(rsvzone.RUN_DIR / "data" / "bot.db", k, jrn, os.path.join(str(config.DATA_DIR), "reserve", "jrn"),
                           rsvzone.VAR_DIR / "jrn", button=button)
    except (event.RecordError, OSError) as e:
        raise OpenError(f"журнал не применён: {e}") from e
    except Exception as e:                                     # noqa: BLE001 — sqlite3.Error и прочее
        raise OpenError(f"журнал не применён: {type(e).__name__}: {str(e)[:120]}") from e
    _step("journal")
    # дальше по шагам — боту резерва (разрыв — не молча); хвосты двух сторон и разрыв журнала гостя — когда есть
    more = {k: int(v) for k, v in (("jtail", res.guest_tail), ("jbtail", res.base_tail), ("jggap", res.guest_gap_n)) if v}
    return {"jgap": int(res.gap_n or 0), "jlost": int(res.lost), **more}


def fill_store(data: dict, k: bytes, parts: dict, db, iface: str, extra: list | None = None) -> str:
    """Хранилище гостя из частей пакета; `db` — база (seal.Packed: распаковка потоком в
    `data/bot.db`, или байты — ручной запуск и тесты). Возвращает токен бота основы:
    окружение гостя пишет `guest_env` — после журнала, с номером администратора по базе."""
    from awgbot.agent.reserve.package import confparts, conftable
    from awgbot.infra import rsvzone
    token = str((confparts.back(parts, conftable.BOT).get(conftable.ENV) or {}).get("BOT_TOKEN") or "")
    if not token:
        raise OpenError("в части бота нет токена")
    if any(ch.isspace() for ch in token) or len(token) > 128:
        raise OpenError("токен бота в пакете не того вида")     # файл env юнита — только одна строка токена
    run = rsvzone.RUN_DIR
    write_conf(parts, iface, str((parts.get("vpn") or {}).get("tz") or ""), extra or [])
    if isinstance(db, (bytes, bytearray)):
        rsvzone.write_private(run / "data" / "bot.db", bytes(db))
    else:
        rsvzone.write_private_with(run / "data" / "bot.db", db.write_to)
    write_lists(parts.get("lists"))
    write_ui(data.get("_ui") if isinstance(data.get("_ui"), dict) else parts.get("ui"))
    rsvzone.write_private(rsvzone.K_FILE, k.hex())
    from awgbot.util import timeutil
    rsvzone.write_private(run / "pkg.json", json.dumps({"pkg_gen": int(data.get("_pkg_gen") or 0),
                                                        "opened_at": timeutil.now_iso(),
                                                        "db_at": str(data.get("_db_at") or ""),
                                                        "ttl": int(data.get("_ttl") or 0)}))
    key_p, crt_p = _make_cert(str(data.get("self_host") or ""), str(run))
    webhook = {"port": int(data.get("webhook_port") or 0), "path": secrets.token_urlsafe(24),
               "secret": secrets.token_urlsafe(32), "key": key_p, "cert": crt_p,
               "host": str(data.get("self_host") or "")}
    rsvzone.write_private(rsvzone.WEBHOOK_FILE, json.dumps(webhook))
    pool = [str(p) for p in (data.get("tg_pool") or _host_pool())]
    rsvzone.write_private(rsvzone.TG_POOL_FILE, json.dumps({"pool": pool}), 0o644)   # секретов нет — как кладёт служба хоста
    for mark in (rsvzone.TG_TAKE_FILE, rsvzone.HOOK_FOREIGN_FILE, rsvzone.HOOK_SET_FILE):   # отметки прошлого эпизода — не этому
        try:
            mark.unlink()
        except OSError:
            pass
    return token


def guest_env(token: str) -> None:
    """Окружение юнита гостя: токен бота основы и номер её администратора — по базе гостя
    после журнала (guestadmin); привязки Telegram у администратора нет — NoAdmin."""
    from awgbot.infra import rsvzone
    admin_id = admin_tg(rsvzone.RUN_DIR / "data" / "bot.db")
    rsvzone.write_private(rsvzone.RUN_DIR / "env", f"BOT_TOKEN={token}\nADMIN_ID={admin_id}\n")


def set_record(dns: dict, target_ip: str) -> None:
    from awgbot.util import dnsapi
    prov = dnsapi.provider_for(dns)
    prov.set(dns, target_ip)


def wait_fact(name: str, target_ip: str, budget_s: float = TARGET_WAIT_S) -> bool:
    from awgbot.util import dnsapi
    deadline = time.monotonic() + budget_s
    while time.monotonic() < deadline:
        try:
            if target_ip in dnsapi.read_authoritative(name):
                return True
        except dnsapi.DnsError:
            pass
        time.sleep(random.uniform(*FACT_POLL_S))
    return False


def run(data: dict) -> int:
    from awgbot.common import config, pairid1
    from awgbot.infra import rsvzone
    from awgbot.util.rsvpkg import seal, vpn as pkgvpn
    _RECORD.clear()
    pkg_path = os.path.join(str(config.DATA_DIR), "reserve", "guest.pkg")
    try:
        blob = open(pkg_path, "rb").read()
    except OSError as e:
        return _fail(f"пакета нет: {e}", pre_m=True)
    try:
        head = seal.header(blob)
    except seal.PackageError as e:
        return _fail(f"пакет: {e}", pre_m=True)
    sealed_path = bool(data.get("await_k"))
    if sealed_path:
        try:
            data["k"] = await_sealed_k(head.pkg_gen).hex()
        except OpenError as e:
            return _fail(str(e), pre_m=True)
    try:
        m, k = recover_keys(data, blob)
        _step("m" if m else ("k_sealed" if sealed_path else "k_given"), pkg_gen=head.pkg_gen, m_gen=head.m_gen)
        if m:
            _step("k", pkg_gen=head.pkg_gen)
        parts = seal.open_parts(blob, k)
        vpn = pkgvpn.check(parts.get("vpn"))
        for name in pairid1.PKG_PARTS:                        # база — двоичной частью, журнал — по выбору основы
            if name not in pairid1.PKG_PARTS_OPTIONAL and name != seal.DB_PART and not isinstance(parts.get(name), dict):
                raise OpenError(f"в пакете нет части {name}")
        _step("parts", ifaces=",".join(i["name"] for i in vpn["ifaces"]))
        dns = dict(data.get("dns") or {})
        if m and not dns:
            dns = seal.open_dns(blob, m) or {}
        by_m = bool(m)                                        # по точкам или коду: запись меняю я — без провайдера нельзя
        m = None                                              # M нужен был только для K и конверта DNS
        data["_ttl"] = int((dns or {}).get("ttl") or 0)      # TTL записи — гостю: пауза перед «переподключи VPN»
    except OpenError as e:
        return _fail_err(e)
    except (seal.PackageError, pkgvpn.VpnPartError) as e:
        return _fail(str(e))
    iface = vpn["ifaces"][0]
    extra = [i for i in vpn["ifaces"][1:] if i.get("name") and i.get("addr")]   # окно переезда профилей
    jrn = parts.get("jrn") if isinstance(parts.get("jrn"), dict) else None
    db, db_at, snap_ui = _db_from_snapshot(k, head.pkg_gen) if jrn is None else (None, "", None)
    from_snapshot = db is not None
    data["_db_at"] = db_at
    data["_ui"] = snap_ui                                     # база из снимка — и следы гостя из него
    if db is None:
        try:
            db = seal.open_blob(blob, k, seal.DB_PART)
        except seal.PackageError as e:
            return _fail(f"реплика: {e}")
    del blob                                                  # пакет дальше не нужен: база — своим срезом
    if not db.size:
        return _fail("реплика пуста")
    db_len = db.size
    try:
        rsvzone.store(rsvzone.store_mb(db_len))              # хранилище — под эту базу, до записи в него
        data["_pkg_gen"] = head.pkg_gen
        token = fill_store(data, k, parts, db, iface["name"], extra)
        del db                                                # сжатая база в памяти — до записи, не дольше
        jinfo = _journal(k, jrn, button=sealed_path) if jrn is not None else {}
        guest_env(token)                                      # администратор — по базе после журнала
        _step("store", from_snapshot=int(from_snapshot))
        try:                                                  # база после журнала — её размер, не снимка
            db_size = (rsvzone.RUN_DIR / "data" / "bot.db").stat().st_size
        except OSError:
            db_size = db_len
        # клон и вторые интерфейсы (окно переезда профилей) — параметрами core: конфиги собирает и кладёт он
        rsvzone.take(rsvzone.clone_of(iface), extras=[rsvzone.clone_of(x) for x in extra], dns=list(vpn.get("dns") or []),
                     upstreams=list(vpn.get("upstreams") or []), admin=list(vpn.get("admin") or []),
                     channel_port=int(data.get("channel_port") or 0),
                     probe_addr=str(iface.get("probe_resp") or ""), probe_port=int(data.get("probe_port") or 0),
                     memory_mb=rsvzone.guest_memory_mb(db_size), store_size_mb=rsvzone.store_mb(db_size))
        _step("clone_up", iface=iface["name"], port=iface["port"], ifaces=",".join([iface["name"]] + [x["name"] for x in extra]), **jinfo)
    except NoAdmin as e:                                      # до подъёма зоны: гость без администратора не стартует
        return _fail(str(e))
    except (rsvzone.ZoneError, OpenError, OSError) as e:
        return _fail(f"зона: {e}")
    except seal.PackageError as e:
        return _fail(f"реплика: {e}")
    finally:
        del parts
    target = str(data.get("target_ip") or "")
    if by_m and bool(data.get("set_record", True)) and target and not dns.get("provider"):
        return _fail("DNS-запись сервера настраивается вручную — аварийный переезд невозможен")
    want_record = bool(data.get("set_record", True)) and bool(target) and bool(dns.get("provider"))
    if not want_record:
        _step("done", record="skipped", **jinfo)
        if data.get("tg_take"):
            rsvzone.guest_put("tg_take", "1")
        return 0
    from awgbot.util import dnsapi
    name = str(dns.get("name") or "")
    limit = dnsapi.apply_wait_s(dns)                          # срок доставки правки провайдера на авторитетные серверы
    deadline = time.monotonic() + limit
    # намерение — до запроса: процесс, погибший после ответа провайдера, не оставит «запись не сменена»
    _RECORD.update(record="try", name=name, ip=target, limit=limit)
    _step("record_try", name=name, ip=target, limit=limit)
    why = ""
    try:
        set_record(dns, target)
    except dnsapi.NotSupported:                                # «вручную» — не ошибка провайдера, свой исход
        _RECORD.clear()
        return _fail("DNS-запись меняется вручную — автоматическая смена невозможна")
    except dnsapi.Refused as e:                                # явный отказ провайдера — исход известен
        _RECORD.clear()
        return _fail(f"ошибка DNS-провайдера: {e}")
    except Exception as e:                                     # noqa: BLE001 — таймаут, ответ не дошёл или не разобран
        why = str(e)[:160] or type(e).__name__
    dns = {}                                                   # токен провайдера дальше не нужен
    if why and not auth_has(name, target):
        # исход неизвестен, адреса у авторитетного сервера пока нет — ждать факта до предела, клоны стоят
        _step("record_wait", name=name, ip=target, limit=limit, why=why)
        if not wait_unknown(name, target, deadline):
            _RECORD.clear()
            return _fail(f"обновление DNS-записи не подтвердилось за {max(1, limit // 60)} мин: {why}")
    _RECORD.clear()
    _RECORD.update(record="set", name=name, ip=target)
    _step("record_set", name=name, ip=target)
    if not why and not wait_fact(name, target):               # исход был неизвестен — факт уже прочитан
        return _fail("факт записи не подтвердился за 30 минут")
    _step("record_fact", name=name, ip=target)
    rsvzone.guest_put("tg_take", "1")
    _step("done", **jinfo)
    return 0


def main(argv: list[str] | None = None) -> int:
    global _INPUT_FILE, _LINE_FILE
    try:
        _INPUT_FILE, _LINE_FILE = _args(list(argv or []))
        if _INPUT_FILE is None:
            store_fresh_check()                                # руками: в хранилище прежнего гостя root не пишет
        data = _read_input(_INPUT_FILE)
    except OpenError as e:
        return _fail(str(e), pre_m=True)
    try:
        return run(data)
    except Exception as e:                                     # noqa: BLE001 — любой сбой: отказ строкой, не трассой
        return _fail(f"{type(e).__name__}: {str(e)[:160]}")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
