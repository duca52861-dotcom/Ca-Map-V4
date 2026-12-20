"""Generate a portable source inventory. Source videos stay out of the repository."""
import html
from pathlib import Path
from urllib.parse import urlsplit
import json
from camap.common import ROOT, STATE, read, sha


def cell(text):
    return html.escape(" ".join(str(text).split())).replace("|","&#124;").replace("[","&#91;").replace("]","&#93;")


def link(text,url):
    if not url:
        return cell(text)
    loc=urlsplit(url)
    if loc.scheme not in ("http","https") or not loc.hostname:
        return cell(text)
    return "["+cell(text)+"](<"+url.replace(">","%3E")+">)"


def main():
    base=STATE/"public-eval"
    docs=ROOT/"docs"
    lines=["# Nguồn clip thử nghiệm", "",
           "Thử tại máy ngày 19/12/2026. Lưu tệp gốc cùng mã SHA-256 trong kho dữ liệu riêng. Gói mã không chứa bản sao video.",
           "", "Nhóm Wikimedia Commons dùng cho kiểm tra nội bộ. Clip có thể được lấy mẫu, thay khung dọc, cắt ngắn, chèn chữ và ghép nhạc khi chạy thử. Giữ thông tin tác giả, giấy phép và thay đổi khi dùng lại. Các thử nghiệm không xác nhận quyền quảng cáo nhãn hàng hay hình ảnh cá nhân.",
           "", "Nhóm [Objectron của Google Research](https://github.com/google-research-datasets/Objectron) chỉ dùng tính toán theo [C-UDA-1.0](https://github.com/google-research-datasets/Objectron/blob/master/LICENSE). Chỉ đo giải mã và tìm kiếm. Ứng dụng từ chối đường dẫn kho này khi nhận đề quảng cáo. Bài báo của Ahmadyan và cộng sự, [CVPR 2021](https://openaccess.thecvf.com/content/CVPR2021/html/Ahmadyan_Objectron_A_Large_Scale_Dataset_of_Object-Centric_Videos_in_the_Wild_CVPR_2021_paper.html)."]
    records=[]
    for home,title in ((base,"Đo tài nguyên"),(base/"products","Tư liệu bổ sung cho bài thử dựng")):
        if not (home/"manifest.json").exists():
            continue
        rows=read(home/"manifest.json")
        lines.extend(["",f"## {title} · {len(rows)} tệp","","| Tên | Tác giả | Giấy phép | Giây | Kích thước | Mã SHA-256 rút gọn |",
                      "| --- | --- | --- | ---: | --- | --- |"])
        for r in rows:
            src=home/r["path"]
            if not src.resolve().is_relative_to(home) or sha(src)!=r["sha256"]:
                raise ValueError("Sai nguồn "+str(r["id"]))
            info=r["media"]
            lines.append(f'| {link(r["name"],r["source"])} | {cell(r["author"])} | {link(r["license"],r["license_url"])} | {info["seconds"]:.3f} | {info["width"]} × {info["height"]} | {r["sha256"][:12]} |')
            records.append({k:r[k] for k in ("id","source","license","author","license_url","name","sha256","bytes","media")})
    if len({r["sha256"] for r in records})!=len(records):
        raise ValueError("Tệp trùng giữa hai kho")
    (docs/"NGUON-CLIP.md").write_text("\n".join(lines)+"\n")
    (docs/"nguon-clip.json").write_text(json.dumps(records,ensure_ascii=False,indent=2)+"\n")
    print(len(records))


if __name__=="__main__":
    main()
