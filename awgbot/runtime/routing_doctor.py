"""
routing_doctor.py — послойная проверка тракта условной маршрутизации.

Зачем отдельный инструмент. Отказы этой фичи выглядят одинаково («не тот адрес»
или «интернет отвалился»), а причин у них штук десять на трёх слоях: ВПС,
линк-туннель, сам шлюз. Разбирать это по логам бота нельзя —
бот видит только свой слой. Поэтому проверка идёт снизу вверх, и КАЖДЫЙ слой
докладывает отдельно: первый упавший и есть место ремонта.

Ничего не чинит и не меняет — только читает. Запускать можно в любой момент,
включая момент отказа.
"""
from __future__ import annotations

import sys
import time

from awgbot.common import config, settings
from awgbot.infra import routing

_OK, _BAD, _WARN = "  ок  ", " СБОЙ ", " ??? "

# Протухший хендшейк. WireGuard пересогласуется через REKEY_AFTER_TIME (120 с) и
# считает сессию негодной после REJECT_AFTER_TIME (180 с). Берём с запасом:
# короткий провал связи не должен краснить исправный линк, а вот минуты молчания
# при работающем keepalive — это уже не «может быть», а «та сторона не отвечает».
_STALE_HANDSHAKE = 300


def _line(mark: str, title: str, detail: str = "") -> None:
    print(f"[{mark}] {title}" + (f"\n         {detail}" if detail else ""))


