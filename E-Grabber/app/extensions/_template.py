"""
Template extension for E-Grabber.
Copy this file and modify it to add support for a new website.
"""
import re
import requests
from bs4 import BeautifulSoup
from app.extensions.base import BaseExtension, NovelInfo, ChapterInfo, ChapterContent


class TemplateExtension(BaseExtension):
    """
    Extension mẫu - Hướng dẫn tạo extension mới:

    1. Copy file này và đổi tên theo website (vd: metruyencv.py)
    2. Đổi tên class (vd: MeTruyenCVExtension)
    3. Cập nhật các property: name, site_url, supported_domains
    4. Implement 3 phương thức chính:
       - get_novel_info(): Lấy thông tin truyện
       - get_chapter_list(): Lấy danh sách chương
       - get_chapter_content(): Lấy nội dung chương
    5. Đặt file vào thư mục extensions/ của app

    Lưu ý:
    - Với website manga (truyện tranh), set is_manga = True
    - Với manga, get_chapter_content() trả về images thay vì content_html
    - CSS selectors cần được kiểm tra trên website thực tế
    """

    @property
    def name(self) -> str:
        return "Template"  # Đổi thành tên website

    @property
    def site_url(self) -> str:
        return "https://example.com"  # Đổi thành URL website

    @property
    def supported_domains(self) -> list[str]:
        return ["example.com"]  # Đổi thành domain website

    @property
    def is_manga(self) -> bool:
        return False  # True nếu là website manga

    @property
    def icon(self) -> str:
        return "📖"

    def get_novel_info(self, url: str, session=None) -> NovelInfo:
        """Lấy thông tin truyện từ trang chính."""
        s = session or requests.Session()
        resp = s.get(url, timeout=30)
        resp.encoding = 'utf-8'
        soup = BeautifulSoup(resp.text, 'lxml')

        # TODO: Cập nhật CSS selectors cho website cụ thể
        title = ""
        title_tag = soup.select_one("h1")
        if title_tag:
            title = title_tag.get_text(strip=True)

        author = "Không rõ"
        # author_tag = soup.select_one("CSS_SELECTOR_CHO_TAC_GIA")

        cover_url = ""
        # cover_tag = soup.select_one("CSS_SELECTOR_CHO_COVER img")

        description = ""
        # desc_tag = soup.select_one("CSS_SELECTOR_CHO_MO_TA")

        genres = []
        # for g in soup.select("CSS_SELECTOR_CHO_THE_LOAI"):
        #     genres.append(g.get_text(strip=True))

        return NovelInfo(
            title=title, author=author, cover_url=cover_url,
            description=description, genres=genres, url=url,
        )

    def get_chapter_list(self, url: str, session=None) -> list[ChapterInfo]:
        """Lấy danh sách chương."""
        s = session or requests.Session()
        chapters = []

        resp = s.get(url, timeout=30)
        resp.encoding = 'utf-8'
        soup = BeautifulSoup(resp.text, 'lxml')

        # TODO: Cập nhật CSS selector cho danh sách chương
        # ch_links = soup.select("CSS_SELECTOR_CHO_DANH_SACH_CHUONG a")
        # for a_tag in ch_links:
        #     ch_url = a_tag.get("href", "")
        #     ch_title = a_tag.get_text(strip=True)
        #     chapters.append(ChapterInfo(
        #         index=len(chapters) + 1,
        #         title=ch_title,
        #         url=ch_url,
        #     ))

        return chapters

    def get_chapter_content(self, chapter_url: str, session=None) -> ChapterContent:
        """Lấy nội dung chương."""
        s = session or requests.Session()
        resp = s.get(chapter_url, timeout=30)
        resp.encoding = 'utf-8'
        soup = BeautifulSoup(resp.text, 'lxml')

        title = ""
        # TODO: Lấy tiêu đề chương

        content_html = ""
        # TODO: Lấy nội dung chương
        # Với novel: content_html = str(content_div)
        # Với manga: images = [img_url1, img_url2, ...]

        return ChapterContent(title=title, content_html=content_html)
