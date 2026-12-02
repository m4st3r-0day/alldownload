"""MEGA (mega.nz): link a un file o a una cartella (con tutte le sottocartelle). Codice nostro, API pubblica di MEGA.

  file      https://mega.nz/file/<id>#<chiave>      (vecchio: https://mega.nz/#!<id>!<chiave>)
  cartella  https://mega.nz/folder/<id>#<chiave>    (vecchio: https://mega.nz/#F!<id>!<chiave>)
            anche «…/folder/<id>#<chiave>/folder/<sotto>» e «…/file/<nodo>» dentro la cartella

Su MEGA i file sono cifrati: la chiave è nel link (dopo #). Nomi e cartelle si decifrano qui,
il contenuto si decifra mentre si scarica (AES-CTR), anche quando un download riprende a metà.

Quota: se MEGA dice che la quota di download è finita (HTTP 509), l'app lo scrive e si ferma con MEGA.
Riprova più tardi: i file iniziati ripartono da dove erano. NON si cambia proxy per aggirare la quota.
"""
from __future__ import annotations

import base64
import json
import random
import re
import struct
import sys

try:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
except ImportError:          # libreria mancante (installazione vecchia): il plugin lo dice quando serve
    Cipher = algorithms = modes = None

from ..core import PluginError, RemoteFile
from ..logs import log
from ._kit import clean_name, kit_for

NAME = "MEGA"
PREFERRED = True
TESTED = ""
DELAY = (0.5, 1.5)
API = "https://g.api.mega.co.nz/cs"
QUOTA_MESSAGE = ("MEGA: quota di download finita per oggi (il limite lo decide MEGA). Riprova più tardi: "
                 "i file già iniziati riprendono da dove erano.")

_FILE = re.compile(r"^https?://(?:www\.)?mega(?:\.co)?\.nz/(?:file/([\w-]{8})#([\w-]{43})|#!([\w-]{8})!([\w-]{43}))", re.I)
_FOLDER = re.compile(r"^https?://(?:www\.)?mega(?:\.co)?\.nz/(?:folder/([\w-]{8})#([\w-]{22})|#F!([\w-]{8})!([\w-]{22}))"
                     r"(?:/(file|folder)/([\w-]{8}))?", re.I)
_ERRORS = {-2: "richiesta non valida", -3: "server occupato, riprova", -4: "troppe richieste, riprova più tardi",
           -9: "file o cartella non trovati (cancellati o link sbagliato)", -11: "accesso negato",
           -16: "link bloccato da MEGA", -17: "quota superata", -18: "non disponibile adesso, riprova"}


def match(url: str) -> bool:
    return bool(_FILE.match(url) or _FOLDER.match(url))


# ------------------------------------------------------------------ cifratura MEGA
def b64d(s: str) -> bytes:
    s = s.replace("-", "+").replace("_", "/").replace(",", "")
    return base64.b64decode(s + "=" * (-len(s) % 4))


def b64e(b: bytes) -> str:
    return base64.b64encode(b).decode().replace("+", "-").replace("/", "_").rstrip("=")


def _a32(b: bytes) -> list[int]:
    b += b"\0" * (-len(b) % 4)
    return list(struct.unpack(f">{len(b) // 4}I", b))


def _bytes(a: list[int]) -> bytes:
    return struct.pack(f">{len(a)}I", *a)


def file_key(raw: bytes) -> tuple[bytes, bytes]:
    """Chiave di 32 byte di un file → (chiave AES di 16 byte, nonce di 8 byte)."""
    a = _a32(raw)
    if len(a) < 8:
        raise PluginError("MEGA: chiave del file non valida")
    k = [a[0] ^ a[4], a[1] ^ a[5], a[2] ^ a[6], a[3] ^ a[7]]
    return _bytes(k), _bytes(a[4:6])


def _ecb_decrypt(key: bytes, data: bytes) -> bytes:
    d = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
    return d.update(data) + d.finalize()


def decrypt_attrs(key: bytes, at: str) -> dict:
    d = Cipher(algorithms.AES(key), modes.CBC(b"\0" * 16)).decryptor()
    raw = d.update(b64d(at)) + d.finalize()
    raw = raw.rstrip(b"\0")
    if not raw.startswith(b"MEGA{"):
        raise PluginError("MEGA: chiave sbagliata (il link è incompleto? serve anche la parte dopo #)")
    return json.loads(raw[4:].decode("utf-8", "replace"))


