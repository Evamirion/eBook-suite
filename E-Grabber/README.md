# 📖 E-Grabber - Novel & Manga Downloader

Phần mềm tải truyện chữ (novel) và truyện tranh (manga) từ nhiều website, xuất thành file **EPUB**.

## ✨ Tính năng

### 🤖 Tự động
- Nhập link trang truyện → tự động quét thông tin & danh sách chương
- Chọn phạm vi tải (từ chương X đến chương Y)
- Tùy chỉnh delay giữa các lần tải
- Hiển thị tiến trình tải real-time
- Mở thư mục truyện đã tải

### ✏️ Thủ công
- Tải theo URL pattern: `https://website.com/truyen/chuong-1`, `.../chuong-2`, ...
- Hoặc tự động quét mục lục rồi lọc theo phạm vi
- Nhập thông tin tùy chỉnh: tên truyện, tác giả, ảnh bìa, lời dẫn
- Hiển thị tiến trình tải

### 📚 Thư viện
- Quản lý danh sách truyện đã tải
- Hiển thị tiến trình tải / tổng số chương
- Kiểm tra & cập nhật chương mới
- Mở thư mục truyện
- Quản lý extensions

### ⚙️ Cài đặt
- Thư mục lưu truyện tải về
- Delay mặc định: 500ms
- Danh mục website hỗ trợ (extensions)
- Hướng dẫn tạo extension mới

## 🧩 Extension System

Mỗi website được hỗ trợ bởi một extension riêng. Extensions có sẵn:

| Extension | Website | Loại |
|-----------|---------|------|
| TruyenFull | truyenfull.vn | 📖 Novel |
| DTruyen | dtruyen.com | 📖 Novel |
| SSTruyen | sstruyen.vn | 📖 Novel |
| NetTruyen | nettruyenmax.com | 🖼️ Manga |

### Tạo Extension mới
1. Copy file `app/extensions/_template.py`
2. Đổi tên theo website (vd: `metruyencv.py`)
3. Implement 3 phương thức: `get_novel_info()`, `get_chapter_list()`, `get_chapter_content()`
4. Đặt vào thư mục `app/extensions/`
5. Khởi động lại app hoặc nhấn "Làm mới Extensions"

## 🚀 Cài đặt & Chạy

### Yêu cầu
- **Python 3.10+** ([Tải tại đây](https://www.python.org/downloads/))

### Cách 1: Chạy nhanh (Windows)
```
run.bat
```

### Cách 2: Chạy thủ công
```bash
# Tạo môi trường ảo
python -m venv venv

# Kích hoạt
venv\Scripts\activate      # Windows
source venv/bin/activate   # macOS/Linux

# Cài thư viện
pip install -r requirements.txt

# Chạy app
python main.py
```

## 📁 Cấu trúc dự án

```
E-Grabber/
├── main.py                        # Entry point
├── run.bat                        # Quick launcher (Windows)
├── requirements.txt               # Python dependencies
├── app/
│   ├── core/
│   │   ├── settings.py            # Quản lý cài đặt
│   │   ├── library.py             # Quản lý thư viện
│   │   ├── downloader.py          # Engine tải truyện
│   │   └── epub_builder.py        # Tạo file EPUB
│   ├── gui/
│   │   ├── main_window.py         # Cửa sổ chính
│   │   ├── auto_tab.py            # Tab Tự động
│   │   ├── manual_tab.py          # Tab Thủ công
│   │   ├── library_tab.py         # Tab Thư viện
│   │   └── settings_tab.py        # Tab Cài đặt
│   └── extensions/
│       ├── base.py                # Base class cho extensions
│       ├── _template.py           # Template tạo extension mới
│       ├── truyenfull.py          # TruyenFull.vn
│       ├── dtruyen.py             # DTruyen.com
│       ├── sstrtruyen.py          # SSTruyen.vn
│       └── nettruyen.py           # NetTruyenMax
├── data/                          # Dữ liệu app (settings, library)
├── downloads/                     # Thư mục tải mặc định
└── assets/                        # Tài nguyên
```

## 📦 Dependencies

| Package | Mục đích |
|---------|----------|
| customtkinter | GUI framework hiện đại |
| requests | HTTP client |
| beautifulsoup4 | HTML parser |
| ebooklib | Tạo file EPUB |
| Pillow | Xử lý ảnh |
| lxml | XML/HTML parser nhanh |
