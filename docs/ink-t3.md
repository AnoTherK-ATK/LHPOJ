# Ink & Paper · T3 kỳ thi

T3 dùng cờ `LHPOJ_INK_ENABLED` hiện có. Xem [cách bật và quay lui](ink-t0-t1.md). T3 thêm danh sách, lịch, phòng thi, form vào kỳ, danh sách tổ chức và kỳ thi theo tổ chức, bảng xếp hạng và replay. Các trang chi tiết quản trị tổ chức, quota, thống kê nâng cao và thảo luận dùng tuyến hiện có.

## Hành trình

1. Tìm kỳ theo tên hoặc mã, xem lịch và iCal, rồi mở phòng thi. Phòng thi cho biết giờ, ngữ cảnh tham gia, điểm thi, đề được phép xem và thông báo. Đăng ký, mã vào, điều khoản, vào thi, thi thử, xem thi và rời kỳ vẫn dùng form có CSRF của Django.
2. Bảng SSR có đủ hàng, hạng, điểm, thời gian và chỉ số phụ. Svelte tải riêng cho trang bảng điểm, tăng cường làm mới, lọc tổ chức và thao tác xem ô. Khi bundle chưa chạy, HTML và liên kết CSV vẫn dùng được. CSV xuất từ cùng nguồn dữ liệu và giữ lọc tổ chức.
3. Replay tải riêng, đọc đúng URL phiên bản, có thanh thời gian và phát/tạm dừng. Khi mở hoặc đang xem lượt ảo, bảng giữ hàng cá nhân và hướng dẫn tắt hiển thị lượt ảo trước khi phát lại. Replay nằm riêng với cập nhật trực tiếp. Thoát replay tải lại ảnh chụp bảng theo quyền hiện tại.

## Quyền xem và đóng băng

| Vai trò hoặc trạng thái | Hành vi |
|---|---|
| Khách và người chưa có quyền vào kỳ riêng | Quyền vào kỳ được kiểm tra trước khi dựng bảng, xuất CSV hoặc mở dữ liệu replay. |
| Người dự kỳ có bảng ẩn | Chỉ nhận hàng của mình, hạng hiển thị `???`. Trường điểm và mã bài nộp của người khác nằm ngoài phản hồi. |
| Bảng có mã truy cập | HTML, JSON và CSV cùng kiểm tra mã phía server. Phản hồi riêng và không gửi referrer. |
| Freeze ICPC/VNOJ | Bảng công khai dùng điểm, thời gian và thứ tự đã lọc. Ô đang chờ không lấy thời gian của lần giải sau mốc freeze. Người có quyền sửa kỳ có thể xem bảng đầy đủ. |
| Bảng chính thức | Người có quyền sửa kỳ xem được khi có dữ liệu. Người xem thông thường cần bảng đầy đủ đã kết thúc và mở băng. Kiểm tra này xảy ra trước khi đọc CSV hoặc chuyển hướng đến bản ngoài. |
| Replay | Chỉ kỳ công khai, đã kết thúc, đủ điều kiện replay và đúng phiên bản được tải. Kỳ còn freeze, kỳ riêng và IOI mới bị chặn. |

Tách bộ tính replay hiện có ra dùng chung cho hai shell. Đối chiếu phát hiện hai cờ thời gian của IOI cũ cần được áp dụng độc lập. Replay cũng dùng cùng mốc freeze với Django và chỉ tính thưởng ECOO khi có điểm. Hạng và tổng điểm của frame cuối lấy trực tiếp từ bảng phiên hiện tại, khi không thêm lượt bổ sung.

## Bằng chứng

- **Django** — 224/224 test theo nhãn CI. Chín ca T3 bao gồm 12 bài và đồng hạng, trước/trong/sau freeze, JSON/HTML/CSV, mã công khai, bảng chính thức, quyền tổ chức và hàng cá nhân, phiên bản replay, điều khoản và mã đăng ký, vào và rời lượt ảo. Chạy trên MariaDB 10.6 với database riêng.
- **Replay** — 9/9 test Node. So điểm, thời gian, chỉ số phụ và hạng ở mốc có bài nộp với Django trên fixture gọn của Default, AtCoder, ECOO, ICPC, IOI cũ và VNOJ. Django test bảng hiện tại cho cả IOI mới. Chưa đối chiếu mọi cấu hình, lịch sử chấm lại hoặc tệp ghost thực.
- **Chromium** — Từ danh sách tới phòng thi rồi bảng xếp hạng. Bảng 12 bài bằng HTML và Svelte, kéo replay qua mốc đầu/giữa/cuối, trở lại bảng hiện tại, CSV freeze, bảng có mã, từ chối bảng chính thức đang freeze, vào/rời lượt ảo, bản không JavaScript và vùng cuộn ở 390 px.
- **Build** — Vite, TypeScript, Svelte, manifest, collectstatic và Flake8 cho tệp Python đã sửa. Svelte và bộ tính replay ở các chunk riêng. Vite dev phục vụ cả component replay và module tính điểm dùng chung.

Dữ liệu kiểm thử là fixture. Chưa quan sát một kỳ thi thật hoặc chạy lại trên MySQL 8. Chỉ bật theo lịch thử đã chọn ngoài kỳ thi đang vận hành. Chế độ thi chính thức cần kiểm thử riêng trước khi chuyển shell.
