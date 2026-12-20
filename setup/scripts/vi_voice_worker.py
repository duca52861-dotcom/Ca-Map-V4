"""One offline VieNeu v3 Turbo session on CPU. JSON lines in, OK/error lines out."""
from functools import partial
from pathlib import Path
import json
import os
import sys
import traceback

os.environ['HF_HUB_OFFLINE'] = '1'
os.environ['HF_HUB_DISABLE_TELEMETRY'] = '1'
reply = sys.stdout
sys.stdout = sys.stderr

import numpy as np
import soundfile as sf
from vieneu import Vieneu
from vieneu._v3_turbo_engine import onnx_runtime_lite as lite


def main():
    root = Path(__file__).resolve().parents[1]/'models/vietnamese'
    # SDK 3.8.7 forwards onnx_dir but not codec_dir. Supply both offline
    # directories on the local engine constructor, without changing the SDK.
    original = lite.OnnxV3LiteEngine
    lite.OnnxV3LiteEngine = partial(original, codec_dir=str(root/'codec'))
    try:
        tts = Vieneu(mode='v3turbo', backend='onnx', device='cpu', threads=4,
                     backbone_repo=str(root/'v3'), onnx_dir=str(root/'v3/onnx_update'))
    finally:
        lite.OnnxV3LiteEngine = original
    for line in sys.stdin:
        try:
            q=json.loads(line)
            # Respect the speaker's native intonation. Shorter phrase breaks for
            # tight slots, more breathing room for slower lines.
            temp=min(.84,max(.71,.56+.64*q['variation']))
            result=tts.infer(q['text'], voice=q['voice'], max_chars=128,
                             silence_p=.16*q['scale'], temperature=temp)
            if not len(result) or not np.isfinite(result).all():
                raise ValueError('Empty or invalid synthesis')
            sf.write(q['path'], result, tts.sample_rate, subtype='PCM_16')
            print('OK', file=reply, flush=True)
        except Exception:
            traceback.print_exc()
            print('ERROR', file=reply, flush=True)


if __name__ == '__main__':
    main()
