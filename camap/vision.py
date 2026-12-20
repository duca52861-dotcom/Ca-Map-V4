"""One isolated MLX context. No task history, text labels, answers or branch names."""
import json
import sys

from .common import RUNTIME, dumps, sha, read, digest


def run(q,*,shadow=False):
    from PIL import Image
    import mlx.core as mx
    from mlx_vlm import load, generate, apply_chat_template
    loc=RUNTIME/"models/vlm4"
    if shadow:
        from .gemma import MODEL_DIR, ready
        if not ready() or len(q["images"])!=1:
            raise ValueError("Chưa có bản Gemma đã kiểm tra")
        loc=MODEL_DIR
    info=read(loc/"verified.json")
    cfg=read(loc/"config.json")
    mx.random.seed(37)
    mx.set_cache_limit(128<<20)
    model,processor=load(str(loc),trust_remote_code=False)
    seen={}
    for ref in q["images"]:
        if sha(ref["path"])!=ref["sha256"]:
            raise ValueError("Sai dấu hình")
        with Image.open(ref["path"]) as im:
            img=im.convert("RGB")
        groups=q["prompt"] if isinstance(q["prompt"],list) else [q["prompt"]]
        answers=[]
        for question in groups:
            prompt=apply_chat_template(processor,cfg,question,num_images=1,enable_thinking=False)
            res=generate(model,processor,prompt=prompt,image=[img],temperature=0.,max_tokens=8,verbose=False)
            mx.synchronize()
            raw=res.text.strip()
            code=raw if len(raw)==1 and raw.isascii() and raw.isupper() and raw+": " in question else "X"
            answers.append(code)
            del res
            mx.clear_cache()
            if code!="X":
                break
        seen[ref["sha256"]]=dict(code=code,answers=answers,
             origin="mlx_fresh",model=info["repo"],revision=info["revision"],prompt=digest(q["prompt"]))
        del img
        mx.clear_cache()
    return dict(seen=seen)


if __name__=="__main__":
    print(dumps(run(json.load(sys.stdin),shadow=sys.argv[1:]==["--gemma"])))
