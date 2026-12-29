# Sample input/output theo testcase

Trong mô tả đề hoặc lời giải, dùng khối Markdown có ngôn ngữ `sample`.
`[input]` và `[output]` mở hai phần. `[case 1]`, `[case 2]`, … đánh dấu
ranh giới testcase, có thể gồm nhiều dòng. Số testcase phải liên tiếp từ 1
và giống nhau ở cả input lẫn output. Dữ liệu trước `[case 1]` là phần chung,
ví dụ số lượng testcase; phần này không được highlight.

````markdown
```sample
[input]
2
[case 1]
2
BB
[case 2]
3
RBR
[output]
[case 1]
2
[case 2]
1
```
````

Hover một testcase sẽ làm nổi cả input và output, hiện số thứ tự trong lề
riêng ngoài vùng dữ liệu. Tab để focus bằng bàn phím; chạm/click để giữ
highlight, Escape để bỏ chọn. Có thể chọn và copy dữ liệu trực tiếp hoặc dùng
nút Copy của từng phần: số testcase và các marker không nằm trong nội dung copy.
Phần chung (số `2` ở ví dụ) vẫn được copy nguyên vẹn.

Giữ nguyên khoảng trắng trong dữ liệu. Không thêm dòng trống giữa các case
trừ khi đó thực sự là dữ liệu mẫu. Dành riêng các dòng `[input]`, `[output]`,
`[case N]` cho cú pháp điều khiển. Khối sai cú pháp sẽ hiển thị như code thông
thường để tác giả thấy và sửa. Mỗi khối `sample` là một ví dụ độc lập.

Giao diện tương tác áp dụng cho Ink; HTML vẫn đọc/copy được khi JavaScript tắt.
Các sample cũ không có marker tiếp tục hiển thị như trước.
