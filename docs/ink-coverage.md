# Đối chiếu danh mục màn hình LHPOJ

Rà theo 127 mẫu path chính trong danh mục `.agents/frontend/lhpoj-danh-muc-trang.md`. Đối chiếu URL resolver, danh sách `LHPOJ_INK_VIEWS`, template chọn theo trạng thái và mã của các điểm chuyển giao diện. Danh mục còn có 17 mẫu phân trang dùng lại màn hình gốc. Số bên dưới biểu thị phạm vi có đường vào Ink theo mã nguồn. Các màn hình theo quyền, cấu hình hoặc dữ liệu vẫn cần ca kiểm thử tương ứng.

| Nhóm | Tổng | Có Ink sau lượt này | Còn Classic | Thao tác |
|---|---:|---:|---:|---:|
| Trang chủ và nội dung | 12 | 11 | 0 | 1 |
| Bài tập, tác giả và tag | 23 | 21 | 2 | 0 |
| Bài nộp | 6 | 6 | 0 | 0 |
| Kỳ thi | 21 | 19 | 2 | 0 |
| Thành viên và tài khoản | 29 | 9 | 20 | 0 |
| Tổ chức | 18 | 5 | 13 | 0 |
| Báo cáo, thông báo và trạng thái | 13 | 12 | 1 | 0 |
| Rút gọn URL | 5 | 0 | 5 | 0 |
| **Tổng** | **127** | **83** | **43** | **1** |

`/about/` và `/about/comment/` tính vào hai FlatPage có thể dùng Ink qua middleware. `/post/{id}-{slug}/delete` xử lý POST từ bước xác nhận trên form sửa blog. Luồng đăng xuất vẫn có màn hình kết quả, còn kích hoạt có màn hình khi liên kết thiếu hiệu lực, nên cả hai được tính vào Classic.

## Những trang vẫn dùng Classic

| Nhóm | Mẫu hoặc họ URL |
|---|---|
| Bài tập | `/tags/create`, `/tag/{tagproblem}/assign` |
| Kỳ thi | `/contests/tag/{name}`, `/contest/{contest}/stats` |
| Hồ sơ và điều hành | `/edit/profile/`, `/user/{user}/ban`, `/user/{user}/unban`, `/data/prepare/`, `/misc_config/` |
| Tài khoản | `/accounts/logout/`, đăng ký hoàn tất và đăng ký đóng, hai màn kích hoạt, đổi mật khẩu và thông báo đã đổi, bốn màn đặt lại mật khẩu, đăng nhập 2FA và form bật/tắt 2FA, lỗi đăng nhập liên kết |
| Tổ chức | Tạo tổ chức, trang chủ, thành viên, kho bài, bài nộp, sửa, dung lượng, form xin tham gia, chi tiết yêu cầu, danh sách chờ, nhật ký, đã duyệt, đã từ chối |
| Trạng thái | `/status/oj/` |
| Rút gọn URL | Danh sách, tạo, chi tiết, sửa, xác nhận xóa |

Các biến thể ngoài số đếm cần được duyệt riêng. Bình luận luyện tập đã nằm trong trang đề Ink, kể cả khi mở từ liên kết cũ `?discussion=1#comments`. Các trang lỗi 403, 404, 500 còn thiếu bố cục Ink dùng chung. Tài liệu hướng dẫn viết blog và custom checker cần đối chiếu đích liên kết trước khi tiếp tục dùng lại trong form. Trang thi chính thức và những lượt thi dùng giao diện theo điều kiện hiện có cần kiểm tra riêng với trạng thái thời gian, freeze và quyền xem.

## Dùng lại bố cục theo luồng

| Luồng | Có thể dùng lại | Điểm cần xử lý riêng |
|---|---|---|
| Đề → bài nộp → mã nguồn | Bảng bài nộp, bộ lọc, hàng thao tác kết quả, vùng mã từ trang so sánh source | Bảng tốt nhất thêm hạng và điểm. Trang mã nguồn cần số dòng, xem thô, sao chép và quyền xem theo người nộp. |
| Thành viên → tổ chức | Bảng thành viên cho trang thành viên tổ chức, bảng kho bài và bài nộp cho các danh sách nội bộ, cột nội dung và cột bên cạnh từ trang chủ | Trang tổ chức đặt giới thiệu và tin ở cột chính. Nút tham gia, gửi yêu cầu, xem trạng thái hoặc quản lý được chọn theo quyền và trạng thái. [Trang tổ chức tham chiếu](https://lhpoj.io.vn/organization/le-hong-phong) |
| Hồ sơ → bảo mật | Bố cục đăng nhập Ink cho form đổi mật khẩu, thông báo hoàn tất dùng chung, form báo cáo làm mẫu cho xác nhận | Hồ sơ cần nhóm cài đặt thường dùng và bảo mật. 2FA cần nhãn thiết bị, mã dự phòng và cách quay về khi hủy. |
| Báo cáo → thống kê kỳ thi | Bộ lọc và bảng dữ liệu Ink, bố cục kỳ thi hiện có | Thống kê dùng bảng có tiêu đề, đơn vị và dữ liệu đọc được bằng bàn phím. Biểu đồ bổ sung khi cần so sánh xu hướng. |
| Quản trị và tiện ích | Form Ink hiện có cho tạo, sửa, nhân bản. Một mẫu xác nhận cho thao tác xóa | Hiện rõ đối tượng, hậu quả và đường quay lại. Quota, xuất dữ liệu và số liệu sử dụng cần trạng thái đang xử lý, lỗi và hoàn tất. |

## Thứ tự tiếp theo

1. Giữ liền mạch hành trình làm bài. Hai bảng lời giải tốt nhất, trang mã nguồn, alias bài nộp người dùng và bình luận trong trang đề đã dùng Ink. Phân trang bình luận cập nhật riêng phần thảo luận, và liên kết sâu mở đúng trang chứa bình luận.
2. Hoàn thiện trang sửa hồ sơ, đổi mật khẩu và các trang kết quả tài khoản. Sau đó chuyển các trạng thái 2FA theo cùng mẫu form.
3. Ghép lại cụm tổ chức theo thứ tự trang chủ, thành viên, kho bài, bài nộp, rồi mới đến duyệt yêu cầu và quota. Giữ thông tin cần cho người chưa đăng nhập ở đầu trang.
4. Tiếp tục với thống kê kỳ thi và tiện ích. Duyệt màn hình theo vai trò và trạng thái thực tế, gồm khách, học sinh, tác giả, điều hành, không có dữ liệu và thiếu quyền.
