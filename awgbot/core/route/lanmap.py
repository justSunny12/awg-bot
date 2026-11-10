"""lanmap.py — таблица `inet awg_lan_map`: перевод адресов в туннеле локальных
сетей шлюзов в настоящие и обратно (схема и формулы — util/lanspace у агента;
core получает готовые записи и префиксы и рендерит таблицу сам).

Из записей «слот, линк, настоящая подсеть, двойник» собирается одна таблица
(имена цепочек — не ключевые слова nft: «mark», «dstnat», «srcnat» nft 1.0.x
именем цепочки не принимает):

  slot_zone   prerouting, raw — прочий трафик (не из линков слотов и не в
          пространство) уходит первым правилом; зона conntrack по
          неупорядоченной паре сторон пакета: из сети какого слота он пришёл и в адреса какого слота идёт
          (z = 1 + 16·min + max; обе стороны 0 — зона 0, как у всего прочего).
          Без зон одинаковые настоящие адреса за разными шлюзами спорили бы
          не за маршрут, а за запись conntrack: после перевода ответные
          кортежи двух соединений совпадают;
  slot_mark   prerouting, mangle — бит слота по адресу в туннеле ДО перевода:
          маршрутизатор увидит уже настоящий адрес, а он может быть за двумя
          шлюзами сразу. Бит выбирает таблицу слота (`fwmark → lookup 10N`,
          политика маршрутизации, `core/route/policy.py`) — та же, что у зонда резерва;
  twin_dnat   prerouting, dstnat − 10 — зеркало → настоящая подсеть; раньше
          перехвата :53 обвязки хоста (−100), чтобы DNS к адресу в туннеле
          доходил до DNS самой сети;
  twin_snat   postrouting, srcnat − 10 — источник из сети слота, пришедший его
          линком, → его адрес в туннеле: снаружи шлюза сеть видна только так;
  twin_guard  forward, filter − 10 — адрес в туннеле без настоящей подсети
          дальше не идёт; помеченное слоту — только в его линк (лежит линк —
          не к провайдеру).

Применение — атомарная замена (`table; delete table; table {…}` одним
`nft -f`), после проверки `nft -c`; текст равен тексту ⇔ состояние равно
состоянию. Образ — в принятом состоянии (`route.lanmap`): записи, пространство,
префиксы слотов; тот же образ — хост не трогается; пустой — таблица снимается.
Файла в /etc/nftables.d нет: без политики слотов таблица после перезагрузки
была бы половиной механизма — старт core ставит её вместе с политикой, такт
возвращает снесённую (ограждающий ресурс: без неё адреса в туннеле
открываются в никуда).
"""
from __future__ import annotations

import ipaddress
import logging
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Callable, Final, Iterable, Iterator, Sequence

from awgbot.common import timeouts
from awgbot.core.desired import Desired
from awgbot.core.os.gate import Gate
from awgbot.core.os.host import Host
from awgbot.core.route.model import LAN_SLOT_MAX, LanEntry, LanPrefix
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import SHAPES, IfName, Net4

log = logging.getLogger("awgbot.core")

RESOURCE: Final = "route.lanmap"
TABLE_FAMILY: Final = "inet"
TABLE_NAME: Final = "awg_lan_map"
TABLE: Final = f"{TABLE_FAMILY} {TABLE_NAME}"
APPLY_S: Final = timeouts.LOCAL_APPLY / 3
READ_S: Final = timeouts.LOCAL_READ - 1.0


# ── рендер ───────────────────────────────────────────────────────────────────

def zone(a: int, b: int) -> int:
    """Зона conntrack пары сторон {a, b} (0 — не слот): 0 только у {0, 0};
    иначе 1 + 16·min + max — от 2 до 256 для слотов 0…15, пары различаются,
    порядок сторон не важен (ответ получает зону запроса)."""
    a, b = int(a), int(b)
    if a == 0 and b == 0:
        return 0
    return 1 + 16 * min(a, b) + max(a, b)


