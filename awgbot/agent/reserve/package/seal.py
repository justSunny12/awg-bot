"""seal.py — печать пакета и снимка базы гостя ключами пары (`Seal`): обе стороны и процесс открытия.

Двоичная запись пакета (версия записи `RECORD`):

    4  метка «AWGK»          1  версия записи
    4  поколение пакета      4  поколение M
    2+ SecretBox_M(K): длина и шифротекст (24 нонс + 32 ключ + 16 MAC)
    4+ конверт DNS: длина и SecretBox_M(zlib(JSON)); 0 — конверта нет
    4  число частей под K, затем на каждую — 1+ имя, 1 вид, 4+ длина и шифротекст:
         вид J — SecretBox_K(zlib(JSON)): часть VPN, настройки, списки, журнал;
         вид B — SecretBox_K(8 размер + zlib(байты)): двоичная часть как есть — реплика базы `db`, часть
         интерфейса `ui`, без hex и без JSON
    …  добивка нулями до ступени `STEP` (размер не выдаёт содержимого)
   32  отпечаток BLAKE2b всего выше (открыт; по нему сверяют поколение и целостность)

Снимок базы гостя `rep.bin` — своя версия записи (`SNAP_RECORD`), от пакета не зависит:

    4  метка «AWGS»   1  версия   8  размер базы (открыт: по нему бот резерва ставит потолок памяти гостя, ключа у
                                     него нет)
    …  SecretBox_K(4+ zlib(JSON метаданных) + 8 размер + zlib(база))

Ключ SecretBox из `M` — растяжка `BLAKE2b(M)` со строкой персонализации ключей пары (та же, что у конвертов под `M`
подпакета ключей: по ней второй сервер открывает пакет); `K` — 32 случайных байта. Нонсы — случайные: повтор печати
того же содержимого даёт другой шифротекст. Открыть заголовок (поколения, отпечаток) может любой; `K` — тот, у кого
`M` (процесс открытия после сборки ключа) или кому `K` отдали конвертом к разовому ключу процесса открытия
(переезд кнопкой: SealedBox к X25519, внутри — `K`, поколение пакета и номер открытия, чтобы конверт не подошёл ни к
другому пакету, ни к другому запуску процесса); конверт DNS — только с `M`.

Отказы — `PkgFailed` кодом: `format` (не пакет, не та версия записи, оборван, не разобрался), `print` (отпечаток не
сошёлся), `seal` (не открылся ключом, ключ не той длины), `size` (больше предела), `parts` (части нет, имя части
повторяется или не по форме). Текста из ключей и содержимого в отказе нет.
"""
from __future__ import annotations

import dataclasses
import hashlib
import io
import json
import struct
import zlib
from typing import Callable, Final, Mapping, cast, get_args

from nacl.exceptions import CryptoError
from nacl.public import PrivateKey, PublicKey, SealedBox
from nacl.secret import SecretBox

from awgbot.agent.reserve.package.model import MAX_DB, MAX_SIZE, RECORD, SNAP_RECORD, STEP, PkgFailed
from awgbot.agent.reserve.record.model import DnsConf
from awgbot.agent.reserve.res.model import Provider

Rand = Callable[[int], bytes]

MAGIC: Final = b"AWGK"
SNAP_MAGIC: Final = b"AWGS"
K_LEN: Final = 32
M_LEN: Final = 16
EPH_LEN: Final = 32                       # открытая часть разового ключа процесса открытия
_DIGEST: Final = 32
_PERSON: Final = b"awgbot-rsvpkg-v1"      # отпечаток пакета
_PERSON_M: Final = b"awgbot-rsv-m-v1"     # ключ конвертов под `M` — тот же, что у подпакета ключей пары
KIND_JSON: Final = b"J"
KIND_BYTES: Final = b"B"
_IN_STEP: Final = 64 * 1024               # распаковка: вход ступенями…
_OUT_STEP: Final = 1024 * 1024            # …и выход не больше мегабайта за шаг — ни полной копии, ни бомбы в памяти
_HEAD_MIN: Final = 4 + 9 + 2 + 4 + 4 + _DIGEST
_SNAP_HEAD: Final = 4 + 1 + 8
_PROVIDERS: Final = frozenset(get_args(Provider))
_DNS_FIELDS: Final = tuple(f.name for f in dataclasses.fields(DnsConf))


