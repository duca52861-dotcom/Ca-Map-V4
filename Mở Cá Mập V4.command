#!/bin/zsh
set -eu
cd "${0:A:h}"
export PATH="/opt/homebrew/opt/ffmpeg-full/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
url=http://127.0.0.1:8846/
if /usr/bin/curl -fsS --max-time 2 "$url" 2>/dev/null | /usr/bin/grep -q 'name="ca-map"'; then
  /usr/bin/open "$url"
else
  echo "Đang mở phòng dựng trên máy. Giữ cửa sổ này khi dùng và bấm Control-C để dừng."
  exec ./ca-map studio --open
fi
