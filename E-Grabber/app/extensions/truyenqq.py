"""
Extension for TruyenQQ (truyenqqko.com and its mirror domains) - Vietnamese manga site.

Structure (verified 2026-11-28):
  Story page:   https://truyenqqko.com/truyen-tranh/{slug}-{id}
  Chapter page: https://truyenqqko.com/truyen-tranh/{slug}-{id}-chap-{n}
  Title:        h1[itemprop=name]
  Cover:        .book_avatar img  (src, fallback data-fb)
  Author:       li.author a  /  "Tác giả: ..." inside .story-detail-info
  Genres:       ul.list01 a
  Status:       li.status p.col-xs-9
  Summary:      .story-detail-info
  Chapters:     .works-chapter-list .name-chap a   (newest first, all on one page)
  Images:       .chapter_content img  (data-original / src, backup: data-cdn)
  Images need a Referer header from the site, otherwise HTTP 403.
"""
import re
import requests
from urllib.parse import urlparse, urljoin
from bs4 import BeautifulSoup
from app.extensions.base import BaseExtension, NovelInfo, ChapterInfo, ChapterContent, parse_chapter_sort_key

PLACEHOLDER_AUTHORS = {"truyenqq", "đang cập nhật", "dang cap nhat", "updating", ""}


class TruyenQQExtension(BaseExtension):

    @property
    def name(self) -> str:
        return "TruyenQQ"

    @property
    def site_url(self) -> str:
        return "https://truyenqqko.com"

    @property
    def supported_domains(self) -> list[str]:
        # matches truyenqqko.com, truyenqqto.com, truyenqqgo.com, truyenqqvn.com ...
        return ["truyenqq"]

    @property
    def is_manga(self) -> bool:
        return True

    @property
    def icon(self) -> str:
        return "🐧"

    # ───────────────────────── helpers ─────────────────────────

    @staticmethod
    def _base(url: str) -> str:
        p = urlparse(url)
        return f"{p.scheme or 'https'}://{p.netloc}"

    @staticmethod
    def _book_url(url: str) -> str:
        """Accept a story URL or a chapter URL and return the story URL."""
        url = url.split("#")[0].split("?")[0].rstrip("/")
        url = re.sub(r'\.html$', '', url)
        return re.sub(r'-chap-[\d.]+$', '', url)

    def _soup(self, url: str, session=None, referer: str = None) -> BeautifulSoup:
        s = session or requests.Session()
        headers = {
            "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                           "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8",
        }
        if referer:
            headers["Referer"] = referer
        resp = s.get(url, headers=headers, timeout=30)
        resp.raise_for_status()
        resp.encoding = "utf-8"
        return BeautifulSoup(resp.text, "lxml")

    def get_image_headers(self, page_url: str) -> dict:
        return {"Referer": self._base(page_url) + "/"}

    # ───────────────────────── novel info ─────────────────────────

    def get_novel_info(self, url: str, session=None) -> NovelInfo:
        book = self._book_url(url)
        soup = self._soup(book, session)

        title_el = soup.select_one("h1[itemprop=name]") or soup.select_one(".book_other h1, h1")
        title = title_el.get_text(" ", strip=True) if title_el else "Không rõ"

        detail = soup.select_one(".story-detail-info") or soup.select_one(".detail-content")

        author = ""
        a = soup.select_one("li.author a")
        if a:
            author = a.get_text(" ", strip=True)
        if author.lower() in PLACEHOLDER_AUTHORS and detail:
            m = re.search(r'Tác giả\s*[:：]\s*([^\n]+)', detail.get_text("\n", strip=True))
            if m:
                author = m.group(1).strip().rstrip(".")
        if author.lower() in PLACEHOLDER_AUTHORS:
            author = "Không rõ"

        cover_url = ""
        img = soup.select_one(".book_avatar img")
        if img:
            cover_url = img.get("src") or img.get("data-fb") or ""
            if cover_url.startswith("//"):
                cover_url = "https:" + cover_url
            elif cover_url.startswith("/"):
                cover_url = urljoin(book, cover_url)

        genres = [g.get_text(strip=True) for g in soup.select("ul.list01 a") if g.get_text(strip=True)]

        status = ""
        st = soup.select_one("li.status p.col-xs-9") or soup.select_one("li.status")
        if st:
            status = st.get_text(" ", strip=True).replace("Tình trạng", "").strip()

        description = ""
        if detail:
            for junk in detail.select("script, style, a[href*='the-loai']"):
                junk.decompose()
            paras = [p.get_text(" ", strip=True) for p in detail.find_all("p") if p.get_text(strip=True)]
            description = "".join(f"<p>{p}</p>" for p in paras) if paras else \
                f"<p>{detail.get_text(' ', strip=True)}</p>"

        return NovelInfo(title=title, author=author, cover_url=cover_url,
                         description=description, genres=genres, status=status, url=book)

    # ───────────────────────── chapter list ─────────────────────────

    def get_chapter_list(self, url: str, session=None) -> list[ChapterInfo]:
        book = self._book_url(url)
        soup = self._soup(book, session)

        links = soup.select(".works-chapter-list .name-chap a") or \
            soup.select(".works-chapter-list a[href*='-chap-']") or \
            soup.select(".list_chapter a[href*='-chap-']")

        seen, items = set(), []
        for a in links:
            href = urljoin(book, a.get("href", ""))
            if "-chap-" not in href or href in seen:
                continue
            seen.add(href)
            items.append((href, a.get_text(" ", strip=True)))

        # The site lists newest first -> reverse first so equal keys keep chronological order, then sort
        items.reverse()
        items.sort(key=lambda it: parse_chapter_sort_key(it[0], it[1]))
        result = []
        for i, (h, t) in enumerate(items):
            if not t:
                _, parts = parse_chapter_sort_key(h, t)
                t = f"Chương {'.'.join(str(p) for p in parts)}" if parts else f"Chương {i + 1}"
            result.append(ChapterInfo(index=i + 1, title=t, url=h))
        return result

    # ───────────────────────── chapter content ─────────────────────────

    def get_chapter_content(self, chapter_url: str, session=None) -> ChapterContent:
        soup = self._soup(chapter_url, session, referer=self._book_url(chapter_url))

        title = ""
        h1 = soup.select_one("h1")
        if h1:
            title = re.sub(r'\s+', ' ', h1.get_text(" ", strip=True))
            # "Tên truyện - Chapter 12" -> "Chapter 12"
            if " - " in title:
                title = title.rsplit(" - ", 1)[-1].strip()

        images, fallbacks = [], []
        container = soup.select_one(".chapter_content") or soup.select_one(".page-chapter") or soup
        for img in container.select("img"):
            src = img.get("data-original") or img.get("data-src") or img.get("src") or ""
            src = src.strip()
            if not src or src.startswith("data:") or src.lower().endswith((".gif", ".svg")):
                continue
            if src.startswith("//"):
                src = "https:" + src
            elif src.startswith("/"):
                src = urljoin(chapter_url, src)
            if src in images:
                continue
            cdn = (img.get("data-cdn") or "").strip()
            if cdn.startswith("//"):
                cdn = "https:" + cdn
            images.append(src)
            fallbacks.append(cdn)

        return ChapterContent(title=title, images=images, image_fallbacks=fallbacks, is_manga=True)

    def get_chapter_url_pattern(self, base_url: str, chapter_num: int) -> str:
        return f"{self._book_url(base_url)}-chap-{chapter_num}"