def _by_slot(entries: Iterable[LanEntry]) -> dict[int, tuple[str, list[LanEntry]]]:
    out: dict[int, tuple[str, list[LanEntry]]] = {}
    for e in sorted(entries, key=lambda x: (int(x.slot), x.twin)):
        out.setdefault(int(e.slot), (e.link, []))[1].append(e)
    return out


def render(entries: Iterable[LanEntry], space: str, prefixes: dict[int, str]) -> str:
    """Полный текст таблицы; записей нет — пусто (таблицы быть не должно).
    prefixes — {слот: его /16 в туннеле}, space — всё пространство (guard).
    Имена цепочек — не ключевые слова nft: «mark» (и «dstnat»/«srcnat») nft
    1.0.x (Ubuntu 22.04) не принимает именем цепочки — синтаксическая ошибка,
    таблица не ставится.
    Порядок правил цепочки slot_zone важен: каждое завершает цепочку (accept),
    поэтому сначала пары «сеть слота A → адреса слота B», потом «из сети
    слота», потом «в адреса слота». Имя линка идёт в текст таблицы в кавычках —
    не по форме — `ValueError`, а не строка правил."""
    slots = _by_slot(entries)
    if not slots:
        return ""
    ids = list(slots)
    for sid in ids:
        if not SHAPES[IfName](slots[sid][0]):
            raise ValueError("имя линка слота не по форме — таблица адресов локальных сетей не собрана")
        if sid not in prefixes:
            raise ValueError(f"у слота {sid} нет префикса в туннеле")
    out = [
        "#!/usr/sbin/nft -f",
        "# awg-bot: адреса в туннеле для локальных сетей шлюзов (таблица awg_lan_map).",
        "# Текст собирает бот из БД и ставит сам — правки руками перезапишутся.",
        f"table {TABLE}",
        f"delete table {TABLE}",
        f"table {TABLE} {{",
    ]
    for sid in ids:
        nets = ", ".join(e.real for e in slots[sid][1])
        out.append(f"    set real{sid} {{ type ipv4_addr; flags interval; elements = {{ {nets} }} }}")
    links = "{ " + ", ".join(f'"{slots[sid][0]}"' for sid in ids) + " }"
    out += ["", "    chain slot_zone {",
            "        type filter hook prerouting priority raw; policy accept;",
            # весь прочий трафик — не из линков слотов и не в пространство —
            # уходит первым же правилом: цепочка стоит на каждом пакете хоста
            f"        iifname != {links} ip daddr != {space} accept",
            "        fib daddr type local accept"]
    for a in ids:
        for b in ids:
            if a != b:
                out.append(f'        iifname "{slots[a][0]}" ip saddr @real{a} ip daddr {prefixes[b]} '
                           f"ct zone set {zone(a, b)} accept")
    for a in ids:
        out.append(f'        iifname "{slots[a][0]}" ip saddr @real{a} ct zone set {zone(a, 0)} accept')
    for b in ids:
        out.append(f"        ip daddr {prefixes[b]} ct zone set {zone(0, b)} accept")
    out += ["    }", "", "    chain slot_mark {",
            "        type filter hook prerouting priority mangle; policy accept;"]
    for sid in ids:
        out.append(f"        ip daddr {prefixes[sid]} meta mark set meta mark or 0x{1 << sid:x}")
    pairs = ", ".join(f"{e.twin} : {e.real}" for sid in ids for e in slots[sid][1])
    out += ["    }", "", "    chain twin_dnat {",
            "        type nat hook prerouting priority dstnat - 10; policy accept;",
            f"        dnat ip prefix to ip daddr map {{ {pairs} }}",
            "    }", "", "    chain twin_snat {",
            "        type nat hook postrouting priority srcnat - 10; policy accept;"]
    for sid in ids:
        link, items = slots[sid]
        back = ", ".join(f"{e.real} : {e.twin}" for e in items)
        out.append(f'        iifname "{link}" snat ip prefix to ip saddr map {{ {back} }}')
    out += ["    }", "", "    chain twin_guard {",
            "        type filter hook forward priority filter - 10; policy accept;",
            f"        ip daddr {space} drop"]
    for sid in ids:
        m = f"0x{1 << sid:x}"
        out.append(f'        meta mark and {m} == {m} oifname != "{slots[sid][0]}" drop')
    out += ["    }", "}"]
    return "\n".join(out) + "\n"