class CtrDecryptor:
    """AES-CTR di MEGA, che parte da qualsiasi punto del file (per riprendere i download a metà)."""

    def __init__(self, key: bytes, nonce: bytes, offset: int = 0):
        counter = nonce + struct.pack(">Q", offset // 16)
        self._d = Cipher(algorithms.AES(key), modes.CTR(counter)).decryptor()
        skip = offset % 16
        if skip:
            self._d.update(b"\0" * skip)

    def update(self, data: bytes) -> bytes:
        return self._d.update(data)


def decryptor_for(key: bytes, nonce: bytes):
    return lambda offset=0: CtrDecryptor(key, nonce, offset)


# ------------------------------------------------------------------ API
async def _api(kit, req: dict, folder: str | None = None):
    url = f"{API}?id={random.randint(0, 10**9)}" + (f"&n={folder}" if folder else "")
    page = await kit.fetch(url, "POST", data=json.dumps([req]), headers={"Content-Type": "application/json"})
    try:
        data = page.json()
    except ValueError:
        raise PluginError("MEGA: risposta non valida dal server") from None
    if isinstance(data, int):
        data = [data]
    res = data[0] if isinstance(data, list) and data else data
    if isinstance(res, int) and res < 0:
        if res == -17:
            raise PluginError(QUOTA_MESSAGE)
        raise PluginError(f"MEGA: {_ERRORS.get(res, f'errore {res}')}")
    return res


def _remote(link: str, name: str, size, key: bytes, nonce: bytes, subdir: str = "", folder: str = "") -> RemoteFile:
    return RemoteFile(url=link, name=name, subdir=subdir, size=size, fixed_name=True,
                      decrypt=decryptor_for(key, nonce), opts={"quota_message": QUOTA_MESSAGE},
                      meta={"album": folder} if folder else {})


async def _public_file(kit, handle: str, key_b64: str):
    key, nonce = file_key(b64d(key_b64))
    res = await _api(kit, {"a": "g", "g": 1, "ssl": 2, "p": handle})
    attrs = decrypt_attrs(key, res.get("at", ""))
    if not res.get("g"):
        raise PluginError("MEGA: il server non ha dato il link di download (file non disponibile)")
    return _remote(res["g"], clean_name(attrs.get("n") or handle, 200), res.get("s"), key, nonce)


async def _folder(kit, handle: str, key_b64: str, sub_kind: str | None, sub_id: str | None):
    master = b64d(key_b64)
    if len(master) != 16:
        raise PluginError("MEGA: chiave della cartella non valida")
    res = await _api(kit, {"a": "f", "c": 1, "ca": 1, "r": 1}, folder=handle)
    nodes = res.get("f") or []
    info: dict[str, dict] = {}
    for n in nodes:
        k = n.get("k") or ""
        enc = k.split(":", 1)[1] if ":" in k else k
        if not enc:
            continue
        try:
            raw = _ecb_decrypt(master, b64d(enc))
            if n.get("t") == 1:
                attrs = decrypt_attrs(raw[:16], n.get("a", ""))
                info[n["h"]] = {"node": n, "name": attrs.get("n") or n["h"], "key": raw[:16]}
            elif n.get("t") == 0:
                fkey, nonce = file_key(raw)
                attrs = decrypt_attrs(fkey, n.get("a", ""))
                info[n["h"]] = {"node": n, "name": attrs.get("n") or n["h"], "key": fkey, "nonce": nonce}
        except (PluginError, ValueError) as e:
            log.debug("  MEGA: nodo %s non decifrato (%s)", n.get("h"), e)
    if not info:
        raise PluginError("MEGA: cartella vuota o chiave sbagliata")
    root = next((h for h, v in info.items() if v["node"].get("p") not in info), None)

    def path_of(h: str) -> list[str]:
        out = []
        while h in info:
            out.append(clean_name(info[h]["name"], 120))
            h = info[h]["node"].get("p")
        return out[::-1]

    def inside(h: str, top: str) -> bool:
        while h in info:
            if h == top:
                return True
            h = info[h]["node"].get("p")
        return False

    top = sub_id if sub_kind == "folder" and sub_id in info else root
    files = [h for h, v in info.items() if v["node"].get("t") == 0 and (sub_kind != "file" or h == sub_id)
             and (sub_kind == "file" or inside(h, top))]
    base = len(path_of(top)) - 1 if top else 0
    album = info[top]["name"] if top in info else ""
    log.info("MEGA: cartella «%s», %d file", album, len(files))
    for h in files:
        v = info[h]
        parts = path_of(v["node"].get("p"))
        sub = "/".join(parts[base:]) if parts else ""
        try:
            g = await _api(kit, {"a": "g", "g": 1, "ssl": 2, "n": h}, folder=handle)
        except PluginError as e:
            if "quota" in str(e):
                raise
            log.warning("  ✗ %s: %s", v["name"], e)
            continue
        if not g.get("g"):
            log.warning("  ✗ %s: nessun link di download", v["name"])
            continue
        yield _remote(g["g"], clean_name(v["name"], 200), v["node"].get("s"), v["key"], v["nonce"], sub, album)


async def list_files(client, url: str, password: str | None = None):
    if Cipher is None:
        raise PluginError("MEGA: manca la libreria «cryptography». Installa con: pip install cryptography "
                          "(o riavvia con «Avvia PicFinder», che la installa da solo).")
    kit = kit_for(sys.modules[__name__], client)
    m = _FILE.match(url)
    if m:
        handle, key = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        yield await _public_file(kit, handle, key)
        return
    m = _FOLDER.match(url)
    handle, key = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
    n = 0
    async for f in _folder(kit, handle, key, (m.group(5) or "").lower() or None, m.group(6)):
        n += 1
        yield f
    if not n:
        raise PluginError("MEGA: nessun file nella cartella")