def m_key(m: bytes) -> bytes:
    """32-байтный ключ конвертов под `M`."""
    if len(m) != M_LEN:
        raise PkgFailed("seal")
    return hashlib.blake2b(bytes(m), digest_size=32, person=_PERSON_M).digest()


def digest(blob: bytes) -> str:
    """Отпечаток пакета (hex) — последние 32 байта; короче — пусто."""
    return bytes(blob[-_DIGEST:]).hex() if len(blob) >= _DIGEST else ""


def record_of(head: bytes) -> int:
    """Версия записи по первым байтам (метка и байт версии); 0 — это не пакет."""
    return int(head[4]) if len(head) >= 5 and bytes(head[:4]) == MAGIC else 0


def _box(key: bytes, data: bytes, rand: Rand) -> bytes:
    return bytes(SecretBox(key).encrypt(bytes(data), rand(SecretBox.NONCE_SIZE)))


def _unbox(key: bytes, data: bytes | memoryview) -> bytes:
    try:
        return bytes(SecretBox(key).decrypt(bytes(data)))
    except (CryptoError, ValueError, TypeError):
        raise PkgFailed("seal") from None


def _pack_json(obj: object) -> bytes:
    try:
        text = json.dumps(obj, separators=(",", ":"), ensure_ascii=False)
    except (TypeError, ValueError):
        raise PkgFailed("parts") from None
    return zlib.compress(text.encode(), 6)


def _unpack_json(raw: bytes | memoryview) -> object:
    try:
        return json.loads(zlib.decompress(bytes(raw)).decode())
    except (zlib.error, ValueError, UnicodeDecodeError):
        raise PkgFailed("format") from None


def _pack_bytes(data: bytes) -> bytes:
    return struct.pack(">Q", len(data)) + zlib.compress(bytes(data), 6)


def _inflate(plain: bytes | memoryview) -> bytes:
    """Двоичная часть: 8 байт размера и zlib — распаковкой ступенями; больше заявленного или `MAX_DB`, оборвана, с
    хвостом — отказ."""
    mv = memoryview(plain)
    if len(mv) < 8:
        raise PkgFailed("format")
    (size,) = struct.unpack(">Q", mv[:8])
    if size > MAX_DB:
        raise PkgFailed("size")
    z = mv[8:]
    d = zlib.decompressobj()
    out = io.BytesIO()
    n = 0

    def put(chunk: bytes) -> None:
        nonlocal n
        n += len(chunk)
        if n > size:
            raise PkgFailed("size")
        out.write(chunk)
    try:
        for i in range(0, len(z), _IN_STEP):
            data = bytes(z[i:i + _IN_STEP])
            while data:
                put(d.decompress(data, _OUT_STEP))
                data = d.unconsumed_tail
        put(d.flush())
    except zlib.error:
        raise PkgFailed("format") from None
    if not d.eof or d.unused_data or n != size:
        raise PkgFailed("format")
    return out.getvalue()


def _dns_dump(dns: DnsConf) -> dict[str, object]:
    return {name: getattr(dns, name) for name in _DNS_FIELDS}


def _dns_load(raw: object) -> DnsConf:
    """Конверт DNS — строго по форме: незнакомое поле, не строка, провайдер вне перечня — `format`."""
    if not isinstance(raw, dict) or set(raw) - set(_DNS_FIELDS) or any(not isinstance(v, str) for v in raw.values()):
        raise PkgFailed("format")
    provider, name = raw.get("provider"), raw.get("name")
    if provider not in _PROVIDERS or not isinstance(name, str):
        raise PkgFailed("format")
    return DnsConf(provider=cast(Provider, provider), name=name, token=str(raw.get("token", "")),
                   user=str(raw.get("user", "")), server=str(raw.get("server", "")))


