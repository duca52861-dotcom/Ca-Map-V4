"""Explicit opt-in preparation of a separate public test corpus. No local media is submitted."""
import hashlib
import html
import json
import re
import shutil
import subprocess as sp
import time
from pathlib import Path
from urllib.parse import urlsplit, urlencode
from camap.common import STATE, GIB, sha, dumps
from camap.inspect_media import probe

ROOT=STATE/"public-eval"
API="https://commons.wikimedia.org/w/api.php"
USER_AGENT="CaMapV4-local-testing/0.1 (research; single user)"
GROUPS={
    "coffee":["Videos of coffee","Videos of latte art","Videos of coffee preparation"],
    "kitchen":["Videos of kitchenware","Videos of appliances","Videos of cooking utensils"],
    "fruit":["Videos of apples","Videos of oranges","Videos of strawberries","Videos of fruit"],
    "drink":["Videos of tea","Videos of beverages","Videos of beer","Videos of pouring"],
    "food":["Videos of bread","Videos of chocolate","Videos of cakes","Videos of ice cream","Videos of pasta"],
    "tools":["Videos of hand tools","Videos of power tools","Videos of machines in operation","Videos of sewing machines"],
    "watch":["Videos of watches","Videos of clocks"],
    "electronics":["Videos of smartphones","Videos of computer keyboards","Videos of 3D printing","Videos of cameras"],
    "home":["Videos of electric fans","Videos of vacuum cleaners","Videos of washing machines","Videos of toys"],
    "bike":["Videos of bicycles","Videos of cycling","Videos of bicycle parts"],
    "craft":["Videos of pottery","Videos of glassblowing","Videos of weaving","Videos of spinning wheels",
             "Videos of knitting","Videos of woodworking","Videos of blacksmithing","Videos of origami"],
    "sound":["Videos of pianos","Videos of guitars","Videos of musical instruments","Videos of music boxes",
             "Videos of drums","Videos of violins","Videos of accordions","Videos of record players"],
    "market":["Videos of honey","Videos of cheese","Videos of pizza","Videos of sushi","Videos of popcorn",
              "Videos of wine","Videos of milk","Videos of tomatoes","Videos of grapes","Videos of rice"],
    "goods":["Videos of drones","Videos of robots","Videos of model trains","Videos of steam engines",
             "Videos of typewriters","Videos of magnets","Videos of telescopes","Videos of 3D printers"],
}
LICENSE=re.compile(r"CC0|Public domain|CC BY(?:-SA)? [1-4]\.0")
TYPES={".webm",".ogv",".mp4",".mov"}
CATEGORIES=ROOT/"catalog"
STORE=ROOT/"originals"


def get(url,dest,cap,timeout=70):
    if urlsplit(url).hostname not in {"commons.wikimedia.org","upload.wikimedia.org"}:
        raise ValueError("Unexpected host")
    tmp=dest.with_suffix(dest.suffix+".part")
    try:
        r=sp.run(["/usr/bin/curl","-sS","-f","--write-out","%{http_code} %{header_json}","--proto","=https","--max-filesize",str(cap),
                "--connect-timeout","8","--max-time",str(timeout),"-A",USER_AGENT,
                "--output",tmp,url],stdout=sp.PIPE,text=True)
        if r.stdout.startswith("429"):
            headers=json.loads(r.stdout[4:])
            raise SystemExit("Máy chủ giới hạn truy cập. Thử sau "+str(headers.get("retry-after","một lúc")))
        r.check_returncode()
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)