def _probe_layers() -> list[tuple[str, str, str]]:
    """Слои снизу вверх. Возвращает (метка, заголовок, подробность)."""
    out: list[tuple[str, str, str]] = []

    # ── 0. включена ли фича вообще ──
    if not config.ROUTING_GW_INTERFACE:
        return [(_WARN, "Фича спит: gw_interface пуст",
                 "Это штатное состояние, если РФ-доступ не нужен.")]
    out.append((_OK, f"Интерфейс линка: {config.ROUTING_GW_INTERFACE}", ""))

    # ── 1. обвяз на месте ──
    ok, why = routing.self_check(force=True)
    out.append((_OK if ok else _BAD, "Обвяз хоста (nftables/ip/dnsmasq)", why))
    if not ok:
        out.append((_WARN, "Дальше не проверяем", "Сначала почини обвяз."))
        return out

    # ── 2. линк поднят ──
    age = routing.link_handshake_age()
    peer = routing.link_peer_address()
    if age is None:
        out.append((_BAD, "Линк до шлюза", "Интерфейс не отвечает или пира нет."))
    elif age > _STALE_HANDSHAKE:
        # Раньше здесь было безусловное «Линк поднят» — зелёным, лишь бы хендшейк
        # вообще существовал. Трёхчасовой хендшейк при REJECT_AFTER_TIME в 180 с
        # означает мёртвый линк, а слой докладывал, что всё хорошо, и внимание
        # уезжало на шлюз. Возраст сам по себе плохая мера живости (потому рядом
        # и стоит зонд), но ПРОТУХШИЙ хендшейк — уже не «может быть», а факт:
        # туннель не пересогласуется, значит с той стороны никто не отвечает.
        out.append((_BAD, f"Линк молчит: хендшейку {age} с",
                    f"Пересогласование идёт каждые ~2 минуты, значит сторона "
                    f"шлюза не отвечает. Чинить НА ШЛЮЗЕ: поднят ли интерфейс "
                    f"(awg-quick up), доходит ли он до нас. Адрес шлюза в линке: "
                    f"{peer or 'не определён'}"))
    else:
        out.append((_OK, f"Линк поднят, хендшейку {age} с",
                    f"Адрес шлюза в линке: {peer or 'не определён'}"))

    # ── 3. постоянная обвязка — ДО зонда ──
    # Порядок принципиален: зонд ходит по метке, то есть через эту самую
    # таблицу. Проверять её после зонда бессмысленно — а раньше здесь было
    # хуже: зонд сам доводил обвязку, и «ip rule есть» означало лишь, что его
    # только что создали. Отсутствие правила не обнаруживалось никогда.
    tbl = routing.table_route()
    out.append((_OK if tbl else _BAD,
                f"Маршрут в таблице {config.ROUTING_TABLE}: {tbl or 'НЕТ'}",
                "" if tbl else "Помеченному трафику некуда идти."))
    rule = routing.rule_present()
    out.append((_OK if rule else _BAD,
                f"ip rule по метке (постоянная обвязка): {'есть' if rule else 'НЕТ'}",
                "" if rule else "Метка никуда не ведёт — таблица не выбирается."))
    # Без клампа отказ обманчив: пинг и DNS ходят (пакеты мелкие), а страницы
    # не грузятся — путь на шлюз инкапсулирован дважды.
    clamp = routing.mss_clamp_present()
    out.append((_OK if clamp else _BAD,
                f"MSS-кламп на {config.ROUTING_GW_INTERFACE}",
                "" if clamp else "Без него мелкие пакеты ходят, а страницы не грузятся."))

    # ── 4. САМОЕ ВАЖНОЕ: ходит ли трафик НАРУЖУ через шлюз ──
    # Именно тут расходятся «туннель поднят» и «трафик проходит»: у шлюза может
    # быть жив туннель и лежать аплинк — тогда пункт 2 зелёный, а интернета у
    # пользователей нет.
    target = "77.88.8.8"
    verdict = routing.probe_gateway(target)   # TCP с меткой — путь пользователей
    if verdict == routing.PROBE_OK:
        # Задержку показываем всегда: «медленно» и «мёртво» снаружи неотличимы,
        # а чинятся по-разному. Сотни миллисекунд на этом пути — обычно признак
        # того, что туннель на шлюзе считается в userspace, а не ядром.
        ms = routing.last_probe_latency_ms()
        slow = ms is not None and ms > 800
        out.append((_WARN if slow else _OK,
                    f"Через шлюз проходит наружу ({target}), {ms} мс"
                    if ms is not None else f"Через шлюз проходит наружу ({target})",
                    "Медленно. На шлюзе туннель в userspace (amneziawg-go)? "
                    "Модуль ядра убирает и задержку, и её скачки." if slow else ""))
    elif not (tbl and rule):
        # Обвязки нет — значит зонд не дошёл даже до шлюза, и его вердикт не про
        # шлюз. Назвать это отказом шлюза значило бы отправить чинить не туда.
        out.append((_WARN, "Проходимость шлюза не проверена",
                    "Сначала маршрут и ip rule: без них зонд идёт не тем путём."))
    elif verdict == routing.PROBE_NO_PATH:
        # Называем ИСТОЧНИК: чаще всего дело именно в нём — шлюз маскарадит
        # подсеть пользователей, а зонд идёт с адреса линка, и без маскарада для
        # него пакеты уходят наружу с немаршрутизируемым адресом.
        src = routing.probe_source() or "?"
        out.append((_BAD, "Шлюз отвечает, но интернета за ним нет",
                    f"Зонд идёт с адреса {src}. Проверь НА ШЛЮЗЕ, что он "
                    f"маскарадится: iptables -t nat -L POSTROUTING -n. "
                    f"Дальше — аплинк и ip_forward."))
    else:
        out.append((_BAD, "Шлюз не отвечает вовсе",
                    "Чинить ЛИНК: awg-quick, порт, endpoint, firewall."))

    # ── 5. рубильник ──
    # Снятым он бывает законно: так и выглядит деградация.
    hook = routing.hook_present()
    out.append((_OK if hook else _WARN,
                f"Рубильник маркировки (хук в PREROUTING): {'включён' if hook else 'снят'}",
                "" if hook else "Снят — бот считает шлюз непроходимым."))

    # ── 6. наборы ──
    sets = routing.list_sets()
    base = routing.base_set()
    if base not in sets:
        out.append((_WARN, f"Набора общего списка ({base}) нет",
                    "Никому не разрешён режим — или реконсиляция не отработала."))
    learned = [base] if base in sets else []
    learned += sorted(n for n in sets if n.startswith(config.ROUTING_SET_USER_PREFIX)
                      and n[len(config.ROUTING_SET_USER_PREFIX):].isdigit())
    for name in learned:
        n = routing.set_count(name)
        out.append((_OK if n else _WARN, f"Набор {name}: {n} записей",
                    "" if n else "Пустой набор ⇒ по нему на шлюз не идёт ничего: резолвер ещё не "
                                 "отвечал на домены списка либо не может писать в набор."))

    # ── 7. учёт РФ-трафика — только чтение ──
    out += _probe_rf_acct()
    return out


