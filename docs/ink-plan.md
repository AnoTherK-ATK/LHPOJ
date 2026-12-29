# LHPOJ · Kế hoạch chuyển sang Ink & Paper

**Quyết định đề xuất** — Bắt đầu bằng một bản thử nội bộ trên `/problems/`. Mở thử cho học sinh khi các em đi được từ tìm đề đến sửa sau WA, kể cả lúc mạng chập chờn. Chỉ bật trong thi sau khi kiểm chứng phòng thi, bảng điểm và quyền ở T3.

Nhánh `frontend` trùng `site` tại `888759af20b5cef619c60c3fc074bfdb0a3eabda`. [Chỉ mục URL và template](ink-index.md) dùng để tìm từng đường dẫn, tên view, include và dấu hiệu phụ thuộc trước khi tách công việc. Giữ nguyên URL, hành vi Django, phân quyền, cách chấm, rating, giao thức judge và schema. Exam Archive nằm ngoài mốc này.

## 1. Phạm vi khảo sát và giới hạn

- Đã đọc tự động toàn bộ 885 tệp trong Git archive, gồm 800 tệp không chứa byte NUL, phân tích cú pháp 425 tệp Python. Chỉ mục có 256 dòng khai báo URL, 232 tên phân biệt, 250 tệp dưới `templates/`. Một dòng có thể đại diện cả danh sách và trang con. Đây là kiểm kê tĩnh, chưa chứng minh mọi nhánh chạy đúng.
- Hai submodule chưa khởi tạo tại chỗ. Đã kiểm kê bản lưu theo đúng SHA của [libs](https://github.com/DMOJ/site-assets/tree/2681309a5ddd3482e699761488c75d9a62a626ec) và [vnoj](https://github.com/VNOI-Admin/vnoj-static/tree/a9b1c5317a7963550d88bb1eb7c3be68cdd245c7) trong bộ nhớ. Có jQuery, Select2, noUiSlider, Ace, MathJax, diff, font và lịch. Cần khởi tạo trong checkout thử trước khi chụp giao diện cũ.
- Đối chiếu ba tài liệu cục bộ trong `.agents/frontend/` và 12 cặp HTML/PNG Stitch. Hai hướng dẫn migration/Vite và bộ sticker `components/` được nhắc tới không có trong thư mục. Dùng hành vi backend làm chuẩn nghiệp vụ, UX cho hành trình, technical_specs cho cách chuyển. Bản mẫu chỉ để duyệt bố cục.
- Đã chạy `git status -sb`, `git rev-parse HEAD`, `git submodule status` và thử `python -B manage.py check` bằng Python của Codex. Dừng ở import MySQLdb rồi pymysql, chưa đến Django. Thiếu `dmoj/local_settings.py` cục bộ. Node cục bộ 24.22.3. Chưa chạy CI, kiểm thử trình duyệt hoặc đo hiệu năng. Không dùng dữ liệu và dịch vụ thật.

## 2. T0 · Đóng mốc trước khi đổi giao diện

**T0.1 — Dựng môi trường lặp lại được.** Dùng checkout thử riêng ở SHA trên, Linux, Python 3.12, MySQL 8 cổng 13306, Node 20.x theo [CI](../.github/workflows/build.yml). Kiểm tra bản Node cụ thể trước khi khóa Vite và plugin. [Requirements](../requirements.txt) quy định Django ≥4.2 và <5, django_jinja ≥2.5.0. Ghi phiên bản thực cài và collation. Kiểm tra lại tìm kiếm trên MariaDB 10.6 trước khi mở thử. Cấu hình thư mục dữ liệu đề, static, mail, cache, task và sự kiện riêng. Giả lập judge. Không dùng database web hoặc ticket khác.

Trong checkout thử mới, tạo local settings từ [cấu hình CI](../.ci.settings.py) nếu chưa có, bổ sung đường dẫn theo [README](../README.md). Chạy trong môi trường ảo sau khi dịch vụ test sẵn sàng.

```sh
git submodule update --init --recursive
python -m pip install -r requirements.txt coverage
npm ci
./make_style.sh
npm run format:check
python manage.py compilejsi18n
python manage.py check
python manage.py test judge.models.tests.test_problem judge.utils.tests.test_infinite_paginator judge.views.tests.test_submission judge.views.tests.test_contest
coverage run --source=. manage.py test judge urlshortener
```

Giữ job flake8 và các job dịch. Root npm chỉ có script format cho websocket. [make_style.sh](../make_style.sh) chạy Sass và PostCSS hai lượt, cùng dùng `resources/vars.scss`, nên chạy tuần tự. Giữ nguyên lockfile v3. Tách lỗi môi trường, lỗi cũ tái hiện được và lỗi mới trong biên bản.

**T0.2 — Tạo bộ dữ liệu chung.** Dựa trên `judge/models/tests/util.py` và test sẵn có. Tách khách, chủ bài nộp, bạn khác, giáo viên có và thiếu quyền, tác giả, ban tổ chức. Hai tổ chức với một người thuộc cả hai. Có bài công khai, riêng, ẩn test, chỉ nhận tệp, đề dài có dịch, lời giải hẹn giờ, tài khoản chưa rating, AC rồi WA, điểm một phần và chấm lại. Kỳ 12 bài có đồng hạng, lượt ảo, khóa bảng, hết giờ. Dùng đồng hồ giả. Tạo riêng kỳ đủ điều kiện replay.

**T0.3 — Lưu bằng chứng.** Chụp trang cũ ở 390 và 1366 px, sáng/tối. Ghi mã phản hồi, chuỗi redirect, tên trường, số truy vấn, byte JS/CSS và thời gian phản hồi trên cùng fixture. Lưu kết quả đã loại dữ liệu riêng theo SHA, vai trò và URL. Test view hiện có thiên về queryset bài nộp và công khai đề thi. Bổ sung test render kho bài trước khi sửa. Chỉ qua T1 khi chạy lại được ca cũ và giải thích được lỗi nền.

## 3. T1 · Một URL xuyên suốt từ build tới trình duyệt

| Thứ tự | Phần việc và tệp dự kiến | Điều kiện gộp |
|---|---|---|
| 1A | Thêm `frontend/package.json`, lock riêng, Vite, TS strict, Tailwind, `src/main.ts`, CSS token và font Việt. Thêm django-vite tương thích vào requirements, đăng ký helper qua `judge/jinja2/`, cấu hình trong `dmoj/settings.py`, bỏ qua output trong .gitignore, thêm job build riêng. | `npm --prefix frontend ci` và `npm --prefix frontend run build` gồm kiểm kiểu. Dùng `Path(BASE_DIR) / 'static_vite'`, manifest.json ở gốc output, entry khớp Jinja. Build trước collectstatic. Kiểm tra prefix static, font, CSS, chunk khi tắt HMR. Thiếu manifest phải chặn phát hành Ink, cờ tắt vẫn render cũ. |
| 1B | Thêm bộ chọn template sau middleware, `templates/base_ink.html`, macro tên, verdict, lỗi và phân trang dùng ngay. Giữ `base.html`, compressor và CSS cũ tách biệt. | Cờ đề xuất `LHPOJ_INK_ENABLED=False` và `LHPOJ_INK_VIEWS` chỉ cho `problem_list`. Cùng quyết định cho SSR và GET tăng cường. Ban đầu giữ người đang thi trên giao diện cũ. Test hai URL cùng kế thừa ProblemList và đường dẫn tổ chức. |
| 1C | Tạo `templates/ink/problem/list.html`, `_results.html`, form GET và test mới `judge/views/tests/test_problem_list.py`. Chọn template trong `judge/views/problem.py` theo URL name chính xác. | Không JS vẫn lọc, sắp xếp, phân trang, mở đề và chọn ngẫu nhiên đúng quyền. So sánh danh sách ID, thứ tự, liên kết với trang cũ. |
| 1D | Thêm `src/core/{theme,lifecycle,csrf}.ts`, `src/features/filters.ts` và test trình duyệt. Alpine quản lý menu và hộp thoại. HTMX chỉ tăng cường GET. | AT01–03, AT10–11 áp dụng, UX01/07–11 tương ứng. Thử tắt cờ trên cùng URL. Không đưa editor, sự kiện chấm, Svelte hoặc admin vào T1. |

### Hợp đồng kho bài cần khóa trong test

[URL](../dmoj/urls.py#L115) → [ProblemList](../judge/views/problem.py#L592) → [sort](../judge/utils/views.py#L78) và [phân trang](../judge/utils/infinite_paginator.py#L134) → [list](../templates/problem/list.html) → [form](../templates/problem/search-form.html), tabs và `list-pages.html`.

1. GET không tham số đọc bốn lựa chọn từ session. Khi có query, từng cờ chỉ đúng nếu bằng `1`. [Checkbox cũ](../templates/problem/list.html#L68) POST có CSRF, mang lựa chọn trong **query string**. [View](../judge/views/problem.py#L785) ghi hoặc xóa khóa rồi redirect. Giữ POST thường khi đổi tùy chọn lưu phiên, dùng GET cho tìm và phân trang. Xóa lọc phải kiểm tra cả phiên sau khi mở lại URL trống. Không đưa token vào URL.
2. Dùng `search`, `category` là ID ProblemGroup, `type` lặp theo OR rồi distinct, `point_start`, `point_end` bao gồm biên, `full_text` khi có FTS, `hide_solved` khi đăng nhập, `has_public_editorial`, `show_types`. Dùng hai ô số có nhãn, thử giá trị 0, số thập phân, tập rỗng và một mức điểm. Không lấy biên giả của slider làm điều kiện lọc. Tìm thường xét mã, tên, nguồn và tên dịch. Test “buoc nhay”, ký tự có dấu, FTS tắt/bật và lỗi cú pháp 400. Chưa có bộ lọc contest trong view. Chỉ dùng nhóm Derank nếu dữ liệu khớp, nếu thiếu thì dẫn đến phòng thi và ghi riêng phần UX01 chưa đạt.
3. Giữ `order` mặc định `-date`, link do server tạo, `page` dạng query, 50 dòng. Đổi lọc về trang đầu. Test 0/1/49/50/51/100 dòng, trang sai, chế độ tiết kiệm và sort theo solved/type có thể nạp toàn queryset. InfinitePage không cung cấp tổng chính xác. Hiện “Trang 2 · 50 bài trên trang” theo dữ liệu thật. Không thêm COUNT toàn kho. Kiểm tra 1/25/50 dòng để phát hiện N+1.
4. Giữ `Problem.available`, ngoại lệ tác giả/curator/tester, trạng thái khóa và tên dịch. Tách “Lời giải” theo ngày công bố khỏi “Của tôi” theo completed/attempted. Không suy WA/TLE từ đã thử. Khách không có trạng thái cá nhân. Test đã AC rồi WA, ẩn đã giải, điểm 0, bài riêng, bài nóng và giới hạn lời giải trong thi. [RandomProblem](../judge/views/problem.py#L805) chặn trong thi, trả lại query khi rỗng. [Kho tổ chức](../judge/views/organization.py#L646) có quyền và template riêng.
5. Giữ `#problem-filters` và aria-live ngoài `#problem-results`. Ban đầu trả trang đầy đủ, dùng hx-select và outerHTML lấy đúng một gốc gồm bảng, số dòng và phân trang. Không chạy script nhúng. Hủy GET cũ, thử B về trước A. Chỉ push URL khi xác nhận. Back/Forward phục hồi cả input, dòng, cuộn và focus bằng URL cùng mốc dòng, tránh lưu HTML riêng. Nếu tách fragment sau này, phân biệt Vary theo HX-Request và restore, giữ Vary cũ và tránh cache chung. Hết phiên chuyển toàn trang, 403/400 giữ thông báo đúng, không lặp POST.
6. Khởi tạo một lần cho mỗi phần tử, dọn listener, timer, request và subscription trước swap. Bỏ kết quả import nếu phần tử đã rời DOM. Sau 10 lần lọc, mỗi thao tác chỉ phát một yêu cầu. Cùng origin mới gửi CSRF cho phương thức ghi.

### Quy tắc dùng chung

- Giữ block title, meta, media, js_media, title_row, content_title, header, title_ruler, body, bodyend, dịch, thông báo, điều hướng theo quyền, logo subdomain và chế độ thi. Ưu tiên sáu mục Trang chủ, Danh sách bài, Các bài nộp, Thành viên, Các kỳ thi, Thông tin. Bảo toàn mục động của NavigationBar trong menu phụ. Auth chỉ giữ thương hiệu và theme.
- Dùng khung 1200 px theo đặc tả kỹ thuật thay cho 1280 px của design system, mở tới 1440 cho editor và ma trận thi. Kho bài toàn chiều ngang như ảnh. Trang chủ 8/4. Thanh 52 px navy, dấu OJ vàng, nền giấy sáng hoặc than ấm. Token CSS theo vai trò, viền 1/2 px, góc 2–8 px. Fraunces tiêu đề, Noto Sans giao diện 14/22 và nội dung 16/26, JetBrains Mono cho mã và số căn phải, bảng 13/19. Không tải avatar, icon font, CDN mẫu hay script giả lập.
- [Context](../judge/template_context.py#L90) đã đọc profile hoặc cookie `site_theme`. Ưu tiên giá trị server, giữ `auto` theo hệ điều hành. Với khách chưa có cookie mới xét `lhpoj-theme` như lựa chọn cũ. Đổi qua POST `set_theme` với CSRF và next nội bộ. Khi soạn bài, cập nhật màu tại chỗ và lưu qua request riêng, tránh reload mất mã. Thử storage bị chặn, đăng nhập/đăng xuất và chuyển shell. Áp lớp trước CSS.
- Hạng lấy từ [ratings.py](../judge/ratings.py#L195), dùng bảng màu chữ theo technical_specs, giữ dấu hạng gốc và chữ đầu Legendary. Test chưa rating và ngay dưới/đúng 1200, 1400, 1600, 1900, 2200, 2300, 2400, 2600, 2900. 2156 thuộc Candidate Master. Verdict có mã, diễn giải, đơn vị, phân biệt 0 và thiếu dữ liệu. Mã lạ giữ nguyên, không quy lỗi hệ thống thành WA.

## 4. T2 · Hoàn thành vòng luyện tập

**2A — Đề và tài khoản, màn 03 và 12.** Trước khi nhân rộng, duyệt `derank19_sep` hoặc fixture tương đương ở 390/1366 px với khách, học sinh và tác giả. [ProblemDetail](../judge/views/problem.py#L444) cấp bản dịch, giới hạn, thông báo, form và ngữ cảnh thi. Giữ URL đề, raw, PDF, comments và editorial. Mở một cột, từ 1024 px mở song song editor, dưới 768 px dùng tab giữ cuộn và cùng instance, khoảng giữa dùng một cột. Điểm kho 0.45 và điểm thi 300 là fixture. Ghi đơn vị từ ngữ cảnh thực, điểm lần nộp và điểm tốt nhất tách riêng. Không thêm nút chuyển phiên giả.

Giữ đăng nhập bằng tên tài khoản, password manager, next nội bộ, OAuth, đăng ký đóng, kích hoạt, đổi/đặt lại mật khẩu, 2FA, mã dự phòng, WebAuthn, logout. Kiểm tra quay về phiên thi sau xác thực. Giữ 403/404/500, generic-message, 502 độc lập và màn chờ tác vụ. Trang chủ tối giản (01) có lối vào kho và ưu tiên lượt thi đã tham gia.

**2B — Hai cửa nộp và nộp lại.** [Đề](../judge/views/problem.py#L509) phân biệt bình luận với nộp bằng source trong POST hoặc submission_file trong FILES. [ProblemSubmit](../judge/views/problem.py#L820) dùng cùng tên URL cho submit và resubmit, trả 404 cho lần nộp file_only, kiểm tra chủ sở hữu hoặc quyền resubmit_other. Dùng chung [mixin](../judge/views/problem.py#L250) và [form](../judge/forms.py#L368). Không để nguồn lẫn vào form bình luận. Kiểm tra form lỗi render lại vẫn giữ mã tại cả hai cửa.

- Giữ multipart, CSRF, source tối đa 65536 ký tự, language theo queryset, judge theo quyền, file_only theo ngôn ngữ, đuôi và dung lượng tệp. Cho phép chọn lại tệp khi trình duyệt xóa lựa chọn. Kiểm tra thiếu máy chấm, cấm nộp, giới hạn tải 429, lượt còn lại 0 so với không giới hạn, quota tổ chức, thi thật/ảo.
- Thay riêng widget Ace ở Ink bằng textarea thật, nạp CodeMirror 6 khi mở, đồng bộ trước serialize. Giữ Ctrl/Cmd+O, kéo thả và Ctrl/Cmd+S chủ động lưu mẫu theo ngôn ngữ. Ưu tiên mã nộp lại hoặc form lỗi. Chỉ nạp mẫu vào trường trống/chưa sửa, bỏ phản hồi template đến trễ. Không tự lưu nháp, mã người khác, file, bình luận hay token. Thử 100 dòng, đổi theme/tab/ngôn ngữ, mất chunk và tắt JS.
- [Luồng ghi](../judge/views/problem.py#L338) tạo Submission, ContestSubmission nếu phù hợp và SubmissionSource rồi gọi judge, redirect tới submission_status. Form thường là đường dự phòng. Với JS, khóa gửi ngay khi hợp lệ, giữ bản đang soạn trong RAM, POST một lần. Chỉ chuyển sang theo dõi khi xác nhận redirect kết quả đúng nguồn. Phân biệt HTML lỗi form, thông báo nghiệp vụ trả 200, 403, 429 và login. Mất phản hồi thì báo “Chưa xác nhận được bài nộp. Kiểm tra bài nộp của tôi trước khi gửi lại.” Không tự retry hoặc gán ID mới nhất.
- **Điểm cần kiểm chứng trước khi mở trong thi** — ContestMiddleware cập nhật participation mỗi request. Nếu hết giờ giữa GET và POST, kiểm tra server có còn nhận bài như luyện tập hay không. Khóa thao tác khi biết hết giờ và cho mở luyện tập riêng. Nếu backend chưa bảo đảm ý định phiên khi sát hạn, tách thay đổi nghiệp vụ để duyệt và giữ luồng thi cũ. Khóa nút không bảo đảm xử lý đúng một lần giữa nhiều tab.

**2C — Nhật ký và kết quả, màn 04–05.** Theo [submission.py](../judge/views/submission.py) và `templates/submission/`. Giữ danh sách chung, của tôi, theo người, bài, kỳ, tổ chức và xếp hạng từng đề. Dùng nhiều language/status, organization, trang trong path khi có. Dòng mới báo số lượng, tránh nhảy cuộn. Mở kết quả theo thứ tự verdict, điểm, giới hạn, nhóm test, mã và sửa. WA sau AC vẫn đã giải.

- [Status](../templates/submission/status.html#L3) dùng EVENT_LAST_MSG và kênh theo id_secret. Sự kiện chỉ báo cần đọc lại `submission_testcases_query?id=…`. Mỗi ID một GET đang chạy và một dấu cần cập nhật. Nhánh fail cũ chỉ log, có thể giữ blocked. Giải phóng trong finally, gộp sự kiện, đồng bộ sau reconnect, polling lùi dần có giới hạn khi cần. Dừng khi xong, mất quyền hoặc rời trang. Rejudge cùng ID phải đọc lại trạng thái. Không ghi kênh hoặc mã vào log.
- Test [quyền](../judge/views/submission.py#L234) chi tiết, can_view_test, can_view_testcase_status, can_view_batch_status, can_view_feedback, source, raw, download, abort, rejudge. Với [diff](../judge/views/submission.py#L138) đảo hai ID được phép/bị chặn và thử file_only. So nội dung phản hồi thô lẫn DOM, JSON, thuộc tính data. Không đưa dữ liệu ẩn xuống client.
- [Cấu hình toán](../resources/mathjax_config.js) dùng dấu ngã và ngoặc TeX nội dòng, hai dollar và ngoặc vuông dạng khối. So HTML sau Markdown với KaTeX trên đề, bảng, bình luận, escape và dollar đơn. Loại trừ pre/code/textarea/editor và vùng đã render. Giữ renderer cũ cho phần chưa tương đương. Không mang jQuery từ mathjax-load.html vào Ink.

**Qua T2** khi AT04–07/09, UX01–05 và kiểm tra dùng chung đạt. Thử với 5 học sinh mới và đã thi, không gợi ý. Mục tiêu ít nhất 4/5 tìm được bài 4, phân biệt điểm, hiểu WA và quay lại sửa, không ai nộp nhầm phiên.

## 5. T3 · Thi và tổ chức, màn 07–08

1. **Lịch và phòng thi.** Danh sách đang/sắp/đã thi, riêng tư, tag, lịch tháng, iCal, giờ 24h và múi giờ. Giữ register, join, mã vào, điều khoản, thi thử, leave có xác nhận, thông báo, làm rõ, bài, lượt còn lại, thống kê, bình luận và đường tới bài nộp. Phân biệt chưa mở, đã đăng ký, đang dự và hết giờ theo server. Chạy thử trên kỳ đã kết thúc trước khi mở cho kỳ mới.
2. **Lớp.** Kiểm tra subdomain, logo, danh sách tổ chức, thành viên, đề, kỳ, bài nộp, xin vào, duyệt, quota và sử dụng. Cùng người ở hai tổ chức phải thấy đúng quyền từng nơi. So sánh kho riêng với kho chung và đường từ lớp đến bài nộp từng học sinh.
3. **Bảng chính.** [ranking.html](../templates/contest/ranking.html#L505) hiện để trống ranking-container. [View](../judge/views/contests.py#L1060) cấp ranking_json và GET có data. Tạo bảng SSR mới từ cùng dữ liệu đã lọc trước khi mount Svelte. Phân biệt participations, hàng cá nhân hạng ??? và nhánh virtual chỉ có own/subs. Khi thiếu dữ liệu xếp hạng, giữ thông tin hợp lệ và đường về bảng cũ. Không suy bảng đầy đủ từ own. Chỉ thay DOM sau khi mount thành công.
4. **Các biến thể.** Bảng public yêu cầu code hợp lệ. Official có thể dùng CSV, redirect ngoài hoặc cờ ghost. Giữ kiểm tra quyền, show_virtual trong session, cache theo trạng thái và ngôn ngữ, ngoại lệ quản trị/cá nhân. Không lưu code truy cập vào telemetry. Khi freeze hoặc mở băng, hủy GET cũ, lấy snapshot mới. So HTML, JSON, ô chi tiết và CSV cùng phạm vi. Không lẫn điểm ẩn qua dữ liệu cũ.
5. **Replay.** [can_replay](../judge/models/contest.py) yêu cầu khách truy cập được, kỳ đã hết, frozen_last_minutes bằng 0, cho xem bảng và không phải IOI mới. [Nguồn version](../judge/views/contests.py#L1326) là dữ liệu. Giữ cách máy chủ kiểm version. Tách live/replay, tắt replay khi hiển thị lượt ảo, lấy lại snapshot khi thoát. Đối chiếu tính toán hiện có trong [contest-replay.js](../resources/contest-replay.js) với từng thể thức, tách phần phụ thuộc jQuery, không viết thuật toán chấm mới. Dùng Svelte chỉ cho hai thành phần bảng và replay.
6. **Qua T3** khi AT08/UX06 đạt cho từng vai trò, trước/trong/sau freeze, có và không cache, mất mạng, tên dài, đồng hạng, penalty, first solve, ghost, lượt ảo. Chạy so song song với bảng cũ trên cùng fixture cho default, ICPC, AtCoder, ECOO, IOI, legacy IOI và VNOJ theo registry. Xác minh cả trường hợp replay phải bị từ chối.

## 6. T4 · Cộng đồng và hỗ trợ

| Gói | Phạm vi và điểm nghiệm thu |
|---|---|
| 4A · Trang chủ 01, blog 09 | Hoàn thiện bảng tin, bài ghim, cột bài mới và đóng góp, bỏ lời chào lặp. Giữ home, /blogs/, /posts/, bài theo slug và trang theo tác giả. Ẩn khối không có dữ liệu. Blog, editorial, preview và bình luận giữ lọc Markdown, bảng, toán và code. Thử bài chưa công bố và lời giải bị khóa cả ở URL comments. |
| 4B · Thành viên 06, hồ sơ 10 | Bảng chung, tìm tài khoản, hàng cá nhân, đồng hạng, đóng góp, tổ chức, lịch sử thi và bài đã giải. Chỉ vẽ biểu đồ khi có dữ liệu. Tách hồ sơ công khai khỏi sửa tài khoản, token, xuất dữ liệu và quyền tải. Kiểm tra màu hạng giữa các màn. |
| 4C · Thông tin 11 | Flatpage, giấy phép, magazine, trạng thái OJ, máy chấm, runtime và ma trận phiên bản. Đọc dữ liệu vận hành thật từ view. Thử máy offline, dữ liệu thiếu, bảng rộng. Tách tag cộng đồng, tag kỳ thi và dạng bài, giữ tùy chọn tránh lộ gợi ý. |
| 4D · Tương tác ngoài mẫu | Bình luận, lịch sử, vote, ticket chung/theo bài, thông báo và đánh dấu đã đọc. Phân biệt câu hỏi riêng, ghi chú nội bộ và bình luận công khai. Kiểm tra quyền, CSRF, lỗi form, mở/đóng và link quay lại trước khi tăng cường POST. Không tự lưu nội dung. |

Qua T4 khi AT09, UX07–10 và liên kết cũ đạt, kể cả truy cập từ email, feed, phiên hết hạn và 10 lần thay vùng nội dung.

## 7. T5 · Công cụ và tháo phụ thuộc

- **5A** — Tạo, sửa, nhân bản, xóa đề, quản lý nhóm/dạng, nhập và cập nhật Polygon, test_data, tệp, xem trước, diff dữ liệu đề. Kiểm tra người được phép, dữ liệu sai, upload gián đoạn, tiến trình và đường quay lại.
- **5B** — Quản lý bài nộp, preview rejudge, rescore, tạo/sửa kỳ, thông báo, loại thí sinh, MOSS, xuất dữ liệu, soạn/sửa/xóa bài viết. Hiển thị phạm vi tác động theo server, xác nhận thao tác khó đảo ngược, theo dõi task đang chờ/thành công/lỗi. Chạy trên fixture và task giả.
- **5C** — Giữ giao diện cũ cho admin, shorteners và misc_config đến khi có test riêng. Đối chiếu [chỉ mục](ink-index.md) với widget Django, django_ace, Martor, Select2, preview, formset, admin, CSS và bundle tải động. Bảo toàn API sync, feed, sitemap, PDF, i18n, redirect, tải tệp, websocket và bridge. Chỉ gỡ từng phụ thuộc khi tìm tĩnh và Network đều xác nhận không còn người dùng. Không xóa pipeline root cùng lúc với chuyển trang cuối.

## 8. Kiểm tra và phát hành mỗi đợt

- **AT10, UX08–09** — 360/390/768/1024/1366/1440 px, sáng/tối, zoom 200%, bàn phím và trình đọc màn hình. Tab, Shift+Tab, Enter, Esc, focus không bị che, trả focus sau dialog. Vùng chạm 44 px, dấu Việt không bị cắt, tương phản chữ thường ≥4.5:1, chữ lớn và biên cần thiết ≥3:1 trên cả dòng chọn. Tôn trọng giảm chuyển động. Chỉ vùng mã, toán rộng và ma trận thi cuộn ngang. Cmd/Ctrl+K không chặn thao tác editor.
- **AT11, UX10–11** — Kiểm tra production sau `python manage.py collectstatic --noinput` với static root riêng, không dev server. So request, console, query, byte tải và thời gian với T0. Trang Ink không phụ thuộc jQuery. Home, bảng chung, blog không tải editor. Svelte chỉ ở bảng thi. Không có flash theme, lỗi chunk hoặc tải avatar. Mục tiêu p75 thực địa LCP ≤2.5 s, INP ≤200 ms, CLS ≤0.1. Hiện chưa đo. Báo cáo lab riêng.
- **Biên bản** — Ghi SHA, cờ, URL, vai trò, fixture, lệnh, kết quả từng mã AT/UX, ảnh, lỗi tồn, test bỏ qua và lý do. Chạy lại CI, `git diff --check` và `git status --short`. Không đánh dấu đạt khi thiếu bằng chứng.
- **Mở thử** — Bật theo nhóm URL và người dùng ngoài giờ thi. Giữ phiên bản giao diện ổn định suốt lượt, kể cả khi đổi cấu hình giữa hai request. Trước T3 chỉ cho nhóm luyện tập dùng Ink. Nếu chưa có cơ chế cố định phiên bản theo lượt, tiếp tục dùng giao diện cũ trong thi.
- **Quay lui** — Diễn tập tắt từng nhóm và tắt toàn bộ khi cùng URL còn mở ở tab khác. Giữ cả hai bundle, kiểm tra lại trang cũ, quyền, lựa chọn theme và ID nộp. Khi sai điểm, lộ dữ liệu, mất mã hoặc gửi trùng, dừng mở rộng ngay. Không ép reload tab đang soạn, tự gửi lại, rejudge hoặc đổi schema.

**Việc đầu tiên khi được giao triển khai** — Hoàn tất T0.1–T0.3 rồi làm 1A–1D. Hai quyết định về tìm không dấu/lọc theo kỳ và bảo đảm phiên nộp sát giờ cần kết quả kiểm thử backend trước khi cân nhắc thay đổi ngoài frontend.
