"""Reddit: subreddit «/r/<nome>/» (anche «/r/<nome>/top/», «/new/», …) → foto, gallerie, video, GIF di RedGifs.

Codice nostro, dalle regole del template EPF n. 76 (pagine «shreddit»):
  - ogni post è un tag <shreddit-post …> con «content-href» (il contenuto) e «post-type»
  - foto     i.redd.it/<file>; nelle gallerie le anteprime «preview.redd.it/<nome>-<file>?…» → i.redd.it/<file>
  - video    v.redd.it/<id> → «HLSPlaylist.m3u8» (video + audio in un .mp4 con ffmpeg)
  - RedGifs  redgifs.com/watch/<id> → API RedGifs (token ospite) → mp4 HD
  - pagine dopo: «/svc/shreddit/community-more-posts/<ordine>/?after=…&name=<sub>» (dal tag faceplate-partial)
Cartella: r_<nome>. Login facoltativo (subreddit privati o per adulti): browser interno.
"""
from __future__ import annotations

import html as _html
import re
import sys
from urllib.parse import urljoin

from ..core import PluginError, RemoteFile
from ..logs import log
from ._kit import Page, clean_name, kit_for, name_from_url

NAME = "Reddit (subreddit)"
PREFERRED = True
ACCEPTS_SESSION = True
NEEDS_BROWSER = True
BROWSER_MESSAGE = "Fai login se il subreddit lo chiede, aspetta di vedere i post, poi premi «Continua download»."
TESTED = ""
DELAY = (3.0, 5.0)
MAX_PAGES = 100

_SUB = re.compile(r"^https?://(?:www\.|old\.|new\.)?reddit\.com/r/([A-Za-z0-9_]+)/?(hot|new|top|rising|controversial)?",
                  re.I)
_POST = re.compile(r"<shreddit-post\b([^>]*)>(.*?)</shreddit-post>", re.I | re.S)
_ATTR = re.compile(r'([a-z-]+)="([^"]*)"', re.I)
_PREVIEW = re.compile(r'https?://preview\.redd\.it/(?:[^/?"\s]*-)?([^/?"\s-]+\.(?:jpe?g|png|gif|webp))\?', re.I)
_IREDD = re.compile(r'https?://i\.redd\.it/[^/?"\s]+\.(?:jpe?g|png|gif|webp)', re.I)
_MORE = re.compile(r'<faceplate-partial[^>]+src="(/svc/shreddit/community-more-posts/[^"]+)"', re.I)
_REDGIFS = re.compile(r"redgifs\.com/(?:watch|ifr)/([A-Za-z0-9]+)", re.I)


def match(url: str) -> bool:
    return bool(_SUB.match(url)) and "/comments/" not in url


async def _redgifs(kit, gid: str, state: dict) -> str:
    if "token" not in state:
        try:
            state["token"] = (await kit.fetch("https://api.redgifs.com/v2/auth/temporary")).json().get("token", "")
        except PluginError as e:
            log.debug("  RedGifs: token non preso (%s)", e)
            state["token"] = ""
    if not state["token"]:
        return ""
    try:
        data = (await kit.fetch(f"https://api.redgifs.com/v2/gifs/{gid.lower()}",
                                headers={"Authorization": f"Bearer {state['token']}"})).json()
    except PluginError as e:
        log.debug("  RedGifs %s: %s", gid, e)
        return ""
    urls = (data.get("gif") or {}).get("urls") or {}
    return urls.get("hd") or urls.get("sd") or ""


def posts_in(html: str) -> list[tuple[dict, str]]:
    out = []
    for attrs, inner in _POST.findall(html):
        a = {k.lower(): _html.unescape(v) for k, v in _ATTR.findall(attrs)}
        out.append((a, inner))
    return out


async def _files_of(kit, a: dict, inner: str, state: dict) -> list[tuple[str, str]]:
    """[(indirizzo, nome)] per un post."""
    pid = (a.get("id") or "").removeprefix("t3_")
    href = a.get("content-href") or ""
    kind = (a.get("post-type") or "").lower()
    out: list[tuple[str, str]] = []
    if kind == "gallery" or "/gallery/" in href:
        seen = set()
        for name in _PREVIEW.findall(inner):
            if name not in seen:
                seen.add(name)
                out.append((f"https://i.redd.it/{name}", f"{pid}_{name}"))
        for u in _IREDD.findall(inner):
            n = u.rsplit("/", 1)[-1]
            if n not in seen:
                seen.add(n)
                out.append((u, f"{pid}_{n}"))
    elif _IREDD.match(href):
        out.append((href, f"{pid}_{href.rsplit('/', 1)[-1]}"))
    elif "v.redd.it/" in href:
        vid = href.rstrip("/").rsplit("/", 1)[-1]
        out.append((f"https://v.redd.it/{vid}/HLSPlaylist.m3u8", f"{pid}_{vid}.mp4"))
    elif _REDGIFS.search(href):
        gid = _REDGIFS.search(href).group(1)
        mp4 = await _redgifs(kit, gid, state)
        if mp4:
            out.append((mp4, f"{pid}_{name_from_url(mp4)}"))
    elif re.search(r"\.(?:jpe?g|png|gif|webp|mp4)(?:\?|$)", href, re.I) and href.startswith("http"):
        out.append((href, f"{pid}_{name_from_url(href)}"))
    return out


async def list_files(client, url: str, password: str | None = None, session=None):
    m = _SUB.match(url)
    sub, sort = m.group(1), (m.group(2) or "hot").lower()
    kit = kit_for(sys.modules[__name__], client, session)
    folder = clean_name(f"r_{sub}")
    state: dict = {}
    seen_posts: set[str] = set()
    n = pages = 0
    if session is not None and session.html and "<shreddit-post" in session.html:
        page = Page(session.final_url or url, 200, session.html, "text/html", True)
    else:
        page = await kit.fetch(f"https://www.reddit.com/r/{sub}/{sort}/")
    while page is not None and pages < MAX_PAGES:
        pages += 1
        new = 0
        for a, inner in posts_in(page.text):
            pid = a.get("id") or a.get("permalink") or ""
            if pid in seen_posts:
                continue
            seen_posts.add(pid)
            for link, name in await _files_of(kit, a, inner, state):
                new += 1
                n += 1
                yield RemoteFile(url=link, name=clean_name(name, 200), subdir=folder, fixed_name=True,
                                 headers={"Referer": "https://www.reddit.com/"},
                                 meta={k: v for k, v in (("caption", a.get("post-title", "")),) if v} | {"album": folder})
        log.info("Reddit r/%s: pagina %d, %d file", sub, pages, new)
        more = _MORE.search(page.text)
        if not more:
            break
        nxt = urljoin("https://www.reddit.com/", _html.unescape(more.group(1)))
        page = await kit.fetch(nxt, headers={"Accept": "text/vnd.reddit.partial+html, text/html;q=0.9"},
                               referer=f"https://www.reddit.com/r/{sub}/")
    if not n:
        raise PluginError("Reddit: nessun file trovato (subreddit vuoto, privato o serve login)")
