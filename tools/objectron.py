"""Download a small, deterministic sample for computational testing only. Never use for ads."""
import base64
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess as sp
import time
from camap.common import GIB, sha
from camap.inspect_media import probe
from tools.commons import ROOT

BASE="https://storage.googleapis.com/objectron/"
SOURCE="https://github.com/google-research-datasets/Objectron"
LICENSE=SOURCE+"/blob/master/LICENSE"
STORE=ROOT/"computational-only"
GROUPS=("cup","camera","bottle","laptop","shoe","book","chair","bike","cereal_box")
CURL=["/usr/bin/curl","-sSf","--proto","=https","--connect-timeout","10","--max-time","90",
      "--user-agent","CaMapV4-local-test/0.1"]

def run():
    STORE.mkdir(mode=0o700,parents=True,exist_ok=True)
    notice=STORE/"LICENSE"
    if not notice.is_file():
        text=sp.check_output(CURL+["--max-filesize","16000",
             "https://raw.githubusercontent.com/google-research-datasets/Objectron/master/LICENSE"])
        if not text.startswith(b"# Computational Use of Data Agreement v1.0"):
            raise ValueError("Check the current agreement")
        notice.write_bytes(text)
    manifest=ROOT/"manifest.json"
    records=json.loads(manifest.read_text()) if manifest.exists() else []
    used={r["id"] for r in records}
    hashes={r["sha256"] for r in records}
    def inputs():
        groups={}
        for name in GROUPS:
            src=BASE+"v1/index/"+name+"_annotations_test"
            data=sp.check_output(CURL+["--max-filesize","1000000",src],text=True)
            groups[name]=[s for s in data.splitlines() if re.fullmatch(name+r"/batch-[0-9]+/[0-9]+",s)]
        for i in range(8):
            for rows in groups.values():
                if len(rows)>i:
                    yield rows[i]
    for sample in inputs():
        if len(records)>=50:
            break
        key="objectron/"+sample
        if key in used:
            continue
        out=STORE/(sample.replace("/","-")+".MOV")
        partial=out.with_suffix(".part")
        url=BASE+"videos/"+sample+"/video.MOV"
        cap=32_000_000
        if shutil.disk_usage(ROOT).free<240*GIB+cap:
            raise ValueError("SSD reserve")
        try:
            res=sp.run(CURL+["--max-filesize",str(cap),"--write-out","%{http_code} %{header_json}",
                      "--output",partial,url],stdout=sp.PIPE,text=True)
            if res.stdout.startswith("429"):
                raise SystemExit("Rate limit. Stop downloads.")
            if res.returncode:
                print("skipped",sample,res.returncode,flush=True)
                continue
            headers=json.loads(res.stdout[4:])
            with partial.open("rb") as f:
                md5=base64.b64encode(hashlib.file_digest(f,"md5").digest()).decode()
            if "md5="+md5 not in headers.get("x-goog-hash",[]) or partial.stat().st_size!=int(headers["content-length"][0]):
                raise ValueError("GCS integrity check failed")
            media=probe(partial)
            signature=sha(partial)
            if signature in hashes or media["seconds"]<2 or media["seconds"]>60:
                continue
            partial.replace(out)
            records.append(dict(id=key,group="Objectron "+sample.split("/")[0],name=sample,author="Google Research",
                license="C-UDA-1.0",license_url=LICENSE,source=SOURCE,url=url,media=media,bytes=out.stat().st_size,
                sha256=signature,md5=md5,path=str(out.relative_to(ROOT)),purpose="computational_only"))
            used.add(key)
            hashes.add(signature)
            tmp=ROOT/"manifest.tmp"
            tmp.write_text(json.dumps(records,ensure_ascii=False,indent=2))
            tmp.replace(manifest)
            print(len(records),key,media["seconds"],flush=True)
        finally:
            partial.unlink(missing_ok=True)
            time.sleep(1)


if __name__=="__main__":
    run()
