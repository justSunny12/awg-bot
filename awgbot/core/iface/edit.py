"""edit.py — правка интерфейса: пиры, второй адрес, возврат стёртых пиров, перезапуск, шаг старта.

У интерфейса сервера каждая запись — модель, затем файл целиком из неё (`store.render`);
ядро приводится к файлу без перезапуска интерфейса — живые соединения не рвутся. Ядро не
приняло — прежние модель и файл на месте и в ядре, отказ. Файл, разошедшийся с моделью
(дописали руками), пересобирается той же записью; значения секции `[Interface]` файла к
этому времени уже в модели (её чтение переносит их, `access.py`), так что пересборка
снимает только строки вне модели. Прочие интерфейсы (линки, аплинк шлюза, клоны зоны)
правятся файлом, как прежде: новый текст — подменой, прежний — рядом.

Перед перезапуском и на своём старте служба хоста пересобирает файл интерфейса сервера из
модели; на старте, до пересборки, секция `[Interface]` файла и пиры файла, которых нет в
модели (дописаны, пока служба хоста стояла), принимаются в модель — пиры по правилу
`peer_put`, их судьбу решает сверка агента.
"""
from __future__ import annotations

import logging
from typing import Final

from awgbot.common import timeouts
from awgbot.core.iface import conf, store
from awgbot.core.iface._res import LINK_NAME
from awgbot.core.iface.access import READ_S, Confs
from awgbot.core.iface.model import Peer
from awgbot.core.os.host import read_failed
from awgbot.proto.errors import ApiError, invalid
from awgbot.proto.types import IfAddr4

log = logging.getLogger("awgbot.core")

QUICK_S: Final = timeouts.LOCAL_SCRIPT / 2 - 5.0  # вниз и вверх — в класс «скрипт»
RESTART_WAIT_S: Final = 5.0                       # перезапуск: вниз и вверх занимают класс «скрипт» почти целиком
_ANY: Final = frozenset(range(256))


