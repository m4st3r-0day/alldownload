"""girlsreleased.com: set «/set/<id>», siti «/site/<nome>», modelle «/model/<id>/<nome>».

Codice nostro, dalle regole del template EPF n. 2:
  set     API «/api/0.3/set/<id>»: per ogni foto (miniatura su imx.to / pixhost / imgadult, nome del file)
          → immagine intera; le foto su imagevenue si aprono per prendere l'immagine
  elenchi API «/api/0.3/sets/site/<nome>/sort/date/page/N» (o «sets/model/<id>…»): numeri dei set
Cartella: numero del set. Nome del file: quello dato dal sito.
"""
from __future__ import annotations

import json
import re
import sys

from ..core import PluginError, RemoteFile
from ..logs import log
from ._hosts import from_thumb, resolve
from ._kit import clean_name, kit_for, name_from_url

NAME = "girlsreleased"
PREFERRED = True
TESTED = ""
DELAY = (2.0, 5.0)
MAX_LIST_PAGES = 50
API = "https://girlsreleased.com/api/0.3"

_SITE = re.compile(r"^https?://(?:www\.)?girlsreleased\.com/#?(set|site|model)/([^/?#]+)(?:/model/(\d+))?", re.I)
_PAIR = re.compile(r'"(https?:\\?/\\?/[^"]+)","([^"]+)"')


def match(url: str) -> bool:
    return bool(_SITE.match(url))


async def _set(kit, sid: str):
    text = (await kit.fetch(f"{API}/set/{sid}", referer="https://girlsreleased.com/")).text
    n = 0
    for raw, fname in _PAIR.findall(text):
        link = raw.replace("\\/", "/")
        if re.search(r"girlsreleased\.com", link):
            continue
        full = from_thumb(link) or await resolve(kit, link, referer="https://girlsreleased.com/")
        if not full:
            continue
        n += 1
        name = clean_name(fname, 200) if "." in fname else name_from_url(full)
        yield RemoteFile(url=full, name=name, subdir=sid, fixed_name=True, meta={"album": sid},
                         headers={} if "imgadult" in full else {"Referer": "https://girlsreleased.com/"})
    log.info("girlsreleased: set %s, %d foto", sid, n)


async def _set_ids(kit, path: str) -> list[str]:
    ids: list[str] = []
    for page in range(0, MAX_LIST_PAGES):
        text = (await kit.fetch(f"{API}/sets/{path}/sort/date/page/{page}",
                                referer="https://girlsreleased.com/")).text
        try:
            data = json.loads(text)
        except ValueError:
            break
        rows = data.get("sets") if isinstance(data, dict) else data
        new = []
        for r in rows or []:
            sid = str(r[0] if isinstance(r, list) else (r.get("id") if isinstance(r, dict) else r))
            if sid.isdigit() and sid not in ids:
                new.append(sid)
        if not new:
            break
        ids += new
    return ids


async def list_files(client, url: str, password: str | None = None):
    m = _SITE.match(url)
    kind, ident, model = m.group(1).lower(), m.group(2), m.group(3)
    kit = kit_for(sys.modules[__name__], client)
    n = 0
    if kind == "set":
        sets = [ident]
    elif kind == "site":
        sets = await _set_ids(kit, f"site/{ident}" + (f"/model/{model}" if model else ""))
    else:
        sets = await _set_ids(kit, f"model/{ident}")
    log.info("girlsreleased: %d set", len(sets))
    for sid in sets:
        async for f in _set(kit, sid):
            n += 1
            yield f
    if not n:
        raise PluginError("girlsreleased: nessuna foto trovata")
