"""acct.py — учёт РФ-трафика: таблица счётчиков `inet awg_bot_acct`.

Сколько байт сервер прогнал между туннелем пользователей и линками шлюзов, то
есть выпустил в интернет с российского адреса шлюза: в целом и по каждому
устройству. Отдельная таблица nft без единого вердикта: цепочка на хуке
forward с `policy accept` сразу после файервола (`priority filter + 10`) и
правила-счётчики: четыре по пользователям (общие и по устройствам) и, при
паре резерва, два транзитных `rfp_up`/`rfp_dn` — трафик второго сервера с
линка пары в линки слотов и обратно (РФ-доступ через второй сервер; линк пары
у просящего — ещё и РФ-линк). Почему не в `awg_bot_guard`: там первым стоит
`ct state established accept` (счётчик рядом видел бы только первый пакет
соединения), а сама таблица пересоздаётся через `delete table` при каждой
постановке и обнуляла бы показания.

Что попадает в счётчики — по построению, без отдельных исключений: `saddr` из
подсетей пользователей (основная и подсеть переезда), `oifname` — линк, `daddr`
не частный; обратно зеркально. Доступ администратора к локальным подсетям
(частный `daddr`), доступ между подсетями (`saddr` не из подсети
пользователей), канал линка (не forward), аплинк шлюза (уходит в WAN, не в
линк) — мимо.

Разбивка по устройствам — именованные счётчики `d<id>_up`/`d<id>_dn` и две
объектные карты «адрес → счётчик»: счётчик привязан к id устройства, смена
хозяина адреса и перезапись цепочки его не обнуляют. Показания только
читаются (`list`), никогда не сбрасываются: дельты считает агент по своим
базам и поколению таблицы.

Состав называет агент параметрами (линки, подсети, адрес второго сервера,
устройства); текст рендерится здесь. Статика (наборы, цепочка, правила)
переписывается, только когда изменилась с последней постановки этим процессом,
таблицы нет или правил в цепочке не столько; счётчики и карты — по разнице с
прочитанным. Принятого образа на диске у таблицы нет и такт её не сверяет:
после перезагрузки её заново ставит ближайший опрос агента, и новое поколение
начинает счёт с нуля.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Final, Sequence

from awgbot.common import timeouts
from awgbot.core.fw._res import ACCT as TABLE_NAME
from awgbot.core.fw._res import FAMILY
from awgbot.core.fw.model import (ACCT_DN, ACCT_NAME, ACCT_NAMES, ACCT_PAIR_RULES, ACCT_RFP_DN, ACCT_RFP_UP, ACCT_RULES,
                                  ACCT_UP, AcctDevice, AcctImage)
from awgbot.core.fw.nftjson import ABSENT, elem_str, listing, output_failed
from awgbot.core.os.gate import Gate
from awgbot.core.os.host import Done, Host, tail
from awgbot.proto.errors import ApiError

TABLE: Final = f"{FAMILY} {TABLE_NAME}"
CHAIN: Final = "forward"
SET_CLIENTS: Final = "clients4"
SET_PRIVATE: Final = "private4"
MAP_UP: Final = "rf_dev_up"
MAP_DN: Final = "rf_dev_dn"
PAIR_IF: Final = "awgpair"
# тот же список, что PRIVATE_NETS обвязки шлюза (install/routing-gw-setup.sh)
PRIVATE_NETS: Final = ("10.0.0.0/8", "100.64.0.0/10", "169.254.0.0/16", "172.16.0.0/12", "192.168.0.0/16")
# программе — меньше класса операции: отказ успевает уйти ответом; таблицы нет — вторая программа
# (перечень таблиц) в том же классе
READ_S: Final = (timeouts.LOCAL_READ - 1.0) / 2
# постановка: треть класса — ожидание замка, в остальное укладываются чтение, проверка и загрузка
APPLY_S: Final = timeouts.LOCAL_APPLY / 4


def is_device_counter(name: str) -> bool:
    """d<ID>_up — счётчик устройства (парный d<ID>_dn — по имени)."""
    return name.startswith("d") and name.endswith("_up")


def counter_names(device_id: int) -> tuple[str, str]:
    return f"d{int(device_id)}_up", f"d{int(device_id)}_dn"


def rules_count(pair_peer4: str = "") -> int:
    return ACCT_RULES + (ACCT_PAIR_RULES if pair_peer4 else 0)


def ifs(names: Sequence[str]) -> str:
    """Список имён интерфейсов литералом набора: { "awg0", "awglink" }."""
    return "{ " + ", ".join(f'"{n}"' for n in names) + " }"


def render_static(links: Sequence[str], subnets: Sequence[str], pair_peer4: str = "") -> str:
    """Неизменяемая при опросе часть: таблица, наборы, цепочка и правила. Без
    `delete table`: именованные счётчики и карты переживают `flush chain`.
    `pair_peer4` — адрес второй стороны в линке пары: ещё два счётчика транзита."""
    links = [str(x) for x in links if x]
    subs = list(dict.fromkeys(str(n) for n in subnets))
    priv = ", ".join(PRIVATE_NETS)
    lines = [f"add table {TABLE}",
             f"add set {TABLE} {SET_CLIENTS} {{ type ipv4_addr; flags interval; }}",
             f"flush set {TABLE} {SET_CLIENTS}"]
    if subs:
        lines.append(f"add element {TABLE} {SET_CLIENTS} {{ {', '.join(subs)} }}")
    lines += [f"add set {TABLE} {SET_PRIVATE} {{ type ipv4_addr; flags interval; }}",
              f"flush set {TABLE} {SET_PRIVATE}",
              f"add element {TABLE} {SET_PRIVATE} {{ {priv} }}",
              f"add map {TABLE} {MAP_UP} {{ type ipv4_addr : counter; }}",
              f"add map {TABLE} {MAP_DN} {{ type ipv4_addr : counter; }}",
              f"add counter {TABLE} {ACCT_UP}",
              f"add counter {TABLE} {ACCT_DN}",
              f"add counter {TABLE} {ACCT_RFP_UP}",
              f"add counter {TABLE} {ACCT_RFP_DN}",
              f"add chain {TABLE} {CHAIN} {{ type filter hook forward priority filter + 10; policy accept; }}",
              f"flush chain {TABLE} {CHAIN}"]
    if links and subs:
        all_ifs = ifs(links)
        lines += [
            f"add rule {TABLE} {CHAIN} oifname {all_ifs} ip saddr @{SET_CLIENTS} ip daddr != @{SET_PRIVATE} counter name \"{ACCT_UP}\"",
            f"add rule {TABLE} {CHAIN} oifname {all_ifs} ip saddr @{SET_CLIENTS} ip daddr != @{SET_PRIVATE} counter name ip saddr map @{MAP_UP}",
            f"add rule {TABLE} {CHAIN} iifname {all_ifs} ip daddr @{SET_CLIENTS} ip saddr != @{SET_PRIVATE} counter name \"{ACCT_DN}\"",
            f"add rule {TABLE} {CHAIN} iifname {all_ifs} ip daddr @{SET_CLIENTS} ip saddr != @{SET_PRIVATE} counter name ip daddr map @{MAP_DN}",
        ]
        if pair_peer4:
            links_only = [x for x in links if x != PAIR_IF]
            if links_only:
                lo = ifs(links_only)
                lines += [
                    f"add rule {TABLE} {CHAIN} iifname \"{PAIR_IF}\" oifname {lo} ip saddr {pair_peer4} ip daddr != @{SET_PRIVATE} counter name \"{ACCT_RFP_UP}\"",
                    f"add rule {TABLE} {CHAIN} iifname {lo} oifname \"{PAIR_IF}\" ip daddr {pair_peer4} ip saddr != @{SET_PRIVATE} counter name \"{ACCT_RFP_DN}\"",
                ]
    return "\n".join(lines) + "\n"


def render_devices(state: AcctImage | None, devices: Sequence[tuple[int, str]]) -> str:
    """Дифф состава счётчиков и карт против прочитанного. Новое устройство —
    два `add counter` и элемент в обе карты; ушедшее — сначала элементы, потом
    счётчики (карта ссылается на счётчик); адрес сменился — перевставка."""
    st = state or AcctImage(0, 0, {}, {}, {})
    want: dict[str, tuple[int, str]] = {}          # имя счётчика ↑ → (id, адрес)
    for dev_id, addr in devices:
        want[counter_names(dev_id)[0]] = (int(dev_id), str(addr))
    have_up = {v: k for k, v in st.up.items()}     # имя счётчика → адрес
    have_dn = {v: k for k, v in st.dn.items()}
    lines: list[str] = []
    removed: dict[str, set[str]] = {MAP_UP: set(), MAP_DN: set()}     # элементы, уже снятые в этом скрипте

    def drop(mapname: str, addr: str) -> None:
        if addr not in removed[mapname]:
            removed[mapname].add(addr)
            lines.append(f"delete element {TABLE} {mapname} {{ {addr} }}")

    # ушедшие: по любому следу в ядре (счётчик или элемент карты)
    stale = {n for n in list(st.counters) + list(have_up) + list(have_dn)
             if is_device_counter(n) and n not in want}
    for up_name in sorted(stale):
        dn_name = up_name[:-3] + "_dn"
        if up_name in have_up:
            drop(MAP_UP, have_up[up_name])
        if dn_name in have_dn:
            drop(MAP_DN, have_dn[dn_name])
        if up_name in st.counters:
            lines.append(f"delete counter {TABLE} {up_name}")
        if dn_name in st.counters:
            lines.append(f"delete counter {TABLE} {dn_name}")
    for up_name, (dev_id, addr) in sorted(want.items()):
        dn_name = counter_names(dev_id)[1]
        if up_name not in st.counters:
            lines.append(f"add counter {TABLE} {up_name}")
        if dn_name not in st.counters:
            lines.append(f"add counter {TABLE} {dn_name}")
        for name, mapping, have, mapname in ((up_name, st.up, have_up, MAP_UP),
                                             (dn_name, st.dn, have_dn, MAP_DN)):
            cur_addr = have.get(name)
            if cur_addr == addr:
                continue
            if cur_addr is not None:
                drop(mapname, cur_addr)
            if mapping.get(addr) not in (None, name):
                # адрес перешёл к другому устройству — элемент старого хозяина снять
                drop(mapname, addr)
            lines.append(f"add element {TABLE} {mapname} {{ {addr} : \"{name}\" }}")
    return ("\n".join(lines) + "\n") if lines else ""


def parse(doc: Any) -> AcctImage | None:
    """Разбор `nft -j list table`: handle таблицы, байты счётчиков, элементы
    карт, число правил. None — таблицы в документе нет. Имя длиннее `ACCT_NAME`
    — не наше (счётчик завели руками): в ответ не идёт, и разница его не снимет."""
    handle, rules, seen_table = 0, 0, False
    counters: dict[str, int] = {}
    up: dict[str, str] = {}
    dn: dict[str, str] = {}
    items = doc.get("nftables") if isinstance(doc, dict) else None
    for item in items or []:
        if not isinstance(item, dict):
            continue
        body = next((item[k] for k in ("table", "counter", "map", "rule") if isinstance(item.get(k), dict)), None)
        if body is None:
            continue
        if "table" in item and body.get("name") == TABLE_NAME:
            seen_table = True
            handle = int(body.get("handle") or 0)
        elif "counter" in item and body.get("table") == TABLE_NAME:
            name = str(body.get("name") or "")
            if 0 < len(name) <= ACCT_NAME:
                counters[name] = int(body.get("bytes") or 0)
        elif "map" in item and body.get("table") == TABLE_NAME:
            target = up if body.get("name") == MAP_UP else dn if body.get("name") == MAP_DN else None
            if target is None:
                continue
            for el in body.get("elem") or []:
                key, name = "", ""
                if isinstance(el, list) and len(el) == 2:
                    key, name = elem_str(el[0]), str(el[1])
                elif isinstance(el, dict) and isinstance(el.get("elem"), dict):
                    inner = el["elem"]
                    key, name = elem_str(inner.get("val")), str(inner.get("val_obj") or inner.get("obj") or "")
                if key and len(name) <= ACCT_NAME:
                    target[key] = name
        elif "rule" in item and body.get("table") == TABLE_NAME:
            rules += 1
    return AcctImage(handle, rules, counters, up, dn) if seen_table else None


class Acct:
    def __init__(self, host: Host) -> None:
        self._host: Final = host
        self._gate: Final = Gate("fw.acct")
        self._static = ""                        # отпечаток статики последней постановки этим процессом

    # ── команды ──────────────────────────────────────────────────────────────
    def get(self) -> AcctImage | None:
        """Таблица со слов ядра; None — её нет. Отказ nft — отказ, а не «нет»: по
        «нет» агент счёл бы счётчики обнулёнными."""
        done = self._host.run(["nft", "-j", "list", "table", FAMILY, TABLE_NAME], timeout=READ_S, ok=range(256))
        if done.code != 0:
            if done.code == ABSENT and not self._listed():
                return None
            raise _failed("list", done)
        try:
            image = parse(json.loads(done.out or "{}"))
        except (ValueError, TypeError, AttributeError):
            raise output_failed() from None
        if image is None:                        # код 0, а таблицы в ответе нет — ответ не тот, а не «таблицы нет»
            raise output_failed()
        if max(len(image.counters), len(image.up), len(image.dn)) > ACCT_NAMES:
            raise ApiError("limit", {"why": "counters", "max": ACCT_NAMES})
        return image

    def put(self, links: Sequence[str], subnets: Sequence[str], pair_peer4: str | None,
            devices: Sequence[AcctDevice]) -> bool:
        """Привести таблицу к названному составу; было ли что писать. Нет линков —
        учёта нет, ядро не трогается. Текст сначала проверяется (`nft -c`):
        отвергнутый до ядра не доходит, таблица прежняя."""
        if not links:
            return False
        pair = str(pair_peer4 or "")
        # чтение, разница и постановка — одним куском: две команды разом сняли бы один элемент карты дважды
        with self._gate:
            state = self.get()
            static = render_static(links, subnets, pair)
            digest = hashlib.sha256(static.encode()).hexdigest()
            script = ""
            if state is None or digest != self._static or state.rules != rules_count(pair):
                script += static
            script += render_devices(state, [(d.id, d.addr) for d in devices])
            if not script:
                return False
            self._nft(["-c", "-f", "-"], script, "check")
            self._nft(["-f", "-"], script, "load")
            self._static = digest
            return True

    # ── хост ─────────────────────────────────────────────────────────────────
    def _listed(self) -> bool:
        """Стоит ли таблица учёта в перечне таблиц ядра. nft отвечает одним кодом и на «таблицы
        нет», и на отказ по существу: «нет» — только когда перечень прочитан и её в нём нет, иначе
        по «нет» агент счёл бы счётчики обнулёнными. Перечень не прочитан — «есть»: чтение — отказ."""
        try:
            doc = listing(self._host, ["list", "tables"], READ_S)
        except ApiError:
            return True
        if doc is None:
            return True
        return any(isinstance(x, dict) and isinstance(x.get("table"), dict) and x["table"].get("family") == FAMILY
                   and x["table"].get("name") == TABLE_NAME for x in doc)

    def _nft(self, args: list[str], script: str, why: str) -> None:
        done = self._host.run(["nft", *args], timeout=APPLY_S, stdin=script.encode("ascii"), ok=range(256))
        if done.code != 0:
            raise _failed(why, done)


def _failed(why: str, done: Done) -> ApiError:
    """nft отказал: `failed{why, program, code, detail}` — `detail` хвостом его вывода."""
    return ApiError("failed", {"why": why, "program": "nft", "code": done.code, "detail": tail(done.err or done.out)})
