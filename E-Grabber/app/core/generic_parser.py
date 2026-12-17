"""
Generic chapter parser for E-Grabber.

Used by the Manual tab when a website has no extension, or when the user
provides CSS selectors (html elements) for the chapter title / content.
"""
import re
from bs4 import BeautifulSoup, NavigableString

from app.extensions.base import ChapterContent

JUNK_SELECTORS = (
    "script", "style", "noscript", "iframe", "form", "button", "nav", "header",
    "footer", "aside", "ins", '[class*="ads"]', '[id*="ads"]', '[class*="advert"]',
    '[class*="comment"]', '[class*="share"]', '[class*="social"]',
)


def fetch_html(url: str, session, timeout: int = 30) -> str:
    resp = session.get(url, timeout=timeout)
    resp.raise_for_status()
    if not resp.encoding or resp.encoding.lower() in ("iso-8859-1", "ascii"):
        resp.encoding = resp.apparent_encoding or "utf-8"
    return resp.text


def _text_to_html(text: str) -> str:
    parts = []
    for line in text.replace("\r\n", "\n").split("\n"):
        line = line.strip()
        if line:
            safe = line.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            parts.append(f"<p>{safe}</p>")
    return "\n".join(parts)


def _clean_element(el):
    for sel in JUNK_SELECTORS:
        for junk in el.select(sel):
            junk.decompose()
    return el


def _element_to_html(el) -> str:
    _clean_element(el)
    paras = [p for p in el.find_all("p") if p.get_text(strip=True)]
    if len(paras) >= 2:
        return "\n".join(f"<p>{p.get_text(' ', strip=True)}</p>" for p in paras)
    return _text_to_html(el.get_text("\n"))


def extract_by_selectors(html: str, title_selector: str = "", content_selector: str = "") -> ChapterContent:
    """Extract chapter title/content using user-supplied CSS selectors."""
    soup = BeautifulSoup(html, "lxml")
    title = ""
    if title_selector.strip():
        t = soup.select_one(title_selector.strip())
        if t:
            title = t.get_text(" ", strip=True)

    content_html = ""
    if content_selector.strip():
        blocks = soup.select(content_selector.strip())
        content_html = "\n".join(_element_to_html(b) for b in blocks)
    return ChapterContent(title=title, content_html=content_html)


def auto_detect(html: str, title_selectors: list[str] = None,
                content_selectors: list[str] = None) -> ChapterContent:
    """
    Find chapter title and main text block.
    Tries user-configured CSS selectors first (if any), then falls back
    to heuristic scoring of direct <p>/<br>/text children.
    """
    soup = BeautifulSoup(html, "lxml")

    title = ""
    for sel in list(title_selectors or []) + ["h1", "h2", ".chapter-title", ".title"]:
        sel = sel.strip()
        if not sel:
            continue
        try:
            t = soup.select_one(sel)
            if t and t.get_text(strip=True):
                title = t.get_text(" ", strip=True)
                break
        except Exception:
            continue
    if not title and soup.title and soup.title.string:
        title = re.split(r"\s[-|–]\s", soup.title.string.strip())[0]

    for sel in (content_selectors or []):
        sel = sel.strip()
        if not sel:
            continue
        try:
            blocks = soup.select(sel)
            if blocks:
                cand_html = "\n".join(_element_to_html(b) for b in blocks)
                if len(re.sub(r"<[^>]+>", "", cand_html).strip()) >= 80:
                    return ChapterContent(title=title, content_html=cand_html)
        except Exception:
            continue

    body = soup.body or soup
    for sel in ("script", "style", "noscript", "nav", "header", "footer", "aside"):
        for junk in body.select(sel):
            junk.decompose()

    best, best_score = None, 0
    for el in body.find_all(["div", "article", "section", "main", "td"]):
        direct = 0
        for child in el.children:
            if isinstance(child, NavigableString):
                direct += len(child.strip())
            elif child.name == "p":
                direct += len(child.get_text(strip=True))
            elif child.name == "br":
                direct += 1
        if direct < 100:
            continue
        link_len = sum(len(a.get_text(strip=True)) for a in el.find_all("a"))
        score = direct - 2 * link_len
        if score > best_score:
            best, best_score = el, score

    content_html = _element_to_html(best) if best is not None else ""
    return ChapterContent(title=title, content_html=content_html)


# ───────────────────────── table of contents ─────────────────────────

_SKIP_HREF = re.compile(r"^(#|javascript:|mailto:|tel:)", re.I)
_NAV_TEXT = re.compile(
    r"^(首页|首頁|目录|目錄|上一页|上一頁|下一页|下一頁|上一章|下一章|返回|加入书架|加入書架|"
    r"书架|書架|登录|登錄|注册|註冊|排行|分类|分類|home|next|prev(ious)?|trang chủ)$", re.I)


def _toc_links(container, base_url: str):
    from urllib.parse import urljoin, urlparse
    base_host = urlparse(base_url).netloc
    out, seen = [], set()
    for a in container.find_all("a", href=True):
        href = a["href"].strip()
        if not href or _SKIP_HREF.match(href):
            continue
        url = urljoin(base_url, href).split("#")[0]
        if urlparse(url).netloc != base_host or url.rstrip("/") == base_url.rstrip("/"):
            continue
        text = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
        if not text or len(text) > 120 or _NAV_TEXT.match(text):
            continue
        if url in seen:
            continue
        seen.add(url)
        out.append((text, url))
    return out


def extract_toc(html: str, base_url: str, selectors: list[str] = None) -> list[tuple[str, str]]:
    """
    Chapter (title, url) pairs from a table-of-contents page, in page order.
    1) user / configured CSS selectors for the TOC block,
    2) otherwise the element (parent or grandparent of links) holding the most links.
    """
    soup = BeautifulSoup(html, "lxml")
    for sel in (selectors or []):
        sel = (sel or "").strip()
        if not sel:
            continue
        try:
            blocks = soup.select(sel)
        except Exception:
            continue
        links = []
        for b in blocks:
            links.extend(_toc_links(b, base_url))
        # de-duplicate across blocks, keep order
        uniq, seen = [], set()
        for t, u in links:
            if u not in seen:
                seen.add(u)
                uniq.append((t, u))
        if len(uniq) >= 3:
            return uniq

    # Heuristic: count links per parent / grandparent element
    body = soup.body or soup
    for junk in body.select("script, style, noscript, header, footer, nav, aside"):
        junk.decompose()
    counts: dict[int, list] = {}
    for a in body.find_all("a", href=True):
        for anc in (a.parent, a.parent.parent if a.parent is not None else None):
            if anc is None or anc.name in ("body", "html", "[document]"):
                continue
            counts.setdefault(id(anc), [anc, 0])[1] += 1
    best = max(counts.values(), key=lambda x: x[1], default=None)
    if best is None or best[1] < 3:
        return []
    return _toc_links(best[0], base_url)