# ── образ ────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Image:
    """Принятый образ таблицы: записи, пространство, префиксы слотов. Пустые
    записи — таблицы быть не должно."""
    entries: tuple[LanEntry, ...] = ()
    space: str = ""
    prefixes: tuple[tuple[int, str], ...] = ()

    def body(self) -> dict[str, Any]:
        return {"entries": [[e.slot, e.link, e.real, e.twin] for e in self.entries], "space": self.space,
                "prefixes": [[s, p] for s, p in self.prefixes]}

    @classmethod
    def of(cls, body: Any) -> "Image":
        if not isinstance(body, dict):
            raise ValueError("образ")
        entries = tuple(LanEntry(int(s), IfName(str(link)), Net4(str(real)), Net4(str(twin)))
                        for s, link, real, twin in body.get("entries") or ())
        prefixes = tuple((int(s), str(p)) for s, p in body.get("prefixes") or ())
        image = cls(entries, str(body.get("space") or ""), prefixes)
        problem(image.entries, image.space, image.prefixes)      # битый образ — ValueError
        return image

    def text(self) -> str:
        return render(self.entries, self.space, dict(self.prefixes))


def problem(entries: Sequence[LanEntry], space: str, prefixes: Sequence[tuple[int, str]]) -> None:
    """Форма образа сверх типов провода: сети — сети, двойник внутри префикса
    своего слота, префикс внутри пространства, у слота один линк, слоты не
    выше предела. Не так — `ValueError` с причиной словом."""
    if entries and not SHAPES[Net4](space):
        raise ValueError("space")
    pref = {}
    for s, p in prefixes:
        if not SHAPES[Net4](p) or s in pref:
            raise ValueError("prefixes")
        pref[s] = p
    space_net = ipaddress.IPv4Network(space) if entries else None
    links: dict[int, str] = {}
    for e in entries:
        if not (1 <= int(e.slot) <= LAN_SLOT_MAX) or not SHAPES[IfName](e.link):
            raise ValueError("entries")
        if not SHAPES[Net4](e.real) or not SHAPES[Net4](e.twin):
            raise ValueError("entries")
        if links.setdefault(int(e.slot), e.link) != e.link:
            raise ValueError("link")
        if int(e.slot) not in pref:
            raise ValueError("prefixes")
        twin, prefix = ipaddress.IPv4Network(e.twin), ipaddress.IPv4Network(pref[int(e.slot)])
        if not twin.subnet_of(prefix):
            raise ValueError("twin")
        if space_net is not None and not prefix.subnet_of(space_net):
            raise ValueError("prefix")


# ── исполнение ───────────────────────────────────────────────────────────────

