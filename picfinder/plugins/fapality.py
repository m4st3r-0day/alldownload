"""fapality.com: video «/<numero>/», album di foto «/photos/<id>/<nome>/» ed elenchi.

Codice nostro, dalle regole del template EPF n. 1137 (sito fatto con «KVS»):
  video   nella pagina c'è l'indirizzo «…/get_file/…mp4/» (si prende la qualità più alta)
  album   i link «…/get_image/…/» sono le foto intere
  elenco  link ai video e agli album (anche con «?sort_by=…»), più le pagine «/N/»
Cartella degli album: «<id> - <nome>». Video: nome dalla pagina.
"""
from __future__ import annotations

import html as _html
import re
import sys
from urllib.parse import urljoin, urlsplit

from ..core import PluginError, RemoteFile
from ..logs import log
from ._gallery import title_without
from ._kit import clean_name, kit_for

NAME = "fapality"
PREFERRED = True
TESTED = ""
DELAY = (2.0, 5.0)
MAX_LIST_PAGES = 50

_SITE = re.compile(r"^https?://(?:www\.)?fapality\.com(?:/|$)", re.I)
_ALBUM = re.compile(r"/photos/(\d+)/([^/?#]+)/?$")
_VIDEO = re.compile(r"^/(\d{4,})/?$")          # «/123456/» = video; «/qualcosa/2/» = pagina di un elenco
_GET_FILE = re.compile(r'''(https?://[^\s'"<>]+/get_file/[^\s'"<>]+?\.mp4/?(?:\?[^\s'"<>]*)?)['"]''', re.I)
_GET_IMAGE = re.compile(r'''href=["'](https?://[^"']+/get_image/[^"']+)["']''', re.I)
_QUALITY = re.compile(r"_(\d{3,4})p\.mp4", re.I)


def match(url: str) -> bool:
    return bool(_SITE.match(url))


def _path(u: str) -> str:
    return urlsplit(u).path


async def _video(kit, url: str):
    page = await kit.fetch(url)
    files = list(dict.fromkeys(_html.unescape(u) for u in _GET_FILE.findall(page.text)))
    if not files:
        log.warning("  fapality: nessun video in %s", url)
        return
    best = max(files, key=lambda u: int(_QUALITY.search(u).group(1)) if _QUALITY.search(u) else 0)
    m = _VIDEO.match(_path(url))
    vid = m.group(1) if m else ""
    title = clean_name(title_without(page.text, "Fapality", "fapality.com"), 150) or vid
    yield RemoteFile(url=best, name=f"{title} [{vid}].mp4" if vid else f"{title}.mp4", fixed_name=True,
                     headers={"Referer": url})


async def _album(kit, url: str):
    m = _ALBUM.search(_path(url))
    page = await kit.fetch(url)
    folder = clean_name(f"{m.group(1)} - {m.group(2).replace('-', ' ')}")
    imgs = list(dict.fromkeys(_html.unescape(u) for u in _GET_IMAGE.findall(page.text)))
    log.info("fapality: album «%s», %d foto", folder, len(imgs))
    for i, u in enumerate(imgs, 1):
        last = [p for p in _path(u).split("/") if p]
        name = last[-1] if last and "." in last[-1] else f"{i:03d}.jpg"
        yield RemoteFile(url=u, name=name, subdir=folder, fixed_name=True, headers={"Referer": url},
                         meta={"album": folder})


async def list_files(client, url: str, password: str | None = None):
    kit = kit_for(sys.modules[__name__], client)
    p = _path(url)
    n = 0
    if _ALBUM.search(p):
        gen = _album(kit, url)
    elif _VIDEO.match(p):
        gen = _video(kit, url)
    else:
        gen = None
    if gen is not None:
        async for f in gen:
            n += 1
            yield f
    else:
        todo, seen, items = [url], set(), []
        base = url.split("?")[0].rstrip("/")
        while todo and len(seen) < MAX_LIST_PAGES:
            u = todo.pop(0)
            if u in seen:
                continue
            seen.add(u)
            page = await kit.fetch(u)
            for h in re.findall(r'href=["\']([^"\']+)["\']', page.text):
                link = urljoin(page.url, _html.unescape(h)).split("?sort_by=")[0]
                if not _SITE.match(link):
                    continue
                lp = _path(link)
                if _ALBUM.search(lp) or _VIDEO.match(lp):
                    if link not in items:
                        items.append(link)
                elif link.rstrip("/").startswith(base) and re.search(rf"^{re.escape(_path(base))}/\d+/?$", lp) \
                        and link not in seen and link not in todo:
                    todo.append(link)
        log.info("fapality: %d pagine di elenco, %d video/album", len(seen), len(items))
        for it in items:
            try:
                async for f in (_album(kit, it) if _ALBUM.search(_path(it)) else _video(kit, it)):
                    n += 1
                    yield f
            except PluginError as e:
                log.warning("  ✗ %s: %s", it, e)
    if not n:
        raise PluginError("fapality: niente trovato (pagina vuota o cambiata)")