class Edit:
    def __init__(self, confs: Confs) -> None:
        self._c: Final = confs

    # ── пиры ────────────────────────────────────────────────────────────────
    def peer_put(self, iface: str, peer: Peer) -> bool:
        with self._c.lock(iface):
            model = self._c.model(iface)
            if model is not None:
                ip = store.peer_ip(model.nets(), tuple(peer.ips))
                if ip is None:
                    raise invalid("peer", "ips")
                if model.has(peer.pub):
                    self._settle(iface, model, peer.pub, want=True)
                    return False
                self._swap(iface, model, model.with_peers((*model.peers, store.ModelPeer(peer.pub, peer.psk, ip))))
                return True
            text = self._c.text(iface)
            # Пиру — ровно один адрес из сетей самого интерфейса. Шире (подсеть, весь интернет)
            # или чужое — и пир забрал бы на себя трафик других устройств; решает это служба
            # хоста, а не тот, кто просит: просящий может ошибиться или быть не тем, за кого себя выдаёт.
            if store.peer_ip(conf.nets_of(conf.addr_lines(text)), tuple(peer.ips)) is None:
                raise invalid("peer", "ips")
            header, blocks = conf.split(text)
            if any(b.pub == peer.pub for b in blocks):
                self._c.settle(iface, peer.pub, want=True)
                return False
            self._swap_file(iface, text, conf.build(header, [*blocks, conf.block_of(peer)]))
            return True

    def peer_del(self, iface: str, pub: str) -> bool:
        with self._c.lock(iface):
            model = self._c.model(iface)
            if model is not None:
                kept = tuple(p for p in model.peers if p.pub != pub)
                if len(kept) == len(model.peers):
                    self._settle(iface, model, pub, want=False)
                    return False
                self._swap(iface, model, model.with_peers(kept))
                return True
            text = self._c.text(iface)
            header, blocks = conf.split(text)
            kept_blocks = [b for b in blocks if b.pub != pub]
            if len(kept_blocks) == len(blocks):
                self._c.settle(iface, pub, want=False)
                return False
            self._swap_file(iface, text, conf.build(header, kept_blocks))
            return True

    def rebuild(self, iface: str, back: tuple[Peer, ...]) -> bool:
        """Вернуть стёртые пиры `back`; ответ — вернулся ли хоть один (его не было в модели, в
        файле или в ядре). Файл интерфейса сервера после вызова — целиком из модели, и когда
        возвращать было нечего: строки, дописанные руками, уходят той же записью."""
        with self._c.lock(iface):
            model = self._c.model(iface)
            if model is not None:
                ips = [store.peer_ip(model.nets(), tuple(p.ips)) for p in back]
                if any(ip is None for ip in ips):
                    raise invalid("back", "ips")             # ничего не меняется
                added = _unique(tuple(store.ModelPeer(p.pub, p.psk, str(ip)) for p, ip in zip(back, ips)
                                      if not model.has(p.pub)))
                new = model.with_peers((*model.peers, *added))
                raw = self._c.raw(iface)
                text = raw.decode("utf-8", "surrogateescape") if raw is not None else None
                in_file = {b.pub for b in conf.split(text)[1]} if text is not None else set()
                live = self._c.kernel_peers(iface)
                gone = _gone(back, live)
                returned = bool(added) or any(p.pub not in in_file for p in back) or gone
                if new != model or text != store.render(new):
                    self._swap(iface, model, new)            # модель, файл одной записью, ядро — к файлу
                elif gone:
                    self._c.sync(iface)
                return returned
            text = self._c.text(iface)
            nets = conf.nets_of(conf.addr_lines(text))
            if any(store.peer_ip(nets, tuple(p.ips)) is None for p in back):
                raise invalid("back", "ips")
            header, blocks = conf.split(text)
            have = {b.pub for b in blocks}
            extra = [conf.block_of(p) for p in _unique_peers(back) if p.pub not in have]
            if extra:
                self._swap_file(iface, text, conf.build(header, [*blocks, *extra]))
                return True
            if _gone(back, self._c.kernel_peers(iface)):
                self._c.sync(iface)
                return True
            return False

    # ── второй адрес ────────────────────────────────────────────────────────
    def addr_put(self, iface: str, cidr: IfAddr4) -> bool:
        with self._c.lock(iface):
            model = self._c.model(iface)
            if model is not None:
                added = not any(conf.same_addr(a, cidr) for a in model.addrs)
                new = model if not added else store.Model(model.priv, (model.addrs[0], str(cidr), *model.addrs[1:]),
                                                          model.port, model.mtu, model.opts, model.peers)
                self._write_model(iface, model, new)
            else:
                text = self._c.text(iface)
                new_text, added = conf.with_addr(text, cidr)
                if added:
                    self._c.write(iface, text.encode("utf-8", "surrogateescape"), new_text)
        # адрес на живой интерфейс — и когда строка уже была: интерфейс могли поднять до неё
        self._live(["ip", "addr", "replace", cidr, "dev", iface])
        return added

    def addr_del(self, iface: str, cidr: IfAddr4) -> bool:
        with self._c.lock(iface):
            model = self._c.model(iface)
            if model is not None:
                kept = tuple(a for a in model.addrs if not conf.same_addr(a, cidr))
                dropped = len(kept) != len(model.addrs) and bool(kept)    # первую строку модель не теряет
                new = model if not dropped else store.Model(model.priv, kept, model.port, model.mtu, model.opts,
                                                            model.peers)
                self._write_model(iface, model, new)
            else:
                text = self._c.text(iface)
                new_text, dropped = conf.without_addr(text, cidr)
                if dropped:
                    self._c.write(iface, text.encode("utf-8", "surrogateescape"), new_text)
        self._live(["ip", "addr", "del", cidr, "dev", iface])
        return dropped

    def _live(self, argv: list[str]) -> None:
        """Адрес на живом интерфейсе — как получится: конфиг уже таков, каким его
        просили, а интерфейс может быть опущен или адрес уже снят. Отказ здесь
        отказом операции не становится (иначе файл изменён, а ответ — «не вышло»,
        и повтор упирается в то же) — строка в журнал."""
        try:
            done = self._c.host.run(argv, timeout=READ_S, ok=_ANY)
        except ApiError as e:
            log.warning("интерфейс: %s не выполнена (%s %r)", " ".join(argv[:3]), e.name, e.data)
            return
        if done.code != 0:
            log.info("интерфейс: %s — код %d", " ".join(argv[:3]), done.code)

    # ── перезапуск и старт ──────────────────────────────────────────────────
    def restart(self, iface: str) -> None:
        with self._c.lock(iface).within(RESTART_WAIT_S * self._c.scale):
            model = self._c.model(iface)
            if model is not None:
                self._write_model(iface, model, model)        # строки, дописанные руками, при подъёме не исполняются
            else:
                self._c.text(iface)                           # конфига нет — отказ раньше, чем интерфейс уйдёт вниз
            path = self._c.path(iface)
            # вниз может честно не сработать (интерфейса нет) — это не повод не поднимать его
            self._c.host.run(["awg-quick", "down", path], timeout=QUICK_S, ok=_ANY)
            self._c.secret(["awg-quick", "up", path], QUICK_S)

    def adopt(self, iface: str, created: bool) -> None:
        """Конфиг, который положил скрипт интерфейса сервера: `created` — новый (прежняя модель
        с тем же именем прочь, модель — из него, файл — из модели); иначе — модель, если её не
        было, из файла, файл не трогается."""
        with self._c.lock(iface):
            if created and self._c.models is not None:
                self._c.models.drop(iface)
            model = self._c.model(iface)
            if model is None:
                raise read_failed(self._c.path(iface), OSError(22, "conf"))
            if created:
                self._write_model(iface, model, model)

    def start(self) -> None:
        """Шаг старта: каждый интерфейс сервера — модель (нет — из файла целиком; есть — с
        секцией `[Interface]` файла), пиры файла, которых в ней нет, — в модель по правилу
        `peer_put`, файл — из модели. Ядро не трогается: пир,
        дописанный руками, в нём остаётся до решения сверки агента. Отказ одного интерфейса
        других не держит."""
        if self._c.models is None:
            return
        for entry in self._c.host.names(self._c.dir):
            name = entry.removesuffix(".conf")
            if name == entry or LINK_NAME.fullmatch(name) is not None or not self._c.modelled(name):
                continue
            try:
                with self._c.lock(name):
                    self._start_one(name)
            except ApiError as e:
                log.error("интерфейс %s: на старте модель не сведена с файлом (%s %r)", name, e.name, e.data)

    def _start_one(self, iface: str) -> None:
        model = self._c.model(iface)
        if model is None:
            return
        raw = self._c.raw(iface)
        if raw is not None:
            found, _rejected = store.of_text(raw.decode("utf-8", "surrogateescape"))
            alien = tuple(p for p in (found.peers if found is not None else ())
                          if not model.has(p.pub) and _fits(model, p))
            skipped = _alien_count(raw, model) - len(alien)
            if skipped:
                log.warning("интерфейс %s: пиров файла не по правилу — %d, в модель не взяты", iface, skipped)
            if alien:
                log.info("интерфейс %s: пиры файла вне модели приняты в неё — %d", iface, len(alien))
                self._write_model(iface, model, model.with_peers((*model.peers, *alien)))
                return
        self._write_model(iface, model, model)

    # ── запись ──────────────────────────────────────────────────────────────
    def _write_model(self, iface: str, old: store.Model, new: store.Model) -> None:
        """Модель и файл без приведения ядра (адреса, перезапуск, старт): файл
        переписывается, если разошёлся с моделью."""
        assert self._c.models is not None
        if new != old:
            self._c.models.save(iface, new)
        raw = self._c.raw(iface)
        want = store.render(new)
        if raw is None or raw.decode("utf-8", "surrogateescape") != want:
            try:
                self._c.write(iface, raw, want)
            except ApiError:
                if new != old:
                    self._c.models.save(iface, old)
                raise

    def _settle(self, iface: str, model: store.Model, pub: str, *, want: bool) -> None:
        """Модель не меняется: файл, разошедшийся с ней, пересобирается (и ядро — к нему);
        совпал — ядро сверяется по этому пиру."""
        raw = self._c.raw(iface)
        if raw is None or raw.decode("utf-8", "surrogateescape") != store.render(model):
            self._swap(iface, model, model)
            return
        self._c.settle(iface, pub, want=want)

    def _swap(self, iface: str, old: store.Model, new: store.Model) -> None:
        """Модель, затем файл, затем ядро; ядро не приняло — прежние модель и файл на месте."""
        assert self._c.models is not None
        raw = self._c.raw(iface)
        if new != old:
            self._c.models.save(iface, new)
        try:
            self._c.write(iface, raw, store.render(new))
        except ApiError:
            if new != old:
                self._c.models.save(iface, old)
            raise
        try:
            self._c.sync(iface)
        except ApiError:
            if new != old:
                self._c.models.save(iface, old)
            self._c.put_back(iface, raw)
            self._resync(iface)
            raise

    def _swap_file(self, iface: str, old: str, new: str) -> None:
        """Новый текст — в файл и в ядро; ядро отказало — прежний на месте."""
        before = old.encode("utf-8", "surrogateescape")
        self._c.write(iface, before, new)
        try:
            self._c.sync(iface)
        except ApiError:
            self._c.put_back(iface, before)
            self._resync(iface)
            raise

    def _resync(self, iface: str) -> None:
        try:
            self._c.sync(iface)                               # ядро — к прежнему конфигу
        except ApiError as again:
            log.error("интерфейс %s: прежний конфиг возвращён в файл, но не в ядро (%s %r)", iface, again.name,
                      again.data)