def catalog():
    CATEGORIES.mkdir(mode=0o700,parents=True,exist_ok=True)
    for group,terms in GROUPS.items():
        for category in terms:
            filename=CATEGORIES/(category+".json")
            if filename.exists():
                continue
            params=dict(action="query",generator="categorymembers",gcmtitle="Category:"+category,
                        gcmtype="file",gcmlimit=50,prop="imageinfo",iiprop="url|size|extmetadata|mime|sha1",
                        iiextmetadatafilter="LicenseShortName|LicenseUrl|Artist|UsageTerms",format="json",formatversion=2)
            try:
                get(API+"?"+urlencode(params),filename,8<<20,16)
                data=json.loads(filename.read_text())
                if "error" in data:
                    print(data["error"],flush=True)
                    filename.unlink()
                    break
                print(group,category,len(data.get("query",{}).get("pages",[])),flush=True)
            except (ValueError,sp.SubprocessError) as error:
                filename.unlink(missing_ok=True)
                print("Skipped",category,str(error)[:90],flush=True)
            time.sleep(7)


def candidates():
    unique=set()
    for group,terms in GROUPS.items():
        for category in terms:
            path=CATEGORIES/(category+".json")
            if not path.exists():
                continue
            for page in json.loads(path.read_text()).get("query",{}).get("pages",[]):
                d=page.get("imageinfo",[{}])[0]
                name=page["title"][5:]
                meta=d.get("extmetadata",{})
                field=lambda key:html.unescape(re.sub("<[^>]+>","",meta.get(key,{}).get("value",""))).strip()
                license=field("LicenseShortName")
                if (not d.get("sha1") or d["sha1"] in unique or Path(name).suffix.lower() not in TYPES
                    or not LICENSE.fullmatch(license) or not 3.5<=d.get("duration",0)<=90
                    or d["size"]>38_000_000 or min(d["width"],d["height"])<310
                    or not (d.get("mime","").startswith("video/") or d.get("mime")=="application/ogg") or not field("Artist")):
                    continue
                unique.add(d["sha1"])
                yield dict(id=page["pageid"],name=name,group=group,category=category,license=license,
                           license_url=field("LicenseUrl"),author=field("Artist"),source=d["descriptionurl"],
                           url=d["url"].split("?")[0],bytes=d["size"],sha1=d["sha1"],seconds=d["duration"],
                           width=d["width"],height=d["height"])


def download(selection,*,products=False):
    home=ROOT/"products" if products else ROOT
    home.mkdir(parents=True,exist_ok=True)
    rows={str(c["id"]):c for c in candidates()}
    manifest=home/"manifest.json"
    fetched=json.loads(manifest.read_text()) if manifest.exists() else []
    used={str(x["id"]) for x in fetched}
    for key in selection:
        if key in used or len(fetched)>=50:
            continue
        c=rows[key]
        parent=home/"originals"/c["group"]
        parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        out=parent/(key+Path(c["name"]).suffix.lower())
        if shutil.disk_usage(ROOT).free-c["bytes"]<240*GIB:
            raise ValueError("SSD reserve")
        try:
            if not out.exists():
                get(c["url"],out,c["bytes"]+1)
            with out.open("rb") as f:
                raw=hashlib.file_digest(f,"sha1").hexdigest()
            if out.stat().st_size!=c["bytes"] or raw!=c["sha1"]:
                raise ValueError("Source signature mismatch")
            info=probe(out)
            if abs(info["seconds"]-c["seconds"])>.2:
                raise ValueError("Unexpected duration")
            fetched.append(dict(c,sha256=sha(out),media=info,path=str(out.relative_to(home))))
            used.add(key)
            tmp=home/"manifest.tmp"
            tmp.write_text(json.dumps(fetched,ensure_ascii=False,indent=2))
            tmp.replace(manifest)
            print(len(fetched),key,c["name"][:65],flush=True)
        except (ValueError,sp.SubprocessError,OSError) as e:
            print("Skipped",key,str(e)[:100],flush=True)
        time.sleep(10)


if __name__=="__main__":
    import sys
    if sys.argv[1]=="list":
        for c in candidates():
            print(c["group"],c["id"],round(c["seconds"],1),round(c["bytes"]/1e6,1),c["name"][:67])
    elif sys.argv[1]=="catalog":
        catalog()
    elif sys.argv[1] in ("get","products"):
        download(sys.argv[2:],products=sys.argv[1]=="products")
