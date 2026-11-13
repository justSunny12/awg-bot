"""
gwsnapshot.py — сборка снимка состояния шлюза для канала на самом шлюзе.

Поля снимка, чистка принятого, дельта и её наложение переехали в
`awgbot/common/gwchan/gwsnapshot.py` (их читают обе стороны канала, а новым
частям `domain` недоступен); здесь те же объекты под прежними именами. Здесь
остаётся то, что читает хост: юнит обвязки, конфиг линка, замок установки,
идентификатор загрузки. Тесты подменяют `boot_id` на этом модуле — подмена
доходит до `collect`, потому что оба живут здесь.

ВТОРОЕ ПРАВИЛО, ИНВАРИАНТ: снимок собирается только из того, что уже лежит
локально. Поле, для которого нужен сетевой вызов, сюда не попадает — никакое и
никогда. Снимок снимается каждым тиком монитора; поле с походом наружу
превратило бы сборку в периодический запрос с локального адреса — ровно тот
маячок, ради избавления от которого переписывали keepalive линка и зонд
живости. Жертва правила уже есть: «доступна версия X» требует GitHub, поэтому
информации об обновлениях в снимке нет вовсе — у шлюза для них свой планировщик.
"""
from __future__ import annotations

import logging
import re

from awgbot.common.gwchan.gwsnapshot import (ATTN_MAX, BUNDLE_FIELDS, FACT_FIELDS, FACT_FIELDS_ID1,  # noqa: F401
                                             FIELDS, FIELDS_ID1, apply_delta, bot_of, delta, sanitize, without_bot)
from awgbot.common.gwchan.gwsnapshot import (_ADAPTERS_MAX, _CFG_SECTIONS, _CFG_SECTIONS_ID1,  # noqa: F401
                                             _LAN_ADDR_RE, _MAX_LIST, _MAX_STR, _PROVIDER, _USERNAME_RE,
                                             _adapters, _clean_str, _print16)
from awgbot.util import gwlink as _gwlink
from awgbot.infra import bootid

log = logging.getLogger(__name__)

_CONTRACT_RE = re.compile(r"^#\s*awg-bot:\s*контракт линка\s+(\d+)", re.M)


def link_contract(conf_path: str) -> str:
    """Версия контракта линка — из комментария, который вписал бандл. Пусто —
    конфиг старого образца или нечитаем: это тоже ответ, и врать тут нечем."""
    try:
        with open(conf_path, encoding="utf-8", errors="replace") as f:
            head = f.read(4096)
    except OSError:
        return ""
    m = _CONTRACT_RE.search(head)
    return m.group(1) if m else ""


def boot_id() -> str:
    """Разный после перезагрузки: ВПС отличает «агент перезапустился» от
    «шлюз перезагрузился», не спрашивая аптайм."""
    return bootid.read_boot_id()[:64]


def collect(*, mark_status: str, egress_ok: bool | None,
            peer_nets: tuple[bool, list[str]] | None, agent_bot: dict | None = None,
            cfg: dict | None = None, lan_addr: str = "", adapters: list | None = None) -> dict:
    """Собрать снимок. Всё чтение — локальное: юнит обвязки, конфиг линка,
    install/awg.lock, константа версии. Ни одного сетевого вызова.

    `adapters` названы — снимок новой формы канала: перечень адаптеров вместо
    `agent_bot`, в отпечатках `cfg` — разделы бота и администратора вместо токена.

    `bundle.*` читается ИЗ ЮНИТА, а не из памяти агента о применении: юнит —
    это то, с чем скрипт обвязки реально стартует при каждой загрузке. Агент
    может не помнить, как он применял бандл полгода назад; юнит помнит всегда.
    """
    from awgbot.common import config
    from awgbot.infra import awglock, gwguard
    bundle = {_gwlink.snap_field(k): " ".join(gwguard.unit_env(k).split()) for k in _gwlink.BUNDLE_KEYS}
    snap = {
        "bundle": bundle,
        "link_contract": link_contract(config.GW_LINK_CONF),
        "mark_status": mark_status or "",
        "agent_version": config.INSTALLED_VERSION,
        "awg_generation": awglock.generation(),
        # кто бот этого шлюза (username, имя) — сервер ведёт в его чат ссылкой;
        # без своего getMe (сеть на старте) поле пустое, а не выдуманное
        "agent_bot": {"username": str((agent_bot or {}).get("username") or ""),
                      "name": str((agent_bot or {}).get("name") or "")},
        "egress_ok": egress_ok,
        "lan_addr": str(lan_addr or "").strip(),
        # rev ставит клиент по месту в сессии, ts — конверт (время отправки):
        # их значения здесь всё равно перезаписались бы
        "rev": 1,
        "ts": "",
        "boot_id": boot_id(),
    }
    # поле всегда на месте — закрытый список полей не зависит от того, что
    # агент сумел снять; не передали — нули и пустые отпечатки
    cfg = cfg or {}
    sections = _CFG_SECTIONS
    if adapters is not None:
        snap = {("adapters" if k == "agent_bot" else k): (list(adapters) if k == "agent_bot" else v)
                for k, v in snap.items()}
        sections = tuple(s for s in _CFG_SECTIONS if s != "token") + _CFG_SECTIONS_ID1
    snap["cfg"] = {"gen": int(cfg.get("gen") or 0), **{s: str(cfg.get(s) or "") for s in sections}}
    # Единственный вердикт, который едет, и едет по исключению: он объясняет
    # отказ функции, включённой кнопкой на ВПС («доступ между подсетями»).
    # Пусто — функции на этом шлюзе нет, и поля в снимке просто не будет.
    # Везём структуру, а не готовую строку: текст рисует ВПС, и чужой строке
    # на его экране делать нечего.
    if peer_nets is not None:
        ok, missing = peer_nets
        snap["peer_nets"] = {"ok": bool(ok), "missing": list(missing)}
    return snap
