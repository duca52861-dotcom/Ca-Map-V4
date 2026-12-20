"""Make and validate a local source-only checkpoint from the Git index on macOS."""
import argparse
import os
from pathlib import Path
import subprocess as sp
from tempfile import TemporaryDirectory
import unicodedata
import zipfile

from camap.common import ROOT, sha


def git(*args):
    return sp.check_output(["git",*args],cwd=ROOT)


def nfc(s):
    return unicodedata.normalize("NFC",str(s))


def make(dest):
    dest=Path(dest).expanduser().resolve()
    stamp=dest.with_suffix(".zip.sha256")
    if dest.suffix!=".zip" or dest.exists() or stamp.exists():
        raise ValueError("Chọn tên tệp .zip mới")
    git("diff","--cached","--check")
    git("diff","--quiet")
    tree=git("write-tree").decode().strip()
    with TemporaryDirectory(dir=dest.parent) as td:
        folder=Path(td)
        path=folder/dest.name
        git("archive","--format=zip","--prefix=Ca-Map-V4/","--output="+str(path),tree)
        with zipfile.ZipFile(path) as z:
            inventory=[n for n in z.namelist() if not n.endswith("/")]
            for name in inventory:
                rel=Path(name).relative_to("Ca-Map-V4")
                if (".." in rel.parts or rel.parts[0] not in
                    ("camap","docs","tools","tests","examples","ca-map","Mở Cá Mập V4.command","README.md",".gitignore")
                    or (rel.suffix not in (".py",".json",".md",".svg",".js",".html",".css",".command") and
                        name not in ("Ca-Map-V4/ca-map","Ca-Map-V4/.gitignore"))):
                    raise ValueError("Tệp ngoài phạm vi lưu mã "+name)
            if z.testzip():
                raise ValueError("Lỗi CRC")
        sp.run(["/usr/bin/ditto","-x","-k",path,folder],check=True)
        restore=folder/"Ca-Map-V4"
        actual={nfc(p.relative_to(restore)):sha(p) for p in restore.rglob("*") if p.is_file()}
        files=git("ls-files","-z").decode().strip("\0").split("\0")
        expected={nfc(p):sha(ROOT/p) for p in files}
        if actual!=expected or len(actual)!=len(inventory) or git("write-tree").decode().strip()!=tree:
            raise ValueError("Danh mục hoặc nội dung sau phục hồi khác bản làm việc")
        for filename in ("ca-map","Mở Cá Mập V4.command"):
            if not os.access(restore/filename,os.X_OK):
                raise ValueError("Thiếu quyền chạy "+filename)
        signature=sha(path)
        os.link(path,dest)
        with stamp.open("x") as f:
            f.write(signature+"  "+dest.name+"\n")
        print(len(actual),"files",tree,signature,dest)


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("dest")
    make(cli.parse_args().dest)
