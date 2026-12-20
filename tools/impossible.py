"""Exercise ten independent invalid briefs against actual media, without launching models."""
from copy import deepcopy
from pathlib import Path
import json
from camap.common import ROOT, Refused, read, digest
from camap.library import intake


def cases():
    src=ROOT/"examples/teashell.json"
    base=read(src)
    assert intake(base,src.parent)["mode"]=="production"
    def changed(i,**data):
        q=deepcopy(base)
        q["lines"][i].update(data)
        return q
    yield "Không có tư liệu",dict(base,sources=[]),"Chưa giao clip"
    yield "Giao tệp không phải video",dict(base,sources=[str(src)]),"Chưa hỗ trợ nguồn"
    yield "Thiếu câu chốt",dict(base,lines=base["lines"][:-1]),"Cần câu mở"
    yield "Tên không có trên hình",dict(base,product="Sản phẩm khác"),"Thiếu tên sản phẩm"
    yield "Giọng không có sẵn",dict(base,voice="missing"),"Giọng chưa được xác nhận"
    yield "Không có mã thao tác",changed(1,actions=["X"]),"Chưa có loại hình"
    yield "Một hình mở cho hai nhánh",changed(0,actions=["G"]),"hai kiểu hình"
    yield "Lời trùng thời gian",changed(1,at=1),"mốc chữ đã khóa xung đột"
    yield "Câu cuối vượt phim",changed(-1,at=448),"Không đủ thời gian"
    yield "Câu dài hơn toàn phim",changed(1,min_frames=490),"đủ khoảng để đọc"


def run():
    rows=[]
    for name,cfg,reason in cases():
        try:
            intake(cfg,ROOT/"examples")
        except Refused as ex:
            rows.append(dict(case=name,request=digest(cfg),reason=str(ex),ok=reason in str(ex)))
        else:
            rows.append(dict(case=name,request=digest(cfg),ok=False))
    return dict(scope="intake only",total=len(rows),stopped_correctly=sum(r["ok"] for r in rows),cases=rows)


if __name__=="__main__":
    result=run()
    print(json.dumps(result,ensure_ascii=False,indent=2))
    raise SystemExit(0 if result["stopped_correctly"]==result["total"]==10 else 1)
