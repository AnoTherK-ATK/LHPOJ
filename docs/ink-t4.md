# Ink & Paper · T4 cộng đồng và hỗ trợ

T4 chạy dưới cờ hiện có `LHPOJ_INK_ENABLED`, mặc định tắt. Bản kiểm thử dùng cây làm việc nhánh `frontend` trên nền `888759af`, với dữ liệu fixture. Xem [cách bật và quay lui](ink-t0-t1.md) và [điểm nghiệm thu T4](ink-plan.md#6-t4--cộng-đồng-và-hỗ-trợ).

## Hành trình và quyền

- Trang chủ hiển thị bảng tin, bài ghim, kỳ thi, bài mới, đóng góp và bình luận theo dữ liệu có sẵn. Blog có tìm kiếm, thẻ, sắp xếp, trang tác giả và RSS. Trang bài, bình luận và vote dùng cùng quyền xem bài. RSS áp dụng quyền của khách.
- Bảng thành viên có tìm tài khoản, hạng theo cột đang sắp xếp và đồng hạng xuyên trang. Hồ sơ dùng màu hạng chung và có bảng lịch sử từ tối đa 50 lượt thi mà người xem được phép truy cập. Đồ thị hiển thị từ hai lượt. Liên kết cài đặt và xuất dữ liệu xuất hiện trên chính hồ sơ của người dùng.
- Các trang thông tin dùng dữ liệu của OJ, máy chấm, runtime, ma trận phiên bản, magazine và thẻ. Tùy chọn tránh lộ gợi ý áp dụng ở danh sách đề. Trang chi tiết thẻ đặt thông tin gợi ý trong mục có thể mở.
- Bình luận và ticket dùng form Django có CSRF. Quyền xem lời giải áp dụng trên trang chính, trang bình luận, lịch sử và vote. Ghi chú nội bộ ticket chỉ dành cho người được giao hoặc có quyền sửa ticket. Thông báo dùng phạm vi người nhận cho cả đọc, đánh dấu và mở.
- Liên kết bình luận mới chứa ID để server tìm đúng trang của cả luồng trả lời. Các liên kết cũ chỉ có dấu neo được xử lý bằng JavaScript nếu bình luận nằm ngoài trang đầu. Bản xem trước Markdown chỉ gửi nội dung khi người dùng bấm nút.

## Kiểm thử

- **Django trên MariaDB 10.11** · 233/233 theo các nhãn CI. Chín ca T4 bao gồm blog và RSS, bài chưa công bố, lời giải bị khóa, gửi và tìm đúng trang bình luận, đồng hạng xuyên trang, lịch sử thi riêng tư, quyền ghi chú ticket, phạm vi thông báo, CSRF và các trang thông tin.
- **Build** · TypeScript, Svelte, Vite, `collectstatic`, `check_ink_assets`, `manage.py check`, Flake8 và `git diff --check` đạt. Svelte còn sáu cảnh báo trong thành phần bảng thi hiện có. Các bài kiểm thử replay Node đạt 9/9.
- **Chromium** · Trang chủ, tìm blog và RSS, mười lần thay vùng bình luận, liên kết cũ, Markdown và KaTeX, gửi bình luận, điều hướng từ bảng thành viên tới đồ thị, đánh dấu thông báo, tạo và đóng/mở ticket, phiên hết hạn và phân trang khi tắt JavaScript. Bài viết không tràn ngang ở 360, 390, 768, 1024, 1366 và 1440 px. Axe không báo lỗi WCAG A/AA trên trang chủ, blog, bài viết, bảng thành viên và hồ sơ ở 390 px. Chưa nghiệm thu toàn bộ ma trận bàn phím, thu phóng và trình đọc màn hình.
- **Phạm vi xác minh** · Môi trường lab dùng Celery memory broker và tác vụ trình diễn giả cho thông báo ticket. Chưa kiểm tra email thật, WebSocket ở môi trường triển khai, MySQL 8 hoặc số liệu hiệu năng thực địa. Hành động đồng bộ một bản cập nhật lên máy thử từ xa bị cơ chế duyệt tự động chặn vì đích gửi mã nguồn chưa được xác nhận. Bản cuối được kiểm thử cục bộ.
