# Đối chiếu danh mục màn hình LHPOJ

Rà theo 127 mẫu path chính trong danh mục `.agents/frontend/lhpoj-danh-muc-trang.md`. Đối chiếu URL resolver, danh sách `LHPOJ_INK_VIEWS`, template chọn theo trạng thái và mã của các điểm chuyển giao diện. Danh mục còn có 17 mẫu phân trang dùng lại màn hình gốc. Số bên dưới biểu thị phạm vi có đường vào Ink theo mã nguồn. Các màn hình theo quyền, cấu hình hoặc dữ liệu vẫn cần ca kiểm thử tương ứng.

| Nhóm | Tổng | Có Ink sau lượt này | Còn Classic | Thao tác |
|---|---:|---:|---:|---:|
| Trang chủ và nội dung | 12 | 11 | 0 | 1 |
| Bài tập, tác giả và tag | 23 | 23 | 0 | 0 |
| Bài nộp | 6 | 6 | 0 | 0 |
| Kỳ thi | 21 | 21 | 0 | 0 |
| Thành viên và tài khoản | 29 | 29 | 0 | 0 |
| Tổ chức | 18 | 18 | 0 | 0 |
| Báo cáo, thông báo và trạng thái | 13 | 13 | 0 | 0 |
| Rút gọn URL | 5 | 5 | 0 | 0 |
| **Tổng** | **127** | **126** | **0** | **1** |

`/about/` và `/about/comment/` tính vào hai FlatPage có thể dùng Ink qua middleware. `/post/{id}-{slug}/delete` xử lý POST từ bước xác nhận trên form sửa blog.

## Các màn hình đã chuyển trong lượt này

| Nhóm | Màn hình và thao tác |
|---|---|
| Hồ sơ và điều hành | Sửa hồ sơ với Ace, chỉnh thứ tự tổ chức, cấm và bỏ cấm thành viên, xuất dữ liệu cá nhân, cấu hình site và tải ảnh thương hiệu |
| Tài khoản | Kết quả đăng xuất, đăng ký, kích hoạt và đăng nhập liên kết. Đăng nhập 2FA, bật, làm mới, tắt, mã dự phòng và quản lý khóa bảo mật theo cấu hình |
| Tổ chức | Tạo tổ chức, sửa tổ chức và trang quản lý dung lượng |
| Trạng thái | `/status/oj/` với bộ chọn thời gian và các biểu đồ hiện có |
| Rút gọn URL | Danh sách, tạo, chi tiết, sửa, xác nhận xóa |

Các biến thể ngoài số đếm cần được duyệt riêng. Bình luận luyện tập đã nằm trong trang đề Ink, kể cả khi mở từ liên kết cũ `?discussion=1#comments`. Trang lỗi 403, 404 và 500 dùng chung bố cục ngoài danh mục chính. Tài liệu hướng dẫn viết blog và custom checker cần đối chiếu đích liên kết trước khi tiếp tục dùng lại trong form. Trang thi chính thức và những lượt thi dùng giao diện theo điều kiện hiện có cần kiểm tra riêng với trạng thái thời gian, freeze và quyền xem.

## Dùng lại bố cục theo luồng

| Luồng | Có thể dùng lại | Điểm cần xử lý riêng |
|---|---|---|
| Đề → bài nộp → mã nguồn | Bảng bài nộp, bộ lọc, hàng thao tác kết quả, vùng mã từ trang so sánh source | Bảng tốt nhất thêm hạng và điểm. Trang mã nguồn cần số dòng, xem thô, sao chép và quyền xem theo người nộp. |
| Thành viên → tổ chức | Bảng thành viên cho trang thành viên tổ chức, bảng kho bài và bài nộp cho các danh sách nội bộ, cột nội dung và cột bên cạnh từ trang chủ | Trang tổ chức đặt giới thiệu và tin ở cột chính. Nút tham gia, gửi yêu cầu, xem trạng thái hoặc quản lý được chọn theo quyền và trạng thái. [Trang tổ chức tham chiếu](https://lhpoj.io.vn/organization/le-hong-phong) |
| Hồ sơ → bảo mật | Bố cục đăng nhập Ink cho form đổi mật khẩu, thông báo hoàn tất dùng chung, form báo cáo làm mẫu cho xác nhận | Hồ sơ cần nhóm cài đặt thường dùng và bảo mật. 2FA cần nhãn thiết bị, mã dự phòng và cách quay về khi hủy. |
| Báo cáo → thống kê kỳ thi | Bộ lọc và bảng dữ liệu Ink, bố cục kỳ thi hiện có | Thống kê dùng bảng có tiêu đề, đơn vị và dữ liệu đọc được bằng bàn phím. Biểu đồ bổ sung khi cần so sánh xu hướng. |
| Quản trị và tiện ích | Form Ink hiện có cho tạo, sửa, nhân bản. Một mẫu xác nhận cho thao tác xóa | Hiện rõ đối tượng, hậu quả và đường quay lại. Quota, xuất dữ liệu và số liệu sử dụng cần trạng thái đang xử lý, lỗi và hoàn tất. |

## Phạm vi theo cấu hình

Các màn hình dùng Ink khi `LHPOJ_INK_ENABLED=1` và thỏa điều kiện quyền, trạng thái thi và cấu hình của từng tính năng. Xuất dữ liệu cá nhân cần bật `DMOJ_USER_DATA_DOWNLOAD`. Khóa bảo mật dùng cấu hình WebAuthn của site. `/accounts/2fa/refresh/` dùng lại màn hình thiết lập 2FA và nằm ngoài 127 mẫu chính.
