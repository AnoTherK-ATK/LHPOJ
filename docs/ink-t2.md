# Ink & Paper · T2 luyện tập

T2 mở rộng `LHPOJ_INK_ENABLED=1` đến trang chủ, kho bài, đề, nộp và nộp lại, đăng nhập, đăng ký, các danh sách bài nộp và kết quả. Các tuyến trả dữ liệu như `?results` và fragment chấm cũ tiếp tục dùng hợp đồng hiện có. Fragment Ink nhận `ink=1` trên cùng endpoint kiểm tra quyền.

## Hành trình

1. Tìm tên hoặc mã ở kho bài rồi mở đề. Khách có thể đọc đề trước khi đăng nhập. Sau đăng nhập, đường về mở vùng soạn của đúng bài.
2. Chọn ngôn ngữ đang có judge. Mở CodeMirror từ ô mã khi cần. Trên điện thoại có hai tab giữ cùng editor, trên màn rộng nút soạn mở bố cục hai cột. Đổi theme qua request riêng để giữ mã. Ngôn ngữ chỉ nhận tệp dùng input upload. Khi tắt JavaScript, dùng textarea, input tệp và form Django.
3. Sau POST, trình duyệt chỉ điều hướng khi server redirect tới kết quả có ID xác nhận. Validation giữ bản đang soạn. Khi mất phản hồi, trình duyệt giữ mã, khóa nộp và cho mở danh sách của mình trong tab khác để đối chiếu. Không gửi lại tự động. Khóa nút chỉ áp dụng cho tab hiện tại.
4. Kết quả lấy trạng thái mới từ máy chủ. WebSocket báo có thay đổi. Khi kết nối gián đoạn, giao diện đọc lại qua GET có giãn nhịp. Dừng lấy dữ liệu khi mất quyền và xóa vùng kết quả khỏi màn hình. Khi có WA, “Sửa và nộp lại” mở source của đúng ID, giữ ngôn ngữ cũ và tạo ID mới khi nộp bản sửa.

Ctrl/Cmd+S ghi mẫu ngôn ngữ khi người dùng chủ động yêu cầu. Tải mẫu cũng cần thao tác riêng và chỉ điền vào ô trống. Form từ nguồn của người khác không lưu mẫu. Mã đang soạn giữ trong tab. Các lượt thi hoạt động và chế độ thi chính thức đi qua giao diện hiện hành. Nếu phiên đổi sang thi sau khi mở form luyện tập, POST Ink trả thông báo 409 trước khi tạo bài.

## Bật và kiểm tra

Dùng [cách dựng T0/T1](ink-t0-t1.md). Các lệnh hồi quy chính chạy trên Python 3.12, Node 20 và MariaDB 10.6 trong checkout thử.

```sh
npm --prefix frontend ci
npm --prefix frontend run build
python manage.py check
python manage.py check_ink_assets
python manage.py compilemessages
python manage.py collectstatic --noinput
python manage.py test judge.models.tests judge.utils.tests judge.views.tests judge.tests urlshortener.tests
```

| Kiểm tra | Bằng chứng |
|---|---|
| Django | 215/215 test theo nhãn CI, trong đó có 7 test T2. Qua các ca giữ mã khi form sai ở hai route, đúng ngôn ngữ khi nộp lại, quyền chi tiết và raw, ẩn output và từng test, xác thực, CSRF, tệp sai đuôi và upload qua adapter lưu trữ, chuyển phiên luyện tập sang thi. |
| Chromium | Dùng Django và database thử với máy chấm giả lập. Trang chủ → kho → tìm → đề → đăng nhập → lỗi form → nộp → WA → sửa đúng source → AC. Đã kiểm tra theme và tab trong lúc soạn, nhấp gửi hai lần, tín hiệu WebSocket và lấy lại snapshot, nộp không JavaScript, mất phản hồi sau khi server lưu, đối chiếu đúng ID trong danh sách, refresh bị 403. |
| Build | TypeScript, Vite, manifest và collectstatic qua trên Node 20. CodeMirror và KaTeX được tải theo trang và thao tác. Audit dependency runtime của frontend báo 0 tại thời điểm kiểm tra. |

## Phạm vi nghiệm thu

Đăng nhập và đăng ký có shell Ink. Kích hoạt, OAuth, luồng 2FA và WebAuthn, đổi hoặc đặt lại mật khẩu, bình luận đầy đủ, editorial, source/diff/download và quyền tương ứng vẫn dùng tuyến hiện hành. Đường mở thảo luận ở trang đề chuyển sang bản đầy đủ. Kiểm tra toán trong Chromium dùng công thức dấu ngã và code block. Các biểu thức khác tiếp tục cần bộ mẫu đại diện để kiểm tra tương đương renderer cũ.

Máy chấm và tín hiệu trực tiếp trong phép thử là giả lập. Chưa có buổi thử với học sinh, chưa kiểm thử trên judge thật và chưa mở giao diện trong thi. Tắt cờ theo [biên bản T0/T1](ink-t0-t1.md) để quay lại shell cũ.
