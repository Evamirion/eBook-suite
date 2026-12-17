# Rule Name Extractor (`<ne>` Pattern Scanner)

Công cụ chuyên biệt quét văn bản truyện tiếng Trung (`.txt`, `.epub`, `.html`, `.md`) dựa trên tệp quy tắc chứa thẻ `<ne>` (như `rule name.txt`), lọc bỏ hư từ gây nhiễu và xuất ra:
1. **`*_Names.txt`**: Định dạng `Cụm_Trung=Tên_Việt` sẵn sàng nạp thẳng vào các phần mềm đọc/dịch truyện (VietPhrase, QT, Novel Translate).
2. **`*_Names.md`**: Bảng Markdown chi tiết gồm phân loại (`Tên người`, `Tổ chức`, `Địa danh`, `Skill/Item`), số lần khớp, quy tắc đã khớp và ví dụ cụm thực tế trong truyện để kiểm tra lại.

## Cài đặt & Sử dụng
1. Nháy đúp **`install.bat`** (cài đặt gọn nhẹ chỉ ~15 MB, không cần tải mô hình AI nặng).
2. Nháy đúp **`Mo_Ung_Dung.vbs`** hoặc **`run.bat`** để mở giao diện sạch (ẩn hoàn toàn cửa sổ terminal).