def _fits(model: store.Model, peer: store.ModelPeer) -> bool:
    return store.peer_ip(model.nets(), (f"{peer.ip}/32",)) is not None


def _alien_count(raw: bytes, model: store.Model) -> int:
    """Пиров файла вне модели — всех, и по правилу, и не по нему."""
    _header, blocks = conf.split(raw.decode("utf-8", "surrogateescape"))
    return sum(1 for b in blocks if b.pub is None or not model.has(b.pub))


def _gone(back: tuple[Peer, ...], live: frozenset[str] | None) -> bool:
    """Пира `back` нет в ядре (интерфейс поднят: опущенный сверять не с чем)."""
    return live is not None and any(p.pub not in live for p in back)


def _unique_peers(peers: tuple[Peer, ...]) -> tuple[Peer, ...]:
    seen: set[str] = set()
    out: list[Peer] = []
    for p in peers:
        if p.pub not in seen:
            seen.add(p.pub)
            out.append(p)
    return tuple(out)


def _unique(peers: tuple[store.ModelPeer, ...]) -> tuple[store.ModelPeer, ...]:
    seen: set[str] = set()
    out: list[store.ModelPeer] = []
    for p in peers:
        if p.pub not in seen:
            seen.add(p.pub)
            out.append(p)
    return tuple(out)


__all__ = ["QUICK_S", "RESTART_WAIT_S", "Edit"]
