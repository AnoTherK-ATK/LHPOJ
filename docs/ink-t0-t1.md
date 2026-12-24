# Ink & Paper · Kết quả T0 và T1

Mốc đối chiếu là `site` tại `888759af20b5cef619c60c3fc074bfdb0a3eabda`. Phần triển khai nằm trên nhánh `frontend`. Xem [lộ trình](ink-plan.md) và [chỉ mục tuyến đường](ink-index.md).

## Bật ở môi trường thử

Dùng Python 3.12 và Node 20.19+ hoặc 22.12+, cài dependency theo lockfile và cấu hình Django theo repo. Chạy từ thư mục gốc trong môi trường thử riêng.

```sh
npm ci
./make_style.sh
npm --prefix frontend ci
npm --prefix frontend run build
python manage.py check
python manage.py check_ink_assets
python manage.py compilemessages
python manage.py compilejsi18n
python manage.py collectstatic --noinput
LHPOJ_INK_ENABLED=1 python manage.py runserver
```

Mở `/problems/`. Cờ mặc định tắt và bảng kho bài tổ chức vẫn dùng giao diện riêng. Học sinh đang dự thi thấy giao diện cũ. Khi quay lui, bỏ `LHPOJ_INK_ENABLED=1` rồi khởi động lại tiến trình web và giữ hai bộ tài nguyên. Dùng `npm --prefix frontend run dev` cùng `LHPOJ_INK_HMR=1` nếu cần HMR cục bộ trong chế độ DEBUG. HMR lắng nghe ở loopback cổng 5173. Nếu đổi đường dẫn STATIC_URL trong môi trường phát triển, đặt INK_VITE_BASE thành đường dẫn đó kèm ink/.

Màu rating gradient và glow của Ink mặc định bật. Đặt `LHPOJ_INK_RATING_EFFECTS = False` trong `dmoj/local_settings.py` để dùng màu đơn, hoặc đặt `True` để bật lại. Khởi động lại tiến trình web sau khi đổi cài đặt.

## Bằng chứng

| Ca | Kết quả |
|---|---|
| T0 · Mốc cũ | Python 3.12, Django 4.2.30, Node 20.20.2 và MariaDB 10.6.23 trên VM thử, database và static root riêng. Sass hai theme, kiểm format websocket, `manage.py check`, biên dịch JSi18n và 200 test chạy qua. Tách nhãn test vì `judge/tests.py` xung đột với thư mục `judge/tests/` trong unittest discovery. |
| AT01 · HTTP | Cờ bật/tắt trên cùng URL dùng cùng kết quả Django. HTMX chọn một vùng từ HTML SSR. Khách, tác giả, thành viên tổ chức và người đang thi dùng template đúng. Nhiều giá trị type giữ nguyên. CSRF thất bại theo redirect của dự án và không ghi session. Form thường lưu và xóa mặc định. Bộ test theo nhãn của CI sau thay đổi đạt 208/208. |
| AT02 · Trình duyệt | Tìm có và không dấu hoạt động trên collation utf8mb4_unicode_ci của fixture. Đã thử yêu cầu đến sai thứ tự, 10 lần thay vùng liên tiếp, phân trang, mở đề, Back về URL và dòng cũ, tìm và lưu mặc định khi tắt JavaScript. |
| AT03 · Rating | Macro dùng class từ server qua mọi mốc, gồm giá trị ngay dưới mốc, 2156 và chưa có rating. Kho bài không tải Gravatar. |
| AT10 · Bố cục và bàn phím | Chromium tại 360, 390, 720, 768, 1024, 1366, 1440 px, hai theme, không tràn chiều ngang. 720 px đại diện chiều rộng bố cục còn lại của 1440 px ở 200%. Đã thử Ctrl+K, Enter, Escape và focus của dòng sau Back. Axe không báo vi phạm ở 390 và 1366 px trên hai theme. Chưa thử trình đọc màn hình thủ công hoặc zoom thật của trình duyệt. |
| AT11 · Tài nguyên | Build, kiểm kiểu, kiểm manifest và collectstatic đạt. Chromium tải CSS, JS và font qua tiền tố `/assets/release/`, dùng bản build production. Bundle đầu vào khoảng 19,3 kB JS và 2,8 kB CSS sau gzip, chưa tính font. Một bài và 50 bài trên trang với show_types cùng dùng 8 query trong lần chạy lab. Chưa đo Core Web Vitals thực địa. |

Các ảnh Chromium lấy từ fixture 57 bài, trong đó có `derank19_sep`, hai dạng bài và điểm 0,45. Giao diện thật lấy điểm, tên, trạng thái và quyền từ Django. Màn 390 px chuyển hàng bảng thành bố cục dọc có nhãn. Menu, bộ lọc nâng cao và mặc định dùng `details` gốc với hỗ trợ bàn phím thêm bằng TypeScript. HTMX tăng cường GET. Form lưu mặc định tiếp tục POST có CSRF.

## Kết quả ngoài các ca chính

- Một lần chạy bổ sung Markdown trên môi trường VM thiếu `latex2mathml`. Sau khi bổ sung vào môi trường thử, 5/6 qua, ca bleach còn khác cách bọc thẻ `p`. Mã và dependency Markdown của ứng dụng giữ nguyên trong T1.
- `npm ci` gốc báo 10 mục audit của dependency hiện có. Audit các dependency runtime của `frontend/` báo 0 tại thời điểm chạy. Build Vite báo thư viện HTMX có nhánh chứa eval. Cấu hình Ink tắt nhánh chạy biểu thức và script trong HTML nhận qua swap.
- FTS trên MySQL 8, dữ liệu thật, các luồng nộp bài, bảng thi và replay nằm ngoài bằng chứng T0/T1. Số liệu trên dùng MariaDB riêng và fixture. CI được cập nhật để chạy lại trên cấu hình MySQL của repo.