def _mb(n: int) -> str:
    """Мегабайты, две цифры после запятой, округление вверх, разряды пробелом
    Целочисленно: плавающая точка на границе давала лишнюю
    сотую."""
    hundredths = -(-int(n) // 10_000)
    from awgbot.util.textfmt.base import NBSP_THIN
    return f"{hundredths // 100:,}".replace(",", NBSP_THIN) + f".{hundredths % 100:02d} МБ"


def _probe_rf_acct(pause: float = 3.0) -> list[tuple[str, str, str]]:
    """Слой учёта: два чтения с паузой — растёт ли итог прямо сейчас."""
    from awgbot.infra import rfacct
    try:
        acct = rfacct.read()
    except rfacct.AcctError as e:
        return [(_WARN, "Учёт РФ-трафика: не читается", str(e))]
    if acct is None:
        return [(_WARN, "Учёт РФ-трафика: таблицы awg_bot_acct нет",
                 f"Её создаёт первый опрос трафика бота (раз в "
                 f"{settings.get_int('app.scheduler.traffic_poll_minutes', 5)} мин).")]
    n_dev = sum(1 for k in acct.counters if rfacct.is_device_counter(k))
    up = acct.counters.get(rfacct.COUNTER_UP, 0)
    dn = acct.counters.get(rfacct.COUNTER_DN, 0)
    grow = ""
    if pause > 0:
        time.sleep(pause)
        try:
            again = rfacct.read()
        except rfacct.AcctError:
            again = None
        if again is not None:
            d = (again.counters.get(rfacct.COUNTER_UP, 0) + again.counters.get(rfacct.COUNTER_DN, 0)) - (up + dn)
            grow = f"; за {pause:g} с итог " + (f"вырос на {_mb(d)}" if d > 0 else "не изменился")
    # неполная цепочка — не отказ тракта: трафик идёт, опрос перепишет правила
    from awgbot.bot.texts.fmt import plural_ru
    # при паре серверов правил на два больше (транзит второго сервера): есть ли пара, диагностика не знает —
    # полной считается цепочка любого из двух составов
    plain, paired = rfacct.rules_count(), rfacct.rules_count("пара")
    whole = acct.rules in (plain, paired)
    return [(_OK if whole else _WARN,
             f"Учёт РФ-трафика: {n_dev} {plural_ru(n_dev, 'устройство', 'устройства', 'устройств')}, "
             f"↑ {_mb(up)}, ↓ {_mb(dn)} с перезагрузки сервера или пересоздания таблицы{grow}",
             "" if whole else
             f"Правил в цепочке {acct.rules}, ждём {plain} (при паре серверов — {paired}) — ближайший опрос перепишет.")]


def main() -> int:
    print("Диагностика РФ-доступа. Слои снизу вверх;")
    print("первый СБОЙ — и есть место ремонта.\n")
    bad = 0
    try:
        for mark, title, detail in _probe_layers():
            _line(mark, title, detail)
            bad += mark == _BAD
    except routing.RoutingError as e:
        _line(_BAD, "Проверка сорвалась", str(e))
        return 2
    print()
    print("Отказов не найдено." if not bad else f"Отказов: {bad}. Чини первый сверху.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
