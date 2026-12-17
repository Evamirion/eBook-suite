# eNovel Suite

Bộ công cụ desktop (Python trên Windows) hỗ trợ **trích xuất thực thể, đề xuất quy tắc, biên tập từ điển `Gốc=Nghĩa` và quản lý quy tắc dịch nhanh vBook** cho tiểu thuyết Trung – Nhật – Hàn (`.txt`, `.md`, `.html`, `.epub`).

---

## 1. Thành phần chính

| Công cụ | Giao diện | Vai trò chính |
|---|---|---|
| **Rule Name Extractor** | CustomTkinter | Trích xuất tên riêng & thuật ngữ (`<ne>`, `<location>`, `<skill>`, `<item>`, `<sect>`) từ truyện CJK bằng NLP nhẹ (spaCy/GiNZA, có fallback regex), đào từ lặp bất quy tắc và xuất `*_Names.txt` / `*_Names.md`. |
| **Rule Suggester** | Tkinter | Quét file/thư mục truyện để đề xuất quy tắc mới cho `rule_name_zh/ja/ko.md`, lọc theo từ điển & `WordData/rule_stopwords.txt`, hỗ trợ xuất báo cáo `.md`, chế độ sáng/tối và khởi chạy ẩn bằng `Rule Suggester.vbs`. |
| **Dict editor** | PySide6 | Trình biên tập bảng ảo hóa hiệu năng cao cho file từ điển lớn (`20MB+`, `1M+` dòng): tách/đảo nghĩa (`/` hoặc `\|`), gộp file không trùng lặp, tra cứu Hán-Việt cục bộ, Google/Bing Translate, `dichngay.com` và Hanzii. |
| **Rules extract editor** | PySide6 | Chỉnh sửa các file quy tắc trích xuất (`rule_name_*.txt`/`.md`), đánh dấu dòng nhiều thẻ, gộp file kèm xử lý xung đột và xuất trực tiếp sang định dạng `WordData/rule.txt` cho vBook. |
| **vBook rules editor** | PySide6 | Biên tập quy tắc QuickTranslate cho vBook (`<ne>`, `<vp>`, `<pn>`, `<hv>`, `<w>`, `<n>`, `<y>`, `<L>`, cụm ghép `<ne\|vp>`, `<ne\|pn>` và giới hạn `:x` / `:x-y`). |

---

## 2. Cấu trúc thư mục gợi ý

```text
eNovel Suite/
├── Rule Name Extractor/
├── Rule Suggester/
│   └── Rule Suggester.py
├── Rule Suggester.vbs          # Khởi chạy ẩn bằng pythonw.exe
├── Dict editor/
│   └── Dict editor.py
├── Rules extract editor/
│   └── Rules extract editor.py
├── vBook rules editor/
│   └── vBook rules editor.py
└── WordData/                   # Thư mục dữ liệu dùng chung
    ├── ChinesePhienAmWords.md  # (hoặc .txt) Bảng phiên âm Hán-Việt
    ├── Names.md
    ├── VietPhrase.md
    ├── ignore_words.md
    ├── rule_name_zh.md
    ├── rule_name_ja.md
    ├── rule_name_ko.md
    ├── rule_stopwords.txt      # Danh sách lọc nhiễu cho Rule Suggester
    └── rule.txt                # File quy tắc QuickTranslate cho vBook
```

---

## 3. Yêu cầu môi trường & cài đặt

- **Hệ điều hành**: Windows 10/11 (khuyến nghị Python 3.10+ có sẵn `tkinter` và `pythonw.exe`).
- **Thư viện phổ biến**:
  - PySide6 (dùng cho `Dict editor`, `Rules extract editor`, `vBook rules editor`).
  - CustomTkinter (dùng cho `Rule Name Extractor`).
  - Tùy chọn NLP cho `Rule Name Extractor`: `spacy` (`zh_core_web_*`, `ko_core_news_*`) và `ginza` (`ja_ginza`).

```bash
pip install PySide6 customtkinter
```

---

## 4. Khởi chạy nhanh

- **Rule Suggester**: mở `Rule Suggester.vbs` để chạy nền không hiện cửa sổ console (hoặc chạy `python "Rule Suggester/Rule Suggester.py"` khi cần xem log).
  - Trong giao diện, vào **Cài đặt đường dẫn...** để trỏ tới thư mục `WordData` chứa `rule_stopwords.txt` và bấm **Kiểm tra** để xác nhận nạp file.
- **Các trình biên tập PySide6**: chạy trực tiếp file `.py` tương ứng bằng `python` hoặc `pythonw`.
  - Mọi tùy chỉnh giao diện, cỡ chữ và đường dẫn file gần nhất được tự động lưu trong các file `*_settings.json` riêng (`dict_editor_settings.json`, `rules_extract_editor_settings.json`, `vbook_rules_editor_settings.json`, `app_settings.json`).

---

## 5. Điểm nổi bật của các trình biên tập quy tắc