class Lanmap:
    def __init__(self, host: Host, desired: Desired) -> None:
        self._host: Final = host
        self._desired: Final = desired
        # постановка — до 44 с (чтение и две программы по `APPLY_S`): ожиданию остаётся 10 с класса «применение»
        self._lock: Final = Gate("lanmap", 10.0)
        self._image: Image | None = None
        self._told = ""                            # о каком отказе возврата такт уже написал

    # ── команды ──────────────────────────────────────────────────────────────
    def put(self, entries: tuple[LanEntry, ...], space: Net4, prefixes: tuple[LanPrefix, ...]) -> bool:
        pairs = tuple((int(p.slot), str(p.prefix)) for p in prefixes)
        try:
            problem(entries, str(space), pairs)
        except ValueError as e:
            raise invalid(str(e), "shape") from None
        after = Image(tuple(sorted(entries, key=lambda x: (x.slot, x.twin))), str(space) if entries else "",
                      tuple(sorted(pairs)) if entries else ())
        with self._lock:
            before = self._accepted()
            held = self._desired.get(RESOURCE)
            if after == before:
                if held is None and not after.entries and self._present():
                    # образа ещё нет (переход на core, потерян каталог образов), а таблица в ядре стоит
                    # от прежней жизни: записей нет — снять, и запомнить пустой образ
                    self._desired.put(RESOURCE, after.body(), 1, lambda _held: self._apply(after))
                    self._image = after
                    return True
                return False
            self._desired.put(RESOURCE, after.body(), (held.gen if held is not None else 0) + 1,
                              lambda _held: self._apply(after))
            self._image = after
            return True

    def present(self) -> bool:
        return self._present()

    # ── старт, такт ──────────────────────────────────────────────────────────
    def restore(self) -> None:
        """Старт core: таблица образа — в ядро (файла загрузки у неё нет)."""
        self._return("при старте", wait=True)

    def check(self) -> None:
        """Такт: таблицу снесли — вернуть. Образ пустой — чужую не трогаем."""
        self._return("тактом", wait=False)

    @contextmanager
    def _held(self, wait: bool) -> Iterator[bool]:
        """Замок: старту — с ожиданием, такту — если свободен (иначе `False`)."""
        if wait:
            with self._lock:
                yield True
        else:
            with self._lock.idle() as free:
                yield free

    def _return(self, when: str, *, wait: bool) -> None:
        with self._held(wait) as free:
            if not free:
                return                                  # такт: замок у команды — следующим кругом
            image = self._accepted()
            if not image.entries:
                return
            try:
                if not self._present():
                    log.warning("таблицы адресов в туннеле %s в ядре нет — возвращаю %s", TABLE, when)
                    self._apply(image)
                self._told = ""
            except ApiError as e:
                said = f"{e.name} {e.data!r}"
                if said != self._told:                  # один и тот же отказ — не каждую минуту
                    log.warning("таблица адресов в туннеле не возвращена %s: %s", when, said)
                self._told = said

    # ── образ и хост ─────────────────────────────────────────────────────────
    def _accepted(self) -> Image:
        if self._image is None:
            held = self._desired.get(RESOURCE)
            try:
                self._image = Image() if held is None else Image.of(held.body)
            except (ValueError, TypeError):
                log.error("принятый образ таблицы адресов в туннеле не читается — считаю, что его нет")
                self._image = Image()
        return self._image

    def _apply(self, image: Image) -> None:
        text = image.text()
        if not text:
            self._host.run(["nft", "delete", "table", TABLE_FAMILY, TABLE_NAME], timeout=APPLY_S, ok=(0, 1))
            log.info("таблица %s снята", TABLE)
            return
        data = text.encode("utf-8")
        self._host.run(["nft", "-c", "-f", "-"], timeout=APPLY_S, stdin=data)   # проверка: отказ — словами nft, хост не тронут
        self._host.run(["nft", "-f", "-"], timeout=APPLY_S, stdin=data)
        log.info("таблица %s поставлена: подсетей %d", TABLE, len(image.entries))

    def _present(self) -> bool:
        done = self._host.run(["nft", "list", "tables"], timeout=READ_S)
        return f"table {TABLE}" in done.out.splitlines()


def check_shapes(entries: Iterable[LanEntry], space: str, prefixes: dict[int, str],
                 refuse: Callable[[str], Exception]) -> None:
    """Для исполнителя вне core (гость): та же проверка формы, отказ — его исключением."""
    try:
        problem(tuple(entries), space, tuple(prefixes.items()))
    except ValueError as e:
        raise refuse(f"таблица адресов в туннеле: значение не по форме ({e})") from None
