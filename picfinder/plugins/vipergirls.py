"""ViperGirls (vipergirls.to / viper.to): discussioni «/threads/<id>-<nome>» con le immagini sui siti di immagini.

Codice nostro, dalle regole del template EPF n. 190:
  - si leggono tutte le pagine della discussione («/page2», «?page=2»), solo i messaggi (niente firme)
  - per ogni link a un sito di immagini: immagine intera dalla miniatura (imx.to, pixhost, …) o dalla pagina
    del sito (imagebam, imagevenue, imgbox, imagetwist, postimg, ibb.co, …)
  - niente miniature, icone, avatar
Cartella: «<id>-<nome>» della discussione. Se il forum chiede login o «non sei un robot»: browser interno.
"""
from __future__ import annotations

import html as _html
import re
import sys
from urllib.parse import urljoin

from ..core import PluginError, RemoteFile
from ..logs import log
from ._gallery import is_image
from ._hosts import from_thumb, host_of, is_host_page, resolve
from ._kit import Page, clean_name, kit_for, name_from_url

NAME = "ViperGirls"
PREFERRED = True
ACCEPTS_SESSION = True
NEEDS_BROWSER = True
BROWSER_MESSAGE = "Fai login se serve (o risolvi il controllo «robot»), poi premi «Continua download»."
TESTED = ""
DELAY = (3.0, 5.0)
MAX_PAGES = 300

_THREAD = re.compile(r"^https?://(?:www\.)?(viper(?:girls)?\.to)/threads/(\d+)-([^/?#]+)", re.I)
_POST_START = re.compile(r'<div[^>]+id="post_message_\d+"', re.I)
_POST_END = re.compile(r"<!-- / message -->|</blockquote>", re.I)
_SIG = re.compile(r"<!-- sig -->.*?<!-- / sig -->|<blockquote class=\"signature.*?</blockquote>", re.I | re.S)
_A = re.compile(r'<a\b[^>]*\bhref=["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.I | re.S)
_IMG_SRC = re.compile(r'<img\b[^>]*\b(?:data-src|src)=["\']([^"\']+)["\']', re.I)
_SKIP = re.compile(r"favicon|apple-touch-icon|/images/(?:smilies|misc|buttons|icons)/|avatar|[./]css|[./]js(?:$|\?)", re.I)


def match(url: str) -> bool:
    return bool(_THREAD.match(url))


def _posts(html: str) -> str:
    """Solo il testo dei messaggi (vBulletin: <div id="post_message_N"> … </blockquote>), senza firme."""
    html = _SIG.sub("", html)
    starts = [m.start() for m in _POST_START.finditer(html)]
    if not starts:
        return html
    parts = []
    for i, st in enumerate(starts):
        seg = html[st:starts[i + 1] if i + 1 < len(starts) else len(html)]
        e = _POST_END.search(seg)
        parts.append(seg[:e.start()] if e else seg)
    return "\n".join(parts)


def _pages(html: str, base: str, tid: str) -> list[str]:
    out = []
    for h in re.findall(r'href=["\']([^"\']+)["\']', html):
        u = urljoin(base, _html.unescape(h))
        if re.search(rf"/threads/{tid}-[^/?#]+/?(?:page[-=]?\d+|\?page=\d+)$", u) and u not in out:
            out.append(u)
    return out


async def list_files(client, url: str, password: str | None = None, session=None):
    m = _THREAD.match(url)
    if not m:
        raise PluginError("ViperGirls: serve il link di una discussione (/threads/<numero>-<nome>)")
    tid = m.group(2)
    folder = clean_name(f"{tid}-{m.group(3)}")
    kit = kit_for(sys.modules[__name__], client, session)
    start = re.sub(r"/page\d+.*$|\?.*$", "", url)
    todo, seen, n = [start], set(), 0
    done_links: set[str] = set()
    while todo and len(seen) < MAX_PAGES:
        u = todo.pop(0)
        if u in seen:
            continue
        seen.add(u)
        if session is not None and session.html and len(seen) == 1:
            page = Page(session.final_url or u, 200, session.html, "text/html", True)
        else:
            page = await kit.fetch(u, referer=start)
        for p in _pages(page.text, page.url, tid):
            if p not in seen and p not in todo:
                todo.append(p)
        body = _posts(page.text)
        found = 0
        for href, inner in _A.findall(body):
            link = urljoin(page.url, _html.unescape(href.strip()))
            if link in done_links or _SKIP.search(link) or host_of(link).startswith(("vipergirls.to", "viper.to")):
                continue
            th = _IMG_SRC.search(inner)
            thumb = urljoin(page.url, _html.unescape(th.group(1))) if th else ""
            if not (is_image(link) or is_host_page(link) or (thumb and from_thumb(thumb))):
                continue
            done_links.add(link)
            full = await resolve(kit, link, thumb, referer=page.url)
            if not full:
                log.debug("  immagine non trovata per %s", link)
                continue
            found += 1
            n += 1
            yield RemoteFile(url=full, name=name_from_url(full), subdir=folder, headers={"Referer": link},
                             opts={"conflicts": "do_not_save"}, meta={"album": folder})
        # immagini messe direttamente nei messaggi, senza link intorno
        for src in _IMG_SRC.findall(re.sub(r"<a\b.*?</a>", "", body, flags=re.S | re.I)):
            full = from_thumb(urljoin(page.url, src))
            if full and full not in done_links:
                done_links.add(full)
                found += 1
                n += 1
                yield RemoteFile(url=full, name=name_from_url(full), subdir=folder, headers={"Referer": page.url},
                                 opts={"conflicts": "do_not_save"}, meta={"album": folder})
        log.info("ViperGirls: pagina %d, %d immagini", len(seen), found)
    if not n:
        raise PluginError("ViperGirls: nessuna immagine trovata (discussione vuota, serve login, o siti di "
                          "immagini non ancora supportati)")