### Rule Suggester & `rule_stopwords.txt`
- Hỗ trợ lọc theo 6 nhóm trong `rule_stopwords.txt`: `[end_char]`, `[start_char]`, `[suffix]`, `[contains]`, `[prefix]`, `[rule]`.
- Tự gộp đề xuất trùng hậu tố theo tần suất cao nhất, loại bỏ quy tắc đã có trong file chuẩn bất kể nhóm thẻ.
- Cho phép chuyển nhóm thẻ, chọn/bỏ chọn bằng chuột phải, nối trực tiếp vào `rule_name_zh/ja/ko.md` và xuất báo cáo review dạng `.md`.

### vBook rules editor
- **Chèn nhanh cụm neo & giới hạn độ dài**: nút chèn `<ne>`, `<vp>`, `<pn>`, `<hv>`, `<w>`, `<n>`, `<y>`, `<L>`, `<ne|vp>`, `<ne|pn>`; ô nhập min/max tự chèn hoặc ghi đè `:x-y` / `:x` vào toàn bộ cụm neo trong quy tắc.
- **Chèn nhanh vị trí `{0}`**: nút `{0}+` (đặt `{0}` ở đầu) và `+{0}` (đặt `{0}` ở cuối) cho khung nghĩa.
- **Gộp file thông minh**: khi hai quy tắc chỉ khác cụm neo, hiển thị hộp thoại cho phép chọn giữ lại quy tắc nào.
- **Kiểm tra lỗi quy tắc tự động** (tô đỏ):
  - Bắt buộc cân bằng đầy đủ cả 3 cặp dấu **`()`**, **`{}`**, **`<>`** (không lồng hoặc thừa dấu).
  - Bắt buộc có ít nhất 1 cụm neo hợp lệ và mọi `{0}`, `{1}`... đều được sử dụng khớp số cụm neo.
  - Bắt buộc có **ít nhất 1 từ/ký tự cố định nằm ngoài cặp `()`** và không thuộc thẻ neo `<>`.
- **Cảnh báo quy tắc** (tô vàng cam, có bộ lọc **Quy tắc có cảnh báo**):
  - Cụm neo `<ne>`, `<vp>`, `<pn>`, `<hv>`... chưa kèm giới hạn độ dài `:x` hoặc `:x-y`.
  - Quy tắc chỉ có đúng **1 ký tự cố định** ngoài `()` (ví dụ `<n:1-2>丈`), dễ bắt nhầm.
- **Tìm kiếm Regex nhanh**: trong hộp thoại **`? Regex`**, chọn dòng mẫu rồi bấm **Sử dụng** hoặc **nhấp đúp (double-click)** để tự bật ô **Regex**, điền mẫu vào ô tìm kiếm và lọc ngay lập tức.

### Rules extract editor
- Hỗ trợ 5 thẻ thực thể: `<ne>`, `<location>`, `<skill>`, `<item>`, `<sect>`.
- Tô đỏ dòng chứa nhiều thẻ, hỗ trợ gộp file có chọn lọc và xuất sang `WordData/rule.txt` của vBook:
  - `<ne>`, `<location>`, `<sect>` → `<ne>`
  - `<item>`, `<skill>` → `<vp>`

---

## 6. Quy trình làm việc khuyến nghị

1. Dùng **Rule Name Extractor** quét thử vài chương truyện để lấy danh sách tên riêng và từ lặp bất quy tắc.
2. Dùng **Rule Suggester** (kết hợp `WordData/rule_stopwords.txt`) để tìm thêm hậu tố quy tắc mới và duyệt xuất vào `rule_name_*.md`.
3. Dùng **Rules extract editor** rà soát, gộp trùng và tinh gọn quy tắc trích xuất.
4. Xuất sang **vBook rules editor** để tối ưu cụm neo `<ne|pn:1-4>`, `<vp:1-4>`, nhóm thay thế Phồn–Giản `(a|b)`, xử lý hết dòng báo lỗi/cảnh báo trước khi đưa vào `WordData/rule.txt`.
5. Dùng **Dict editor** quản lý các file từ điển lớn (`Names.md`, `VietPhrase.md`) song song khi cần bổ sung nghĩa hoặc đảo thứ tự nghĩa.

---

## 7. Xử lý sự cố thường gặp

- **`Rule Suggester.vbs` không hiện cửa sổ**: kiểm tra đường dẫn Python/`pythonw.exe` và chắc chắn file `Rule Suggester.py` nằm đúng trong thư mục con `Rule Suggester/`. Thử chạy trực tiếp bằng `python "Rule Suggester/Rule Suggester.py"` để xem thông báo lỗi chi tiết (nếu thiếu thư viện hoặc `tkinter`).
- **Quy tắc vBook báo lỗi `Không có từ/ký tự cố định nào nằm ngoài cặp ()`**: thêm ít nhất 1 chữ/ký tự cố định bên ngoài dấu ngoặc đơn thay vì để toàn bộ trong `(...)`.
- **Cảnh báo cụm neo chưa có giới hạn độ dài**: điền ô Min/Max để thêm `:x-y` (ví dụ `<hv:1-2>`, `<ne:1-4>`) nhằm tránh bắt quá dài trong văn bản gốc.