def _check(blob: bytes) -> memoryview:
    """Тело пакета (без отпечатка) — срезом памяти пакета, без копии: размер, отпечаток, метка и версия записи."""
    if len(blob) > MAX_SIZE:
        raise PkgFailed("size")
    if len(blob) < _HEAD_MIN or record_of(bytes(blob[:5])) != RECORD:
        raise PkgFailed("format")
    mv = memoryview(blob)
    body, got = mv[:-_DIGEST], bytes(mv[-_DIGEST:])
    if hashlib.blake2b(body, digest_size=_DIGEST, person=_PERSON).digest() != got:
        raise PkgFailed("print")
    return body


Walked = tuple[int, int, memoryview, memoryview, list[tuple[str, bytes, memoryview]]]


def _walk(body: memoryview) -> Walked:
    """(поколение пакета, поколение M, K под M, конверт DNS, [(имя, вид, шифротекст)…]) — срезы тела, без копий."""
    try:
        pkg_gen, m_gen = struct.unpack(">II", body[5:13])
        p = 13
        (ln,) = struct.unpack(">H", body[p:p + 2])
        p += 2
        ek = body[p:p + ln]
        p += ln
        (ln,) = struct.unpack(">I", body[p:p + 4])
        p += 4
        env = body[p:p + ln]
        p += ln
        (n,) = struct.unpack(">I", body[p:p + 4])
        p += 4
        parts: list[tuple[str, bytes, memoryview]] = []
        for _ in range(n):
            nl = body[p]
            p += 1
            name = bytes(body[p:p + nl]).decode("ascii", errors="replace")
            p += nl
            kind = bytes(body[p:p + 1])
            p += 1
            (ln,) = struct.unpack(">I", body[p:p + 4])
            p += 4
            parts.append((name, kind, body[p:p + ln]))
            p += ln
    except (struct.error, IndexError):
        raise PkgFailed("format") from None
    if p > len(body) or any(kind not in (KIND_JSON, KIND_BYTES) for _n, kind, _c in parts):
        raise PkgFailed("format")
    return int(pkg_gen), int(m_gen), ek, env, parts


