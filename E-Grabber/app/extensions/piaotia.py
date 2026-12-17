"""
Extension for Piaotian Literature / Phiêu Thiên Văn Học (piaotia.com) - Chinese web novel site.

Structure (verified 2026-12-05):
  Book info page:  https://www.piaotia.com/bookinfo/{dir}/{book_id}.html
                   (e.g. https://www.piaotia.com/bookinfo/14/14285.html)
  Chapter list:    https://www.piaotia.com/html/{dir}/{book_id}/index.html
                   (also accepts /html/{dir}/{book_id}/)
  Chapter page:    https://www.piaotia.com/html/{dir}/{book_id}/{chapter_id}.html
  Encoding:        GBK / GB18030 (with UTF-8 fallback)
  Metadata:        Title in h1 / span[style*='font-size'], Category (类别), Author (作者),
                   Status (文章状态), Synopsis (内容简介), Cover (/files/article/image/...)
  Chapters:        div.centent ul li a (or relative {chapter_id}.html links in reading order)
  Content:         #content or directly inside <body> between .toplink and .bottomlink (<br> separated)
"""
import html as html_lib
import re
import time
from urllib.parse import urljoin, urlparse
import requests
from bs4 import BeautifulSoup, Comment
from app.extensions.base import BaseExtension, NovelInfo, ChapterInfo, ChapterContent


PLACEHOLDER_AUTHORS = {"", "未知", "佚名", "无名", "piaotia", "飘天文学"}

JUNK_SELECTORS = (
    "script, style, noscript, iframe, ins, input, button, form, svg, nav, header, footer, "
    "table, .toplink, .bottomlink, .hottext, .ads, .ad, .advertisement, #banner, .banner, "
    ".read_nav, .page_nav, .chapter_nav, .prenext"
)

NAV_TEXT_RE = re.compile(
    r"^(?:上一章|上一页|下一章|下一页|返回目录|目录|返回书页|书页|加入书签|投推荐票|推荐本书|首页|飘天文学)$"
)

WATERMARK_PATTERNS = (
    r"(?im)^.*?(?:www\.)?piaotia\.(?:com|net).*$",
    r"(?im)^.*?飘天文学(?:网|注册)?.*$",
    r"(?im)^.*?(?:最快更新|最新章节).*piaotia.*$",
    r"(?im)^.*?(?:上一章|返回目录|下一章|返回书页)\s*(?:上一章|返回目录|下一章|返回书页).*$",
    r"(?im)^.*?天才一秒记住.*$",
    r"(?im)^.*?请记住本书首发域名.*$",
    r"(?im)^.*?手机版阅读网址.*$",
)


