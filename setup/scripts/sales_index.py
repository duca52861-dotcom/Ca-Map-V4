"""Short-lived local SigLIP 2 worker. Receives paths created by the app only."""
from pathlib import Path
import sys, json, subprocess
import numpy as np
from PIL import Image, ImageOps
import onnxruntime as ort

ROOT=Path(__file__).resolve().parents[1]
def model(kind):
    opt=ort.SessionOptions()
    opt.intra_op_num_threads=4
    opt.inter_op_num_threads=1
    return ort.InferenceSession(str(ROOT/'models/siglip'/(kind+'_model_quantized.onnx')),
                                sess_options=opt,providers=['CPUExecutionProvider'])

def pixels(path):
    with Image.open(path) as src:
        src.draft('RGB',(640,640))
        img=ImageOps.exif_transpose(src)
        if 'A' in img.getbands() or img.info.get('transparency') is not None:
            layer=img.convert('RGBA')
            img=Image.new('RGB',layer.size,'white')
            img.paste(layer,(0,0),layer.getchannel('A'))
        return (np.asarray(img.convert('RGB').resize((224,224),Image.Resampling.BILINEAR),
                         dtype=np.float32)/127.5-1).transpose(2,0,1)

def normalized(vec):
    return vec/np.maximum(1e-8,np.linalg.norm(vec,axis=1,keepdims=True))

def write(path,vec):
    tmp=Path(path).with_suffix('.part')
    with tmp.open('wb') as out:np.save(out,vec,allow_pickle=False)
    tmp.replace(path)

def images(pairs):
    encoder=model('vision')
    for idx in range(0,len(pairs),3):
        part=pairs[idx:idx+3]
        data=np.stack([pixels(p) for p,_ in part])
        vec=normalized(encoder.run(['pooler_output'],dict(pixel_values=data))[0])
        for (_,dest),x in zip(part,vec):write(dest,x)
        print(idx+len(part),flush=True)

def texts(pairs):
    tokenize="""from tokenizers import Tokenizer
import sys,json
t=Tokenizer.from_file(sys.argv[1])
t.enable_truncation(max_length=64)
t.enable_padding(length=64,pad_id=0,pad_token='<pad>')
print(json.dumps([t.encode(s.lower()).ids for s in json.load(sys.stdin)]))
"""
    data=subprocess.check_output([ROOT/'.context/bin/python','-B','-s','-c',tokenize,
                                  ROOT/'models/siglip/tokenizer.json'],
                                 input=json.dumps([p for p,_ in pairs]).encode(),timeout=60)
    ids=np.array(json.loads(data),dtype=np.int64)
    encoder=model('text')
    for i in range(0,len(pairs),6):
        rows=ids[i:i+6]
        vec=normalized(encoder.run(['pooler_output'],dict(input_ids=rows))[0])
        for (_,dest),x in zip(pairs[i:i+6],vec):write(dest,x)

if __name__=='__main__':
    payload=json.load(sys.stdin)
    if payload['images']: images(payload['images'])
    if payload['texts']: texts(payload['texts'])

