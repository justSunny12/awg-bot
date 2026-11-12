"""_sync.py — адреса в туннеле: сверка таблицы `inet awg_lan_map` вместе с таблицами
и правилами слотов, такт живости и старт.

Адресам в туннеле РФ-доступ не указ (шапка `_space`): таблица и политика слотов
ставятся, пока у слотов есть подсети, при любом состоянии выключателя
РФ-доступа и его рубильника."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from awgbot.agent.slots.lanmap._space import LANMAP_ERROR_KEY, LANMAP_TEXT_KEY
from awgbot.agent.slots.link._ports import HostError, HostUnavailable, log

if TYPE_CHECKING:
    from awgbot.agent.slots.lanmap.ops import LanMap


def log_once(m: LanMap, key: str, err: str, fmt: str, *args: Any) -> None:
    """Тот же отказ каждые 10 тактов — в журнал один раз, до смены причины."""
    seen = m.errs
    if err and seen.get(key) != err:
        log.warning(fmt, *args, err)
    seen[key] = err


def ensure(m: LanMap, slot_policy: bool = True) -> bool:
    """Таблицы и правила слотов с подсетями — независимо от РФ-доступа
    (доступ админа к сетям от него не зависит), MSS-кламп в их линки и
    таблица awg_lan_map. slot_policy=False — политику слотов в этот такт
    уже утвердил РФ-доступ (ensure_policy), второй раз не надо. Таблицу
    ставит исполнитель по образу (на хосте — core: тот же образ хост не
    трогает, снесённую возвращает его такт); без записей — снимает. Отказ
    установки — причина в state (карточка слота, замечание при запуске).
    False — что-то не поставлено."""
    host, lan = m.p.host, m.p.lan
    with host.mutation_lock():
        entries = m.entries()
        ok = True
        if slot_policy:
            for sid, link in sorted({(e.slot, e.link) for e in entries}):
                try:
                    host.ensure_slot_policy(sid, link, m.p.nb.slot_route_via(sid))
                    host.ensure_mss_clamp(link)
                    m.log_once(f"slot{sid}", "", "")
                except HostError as e:
                    ok = False
                    m.log_once(f"slot{sid}", str(e),
                               "адреса в туннеле: политика слота %s (%s) не поставлена: %s", sid, link)
        sp = lan.space()
        prefixes = {e.slot: str(lan.slot_prefix(e.slot, sp)) for e in entries}
        # текст — для state (lan_map_up: записи есть) и для сверки с прежним; ставит
        # таблицу исполнитель (на хосте — core) по образу, тот же образ хост не трогает
        text = host.lanmap_render(entries, str(sp), prefixes)
        try:
            changed = host.lanmap_put(entries, str(sp), prefixes)
        except HostUnavailable as e:
            if text:
                m.log_once("table", _prefixed(m, str(e)), "адреса в туннеле: таблица %s не поставлена: %s",
                           host.lanmap_table())
                m.store.put(LANMAP_ERROR_KEY, str(e)[:300])
                return False
            changed = False                                # nft нет — и таблицы нет: не ошибка
        except HostError as e:
            m.log_once("table", _prefixed(m, str(e)), "адреса в туннеле: таблица %s не поставлена: %s",
                       host.lanmap_table())
            m.store.put(LANMAP_ERROR_KEY, str(e)[:300])
            return False
        m.table_ok()
        if text != (m.store.get(LANMAP_TEXT_KEY) or ""):
            m.store.put(LANMAP_TEXT_KEY, text)
        if changed:
            log.info("адреса в туннеле: таблица %s — %s", host.lanmap_table(),
                     f"подсетей {len(entries)}" if text else "снята")
        return ok


def table_ok(m: LanMap) -> None:
    """Таблица в желаемом состоянии: прежний отказ — из state и журнала прочь."""
    m.log_once("table", "", "")
    if m.store.get(LANMAP_ERROR_KEY):
        m.store.put(LANMAP_ERROR_KEY, "")


def tick(m: LanMap, slot_policy: bool = True) -> None:
    """Такт живости: первый и каждый 10-й — сверка таблицы (дешёвая: текст
    против state и список таблиц ядра); события — правка подсетей, снятие
    слота, старт — сверяют сами."""
    n = m.ticks + 1
    m.ticks = n
    if n % 10:
        return
    try:
        m.ensure(slot_policy=slot_policy)
    except Exception as e:                            # noqa: BLE001
        log.warning("адреса в туннеле: сверка на такте: %s", e)


def up(m: LanMap) -> bool:
    """Таблица с записями стоит: текст поставлен без отказа и есть в ядре."""
    if not m.store.get(LANMAP_TEXT_KEY) or m.store.get(LANMAP_ERROR_KEY):
        return False
    try:
        return m.p.host.lanmap_present()
    except HostError:
        return False


def _prefixed(m: LanMap, error: str) -> str:
    """Многострочный ответ nft — каждой строке свой префикс журнала: journald
    кладёт запись построчно, а подсказка карточки ищет строки по префиксу
    (`notices.lanmap.lan_map_failed_line`)."""
    lines = str(error).splitlines() or [""]
    return ("\n" + m.p.host.lanmap_log_prefix() + " ").join(lines)
