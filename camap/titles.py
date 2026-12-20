"""Typography for vertical product films. Only the exact approved copy goes on screen."""
import re
from .common import Refused


def preset(brief):
    return "premium-v2" if brief.get("picture_check") and brief.get("style")=="premium" else "legacy"


def write(cuts,path,stamp):
    rows=["[Script Info]","ScriptType: v4.00+","PlayResX: 1080","PlayResY: 1920",
          "WrapStyle: 0","ScaledBorderAndShadow: yes","YCbCr Matrix: TV.709","","[V4+ Styles]",
          "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
          "Style: Copy,Helvetica Neue,70,&H00FBFCFF,&H00FFFFFF,&H88201A12,&H8A15110F,-1,0,0,0,100,100,0,0,1,1,1,2,78,78,370,1",
          "Style: Title,Georgia,98,&H00F2FAFF,&H00FFFFFF,&H86201913,&H86211910,0,0,0,0,100,100,0,0,1,1,1,2,70,70,364,1",
          "Style: Art,Arial,12,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1",
          "","[Events]","Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    # Contiguous bands avoid storing an overlay video. Keep the top two-thirds
    # unaltered and feather only the space behind the copy.
    start=stamp(0)
    finish=stamp(cuts[-1]["at"]+cuts[-1]["frames"])
    def bar(a,b,x,y,w,h,color,opacity,animation=""):
        alpha=round(255*(1-opacity))
        tags=rf"{{\an7\pos({x},{y})\p1\1c&H{color}&\1a&H{alpha:02X}&{animation}}}"
        rows.append(f"Dialogue: 0,{a},{b},Art,,0,0,0,,{tags}m 0 0 l {w} 0 {w} {h} 0 {h}")
    for y in range(1104,1920,8):
        f=min(1,(y-1104)/448)
        bar(start,finish,0,y,1080,8,"15100E",.64*f*f*(3-2*f))
    for c in cuts:
        text=c["text"]
        if not text:
            continue
        if re.search(r"[{}\\\x00-\x1f]",text) or len(text)>96:
            raise Refused("Câu chữ chưa sẵn sàng để đặt trên hình")
        a,b=stamp(c["at"]),stamp(c["at"]+c["frames"])
        title=c["line"] in ("hook","name") and len(text)<=23
        style="Title" if title else "Copy"
        size=(99 if len(text)<17 else 88) if title else (70 if len(text)<28 else 59)
        if c["line"]=="cta":
            size=68 if len(text)<27 else 60
        # Enter in 0.18 s. Alignment and color remain fixed for the reading interval.
        tags=rf"{{\an2\fs{size}\move(540,1544,540,1526,0,180)\fad(110,85)}}"
        rows.append(f"Dialogue: 2,{a},{b},{style},,0,0,0,,{tags}{text}")
        width=160 if c["line"]=="cta" else 86
        bar(a,b,540-width//2,1572,width,4,"A3D9F4",.97,r"\fad(170,90)")
    path.write_text("\n".join(rows)+"\n",encoding="utf-8")
