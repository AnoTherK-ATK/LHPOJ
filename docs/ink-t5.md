# Ink & Paper · T5 công cụ quản trị

T5 dùng `LHPOJ_INK_ENABLED`, mặc định tắt. Các phép thử chạy trên cây làm việc của nhánh `frontend` dựa trên `888759af`. Xem [kế hoạch T5](ink-plan.md#7-t5--công-cụ-và-tháo-phụ-thuộc).

## Luồng quản trị

- **Đề và dữ liệu chấm** · Tạo, sửa, nhân bản, xóa, gán nhóm/dạng, nhập và cập nhật Polygon. Formset dùng trường quản lý của Django. Trang dữ liệu nhận ZIP và ca kiểm thử, hiện lỗi xác thực, tệp trong gói và cấu hình đã tạo. So sánh nguồn kiểm tra quyền trên từng submission trước khi trả nội dung.
- **Bài nộp và kỳ thi** · Chấm lại có bước xem trước tập bài dựa trên ID, ngôn ngữ và kết quả. Xác nhận gắn với người thực hiện, đề, bộ lọc và số bài, hết hạn sau 10 phút. Nếu số bài đổi, trang quản trị yêu cầu xem trước lại. Tính lại điểm hiển thị số bài. Loại và khôi phục thí sinh đặt trạng thái đích tường minh trên bảng, kể cả HTML không JavaScript. Tạo/sửa kỳ, thông báo, MOSS và chuẩn bị tải dữ liệu giữ quyền và cơ chế tác vụ từ server.
- **Biên tập** · Soạn, sửa và xóa blog. Xem trước Markdown chạy theo yêu cầu. Gửi form và chọn tệp dùng POST có CSRF. Một số bộ chọn theo API cần JavaScript. Liên kết biểu mẫu cũ dùng `?ui=classic` trên các trang có công cụ nâng cao.

## Phụ thuộc

Kiểm kê theo `docs/ink-index.md` và tra cứu `MartorWidget`, `django_ace`, `Select2Widget`, `jquery.formset`, `diff2html`, `JSZip` trên view và template. Form Ink dùng textarea, bộ chọn nhẹ, formset và mô-đun tải theo màn hình. Đọc ZIP và so sánh code dùng `jszip` và `diff` từ lockfile của frontend. Django Admin, shorteners, misc_config, widget trên giao diện cũ và pipeline gốc tiếp tục dùng tài nguyên hiện có. Kiểm tra độc lập các trang này cùng kết nối WebSocket và bridge trước khi tháo phụ thuộc dùng chung.

## Kiểm thử

- **Django** · 241/241 theo các nhãn CI trên MariaDB 10.11 riêng và tám ca T5, gồm phạm vi xem trước/chấm lại, chống dùng lại xác nhận, kiểm tra tệp ZIP, quyền nguồn bài nộp, loại thí sinh, MOSS, xuất dữ liệu và ba trạng thái tiến trình.
- **Frontend** · TypeScript, Svelte, Vite production, `collectstatic`, kiểm tra manifest, Flake8, `git diff --check` và chín test replay. Svelte còn sáu cảnh báo trong bảng kỳ thi.
- **Chromium** · Tạo blog và xem trước Markdown, tạo đề, thêm dòng formset, tạo kỳ bằng bộ chọn đề, xác nhận chấm lại, xem tiến trình, đọc ánh xạ ngôn ngữ của gói Polygon hai ngôn ngữ và gửi đến importer giả. Tệp ZIP ca kiểm thử được tải lên thật trong lab và tạo được cấu hình để xem trước. Trang dữ liệu không tràn ngang ở 390 px.
- **Giới hạn** · MOSS, tác vụ chấm lại và xuất dữ liệu được kiểm chứng bằng tác vụ giả. Cần môi trường có Pandoc và Polygon package thật để xác minh bước chuyển đổi đầy đủ. Đợt này dùng máy cục bộ và fixture. Dữ liệu các công cụ quản trị thực tế, email và hạ tầng worker triển khai nằm ngoài kết quả kiểm tra.