class Seal:
    """Печать пакета и снимка базы гостя: чистая, без базы и без сети. `rand` — нонсы ящиков и `K` (шов сборки)."""

    def __init__(self, rand: Rand) -> None:
        self._rand: Final = rand

    def new_k(self) -> bytes:
        """Новый ключ пакета — 32 случайных байта."""
        return self._rand(K_LEN)

    # ── пакет ────────────────────────────────────────────────────────────────
    def seal(self, parts: Mapping[str, object], blobs: Mapping[str, bytes], *, k: bytes, m: bytes, gen: int,
             m_gen: int, dns: DnsConf | None) -> bytes:
        if len(k) != K_LEN:
            raise PkgFailed("seal")
        items = [(n, KIND_JSON, _pack_json(o)) for n, o in parts.items()]
        items += [(n, KIND_BYTES, _pack_bytes(bytes(b))) for n, b in blobs.items()]
        if len({n for n, _k, _p in items}) != len(items):
            raise PkgFailed("parts")
        mkey = m_key(m)
        out = [MAGIC, struct.pack(">BII", RECORD, int(gen), int(m_gen))]
        ek = _box(mkey, k, self._rand)
        out += [struct.pack(">H", len(ek)), ek]
        env = _box(mkey, _pack_json(_dns_dump(dns)), self._rand) if dns is not None else b""
        out += [struct.pack(">I", len(env)), env, struct.pack(">I", len(items))]
        for name, kind, plain in items:
            try:
                nm = str(name).encode("ascii")
            except UnicodeEncodeError:
                raise PkgFailed("parts") from None
            if not 1 <= len(nm) <= 255:
                raise PkgFailed("parts")
            ct = _box(k, plain, self._rand)
            out += [struct.pack(">B", len(nm)), nm, kind, struct.pack(">I", len(ct)), ct]
        body = b"".join(out)
        del out
        total = len(body) + _DIGEST
        pad = (-total) % STEP
        if total + pad > MAX_SIZE:
            raise PkgFailed("size")
        body += b"\x00" * pad
        return body + hashlib.blake2b(body, digest_size=_DIGEST, person=_PERSON).digest()

    def header(self, blob: bytes) -> tuple[int, int, str, bool]:
        pkg_gen, m_gen, _ek, env, _parts = _walk(_check(blob))
        return pkg_gen, m_gen, digest(blob), bool(len(env))

    def open_k(self, blob: bytes, m: bytes) -> bytes:
        _pg, _mg, ek, _env, _parts = _walk(_check(blob))
        k = _unbox(m_key(m), ek)
        if len(k) != K_LEN:
            raise PkgFailed("seal")
        return k

    def open_dns(self, blob: bytes, m: bytes) -> DnsConf | None:
        _pg, _mg, _ek, env, _parts = _walk(_check(blob))
        if not len(env):
            return None
        return _dns_load(_unpack_json(_unbox(m_key(m), env)))

    def open_parts(self, blob: bytes, k: bytes) -> Mapping[str, object]:
        _pg, _mg, _ek, _env, parts = _walk(_check(blob))
        return {name: _unpack_json(_unbox(k, ct)) for name, kind, ct in parts if kind == KIND_JSON}

    def open_blob(self, blob: bytes, k: bytes, name: str = "db") -> bytes:
        _pg, _mg, _ek, _env, parts = _walk(_check(blob))
        for nm, kind, ct in parts:
            if nm == name and kind == KIND_BYTES:
                return _inflate(_unbox(k, ct))
        raise PkgFailed("parts")

    # ── `K` к разовому ключу процесса открытия ───────────────────────────────
    def seal_k_to(self, eph_pub: bytes, k: bytes, gen: int, oid: str) -> bytes:
        if len(eph_pub) != EPH_LEN or len(k) != K_LEN:
            raise PkgFailed("seal")
        body = json.dumps({"k": k.hex(), "gen": int(gen), "oid": str(oid)}, separators=(",", ":")).encode()
        return bytes(SealedBox(PublicKey(bytes(eph_pub))).encrypt(body))

    def open_sealed_k(self, eph_priv: bytes, sealed: bytes, gen: int, oid: str) -> bytes:
        """Не тот разовый ключ, порча, чужое поколение пакета или чужой номер открытия — `seal`."""
        try:
            raw = bytes(SealedBox(PrivateKey(bytes(eph_priv))).decrypt(bytes(sealed)))
            obj = json.loads(raw.decode())
            k = bytes.fromhex(str(obj.get("k") or "")) if isinstance(obj, dict) else b""
        except (CryptoError, ValueError, TypeError, UnicodeDecodeError):
            raise PkgFailed("seal") from None
        if not isinstance(obj, dict) or obj.get("gen") != int(gen) or str(obj.get("oid") or "") != str(oid) \
                or len(k) != K_LEN:
            raise PkgFailed("seal")
        return k

    # ── снимок базы гостя ────────────────────────────────────────────────────
    def snapshot_seal(self, k: bytes, meta: Mapping[str, object], db: bytes) -> bytes:
        if len(k) != K_LEN:
            raise PkgFailed("seal")
        mz = _pack_json(dict(meta))
        plain = struct.pack(">I", len(mz)) + mz + _pack_bytes(bytes(db))
        return SNAP_MAGIC + struct.pack(">BQ", SNAP_RECORD, len(db)) + _box(k, plain, self._rand)

    def snapshot_open(self, k: bytes, blob: bytes) -> tuple[Mapping[str, object], bytes]:
        if len(blob) < _SNAP_HEAD or bytes(blob[:4]) != SNAP_MAGIC or blob[4] != SNAP_RECORD:
            raise PkgFailed("format")
        (size,) = struct.unpack(">Q", bytes(blob[5:_SNAP_HEAD]))
        if size > MAX_DB:
            raise PkgFailed("size")
        plain = _unbox(k, memoryview(blob)[_SNAP_HEAD:])
        try:
            (ln,) = struct.unpack(">I", plain[:4])
        except struct.error:
            raise PkgFailed("format") from None
        meta = _unpack_json(memoryview(plain)[4:4 + ln])
        if not isinstance(meta, dict):
            raise PkgFailed("format")
        db = _inflate(memoryview(plain)[4 + ln:])
        if len(db) != size:
            raise PkgFailed("format")
        return meta, db


__all__ = ["EPH_LEN", "K_LEN", "MAGIC", "SNAP_MAGIC", "Seal", "digest", "m_key", "record_of"]