class PiaotiaExtension(BaseExtension):

    REQUEST_TIMEOUT = 30
    PAGE_DELAY = 0.15

    @property
    def name(self) -> str:
        return "Piaotia (飘天文学)"

    @property
    def site_url(self) -> str:
        return "https://www.piaotia.com"

    @property
    def supported_domains(self) -> list[str]:
        return ["piaotia.com", "piaotia.net", "piaotia"]

    @property
    def icon(self) -> str:
        return "📘"

    # ───────────────────────── URL helpers ─────────────────────────

    @staticmethod
    def _extract_ids(url: str) -> tuple[str, str, str]:
        """Return (base_origin, dir_id, book_id) from any piaotia bookinfo/html/chapter URL."""
        clean = (url or "").strip().split("#")[0].split("?")[0]
        parsed = urlparse(clean)
        origin = f"{parsed.scheme or 'https'}://{parsed.netloc or 'www.piaotia.com'}"
        path = parsed.path

        m_info = re.search(r"/bookinfo/(\d+)/(\d+)\.html", path, flags=re.IGNORECASE)
        if m_info:
            return origin, m_info.group(1), m_info.group(2)

        m_html = re.search(r"/html/(\d+)/(\d+)(?:/|$)", path, flags=re.IGNORECASE)
        if m_html:
            return origin, m_html.group(1), m_html.group(2)

        return origin, "", ""

    @classmethod
    def _book_info_url(cls, url: str) -> str:
        origin, dir_id, book_id = cls._extract_ids(url)
        if dir_id and book_id:
            return f"{origin}/bookinfo/{dir_id}/{book_id}.html"
        return (url or "").strip().split("#")[0].split("?")[0]

    @classmethod
    def _toc_url(cls, url: str) -> str:
        origin, dir_id, book_id = cls._extract_ids(url)
        if dir_id and book_id:
            return f"{origin}/html/{dir_id}/{book_id}/index.html"
        return (url or "").strip().split("#")[0].split("?")[0]

    # ───────────────────────── HTTP & encoding helpers ─────────────────────────

    def _session(self, session=None) -> requests.Session:
        s = session or requests.Session()
        if "User-Agent" not in s.headers or "python-requests" in str(s.headers.get("User-Agent", "")).lower():
            s.headers.update({
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0.0.0 Safari/537.36"
                ),
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8,vi;q=0.7",
            })
        return s

    @staticmethod
    def _decode_response(resp: requests.Response) -> str:
        raw = resp.content or b""
        head = raw[:4096].decode("ascii", errors="ignore")
        m = re.search(r"charset\s*=\s*[\"']?([a-zA-Z0-9_-]+)", head, flags=re.IGNORECASE)
        if m:
            enc = m.group(1).strip().lower()
            if enc in ("gb2312", "gbk", "gb18030"):
                return raw.decode("gb18030", errors="replace")
            try:
                return raw.decode(enc, errors="replace")
            except LookupError:
                pass

        try:
            return raw.decode("gb18030")
        except UnicodeDecodeError:
            return raw.decode("utf-8", errors="replace")

    def _get_html(self, url: str, session=None, referer: str = None, retries: int = 2) -> str:
        s = self._session(session)
        headers = {"Referer": referer} if referer else None
        last_exc = None
        for attempt in range(retries + 1):
            try:
                resp = s.get(url, headers=headers, timeout=self.REQUEST_TIMEOUT)
                resp.raise_for_status()
                return self._decode_response(resp)
            except requests.RequestException as exc:
                last_exc = exc
                if attempt < retries:
                    time.sleep(0.5 * (attempt + 1))
        raise last_exc

    def _soup(self, url: str, session=None, referer: str = None) -> BeautifulSoup:
        return BeautifulSoup(self._get_html(url, session=session, referer=referer), "lxml")

    # ───────────────────────── text helpers ─────────────────────────

    @staticmethod
    def _text_to_html(text: str) -> str:
        parts = []
        for line in (text or "").replace("\r\n", "\n").split("\n"):
            line = line.replace("\xa0", " ").strip()
            if line:
                parts.append(f"<p>{html_lib.escape(line)}</p>")
        return "\n".join(parts)

    @staticmethod
    def _clean_text(raw: str) -> str:
        cleaned = (raw or "").replace("\xa0", " ")
        for pat in WATERMARK_PATTERNS:
            cleaned = re.sub(pat, "", cleaned)
        return re.sub(r"\n{3,}", "\n\n", cleaned).strip()

    # ───────────────────────── novel info ─────────────────────────

    def get_novel_info(self, url: str, session=None) -> NovelInfo:
        book_url = self._book_info_url(url)
        soup = self._soup(book_url, session)
        origin, dir_id, book_id = self._extract_ids(book_url)

        # Title
        title = ""
        for sel in ("#content h1", "h1", "span[style*='font-size:16px']", "span[style*='font-size: 16px']"):
            el = soup.select_one(sel)
            if el:
                t = el.get_text(" ", strip=True)
                t = re.sub(r"\s*最新章节.*$", "", t).strip()
                if t and "飘天文学" not in t:
                    title = t
                    break
        if not title and soup.title and soup.title.string:
            t = soup.title.string.strip()
            title = re.split(r"[_\-|,，(（]", t)[0].strip()
        title = title or "Không rõ"

        # Structured metadata from bookinfo page text
        page_text = soup.get_text("\n", strip=True).replace("\xa0", " ")

        author = ""
        m_auth = re.search(r"作\s*者\s*[：:]\s*([^\n\r|｜]+)", page_text)
        if m_auth:
            author = m_auth.group(1).strip()
            author = re.split(r"\s+(?:文章状态|最后更新|全文长度|类\s*别)", author)[0].strip()
        if author.lower() in PLACEHOLDER_AUTHORS:
            author = "Không rõ"

        genres = []
        m_cat = re.search(r"类\s*别\s*[：:]\s*([^\n\r|｜]+)", page_text)
        if m_cat:
            cat = re.split(r"\s+(?:作\s*者|文章状态|最后更新|全文长度)", m_cat.group(1).strip())[0].strip()
            if cat and len(cat) < 30:
                genres.append(cat)

        status = ""
        m_stat = re.search(r"文章状态\s*[：:]\s*([^\n\r|｜]+)", page_text)
        if m_stat:
            raw_st = re.split(r"\s+(?:作\s*者|最后更新|全文长度|类\s*别)", m_stat.group(1).strip())[0].strip()
            if any(k in raw_st for k in ("完", "全本")):
                status = "Hoàn thành"
            elif "连载" in raw_st:
                status = "Đang ra"
            else:
                status = raw_st

        # Cover URL
        cover_url = ""
        for img in soup.find_all("img"):
            src = (img.get("src") or "").strip()
            if not src or src.startswith("data:"):
                continue
            low = src.lower()
            if "/files/article/image/" in low or (book_id and f"/{book_id}" in low):
                cover_url = urljoin(book_url, src)
                break
        if not cover_url:
            og_img = soup.select_one('meta[property="og:image"]')
            if og_img and og_img.get("content"):
                cover_url = urljoin(book_url, og_img["content"].strip())
        if not cover_url and dir_id and book_id:
            cover_url = f"{origin}/files/article/image/{dir_id}/{book_id}/{book_id}s.jpg"

        # Synopsis (内容简介)
        description = ""
        m_desc = re.search(
            r"内容简介\s*[：:]\s*(.*?)(?:\n\s*(?:本书公告|最新章节|点击阅读|加入书架|投推荐票|\(查看全部章节\)|【))",
            page_text,
            flags=re.DOTALL,
        )
        if m_desc:
            description = self._text_to_html(m_desc.group(1).strip())
        if not description:
            for td in soup.find_all(["td", "div", "span"]):
                txt = td.get_text("\n", strip=True)
                if "内容简介：" in txt or "内容简介:" in txt:
                    part = re.split(r"内容简介\s*[：:]", txt, maxsplit=1)[-1]
                    part = re.split(r"(?:最新章节|查看全部章节|本书公告)", part)[0].strip()
                    if len(part) >= 10:
                        description = self._text_to_html(part)
                        break
        if not description:
            meta_desc = soup.select_one('meta[name="description"], meta[property="og:description"]')
            if meta_desc and meta_desc.get("content"):
                description = self._text_to_html(meta_desc["content"].strip())

        return NovelInfo(
            title=title,
            author=author,
            cover_url=cover_url,
            description=description,
            genres=genres,
            status=status,
            url=book_url,
        )

    # ───────────────────────── chapter list ─────────────────────────

    def get_chapter_list(self, url: str, session=None) -> list[ChapterInfo]:
        book_url = self._book_info_url(url)
        toc_url = self._toc_url(url)

        # Find explicit ToC link from bookinfo page if URL wasn't already /html/...
        if "/bookinfo/" in (url or "").lower():
            try:
                info_soup = self._soup(book_url, session)
                for a in info_soup.find_all("a", href=True):
                    href = a["href"].strip()
                    if "/html/" in href and (
                        "查看全部章节" in a.get_text()
                        or href.rstrip("/").endswith("index.html")
                        or re.search(r"/html/\d+/\d+/?$", href)
                    ):
                        toc_url = urljoin(book_url, href)
                        if not toc_url.endswith(".html"):
                            toc_url = toc_url.rstrip("/") + "/index.html"
                        break
            except Exception:
                pass

        raw_html = self._get_html(toc_url, session=session, referer=book_url)
        _, dir_id, book_id = self._extract_ids(toc_url)

        # Slice from the start of the chapter list container (avoids header nav links
        # and avoids libxml2/lxml tree-depth truncation or premature </div> on 10k+ chapter pages)
        m_start = re.search(
            r'<div[^>]+(?:class\s*=\s*["\'][^"\']*\b(?:centent|listmain|chapterlist)\b|id\s*=\s*["\']list["\'])',
            raw_html,
            flags=re.IGNORECASE,
        )
        scan_html = raw_html[m_start.start():] if m_start else raw_html
        m_end = re.search(r'<div[^>]+class\s*=\s*["\'][^"\']*\bfooter\b', scan_html, flags=re.IGNORECASE)
        if m_end:
            scan_html = scan_html[:m_end.start()]

        anchor_re = re.compile(
            r"""<a\b[^>]*?href\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))[^>]*>(.*?)</a>""",
            flags=re.IGNORECASE | re.DOTALL,
        )
        tag_strip_re = re.compile(r"<[^>]+>")

        seen = set()
        items: list[tuple[str, str]] = []
        for m in anchor_re.finditer(scan_html):
            raw_href = (m.group(1) or m.group(2) or m.group(3) or "").strip()
            if not raw_href or raw_href.startswith(("javascript:", "#")):
                continue
            href = urljoin(toc_url, raw_href).split("#")[0].split("?")[0]
            path = urlparse(href).path
            low_path = path.lower()
            if not re.search(r"/\d+\.html?$", low_path):
                continue
            if "/bookinfo/" in low_path:
                continue
            if book_id and f"/{book_id}/" not in low_path and f"/{dir_id}/{book_id}/" not in low_path:
                continue
            if href in seen:
                continue
            seen.add(href)
            inner = tag_strip_re.sub("", m.group(4) or "")
            title = re.sub(r"\s+", " ", html_lib.unescape(inner)).strip()
            items.append((href, title))

        return [
            ChapterInfo(index=i + 1, title=title or f"Chương {i + 1}", url=href)
            for i, (href, title) in enumerate(items)
        ]

    # ───────────────────────── chapter content ─────────────────────────

    def get_chapter_content(self, chapter_url: str, session=None) -> ChapterContent:
        toc_url = self._toc_url(chapter_url)
        soup = self._soup(chapter_url, session, referer=toc_url)

        # Title
        title = ""
        for sel in ("h1", ".title h1", ".bookname h1", "#title"):
            el = soup.select_one(sel)
            if el and el.get_text(" ", strip=True):
                title = re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()
                break
        if not title and soup.title and soup.title.string:
            title = re.split(r"[_\-|]", soup.title.string.strip())[0].strip()

        # Primary container if present (#content / #BookText), otherwise full <body>
        content_el = None
        for sel in ("#content", "#BookText", ".read_content", ".chapter_content", "#chaptercontent"):
            cand = soup.select_one(sel)
            if cand and len(cand.get_text(strip=True)) >= 40:
                content_el = cand
                break

        work_root = BeautifulSoup(str(content_el or soup.body or soup), "lxml")
        root = work_root.body or work_root

        for comment in root.find_all(string=lambda t: isinstance(t, Comment)):
            comment.extract()
        for junk in root.select(JUNK_SELECTORS):
            junk.decompose()
        for h1 in root.find_all("h1"):
            h1.decompose()
        for a in list(root.find_all("a")):
            if NAV_TEXT_RE.match(a.get_text(" ", strip=True)) or "piaotia" in (a.get("href") or "").lower():
                a.decompose()

        # Convert <br> tags into explicit newlines so paragraph breaks are preserved
        for br in root.find_all("br"):
            br.replace_with("\n")

        p_tags = root.find_all("p")
        if len(p_tags) >= 2:
            paras = []
            for p in p_tags:
                txt = self._clean_text(p.get_text(" ", strip=True))
                if txt and not NAV_TEXT_RE.match(txt):
                    paras.append(f"<p>{html_lib.escape(txt)}</p>")
            if paras:
                return ChapterContent(title=title, content_html="\n".join(paras))

        raw_txt = self._clean_text(root.get_text("\n"))
        lines = []
        for ln in raw_txt.splitlines():
            t = ln.replace("\xa0", " ").strip()
            if not t or NAV_TEXT_RE.match(t):
                continue
            lines.append(f"<p>{html_lib.escape(t)}</p>")

        return ChapterContent(title=title, content_html="\n".join(lines))

    def get_chapter_url_pattern(self, base_url: str, chapter_num: int) -> str:
        origin, dir_id, book_id = self._extract_ids(base_url)
        if dir_id and book_id:
            return f"{origin}/html/{dir_id}/{book_id}/{chapter_num}.html"
        return f"{self._book_info_url(base_url)}"