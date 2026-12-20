import sys

from .common import RUNTIME


def main():
    import mlx.core as mx
    from mlx_vlm import load,stream_generate
    mx.random.seed(37)
    mx.set_cache_limit(128<<20)
    model,processor=load(str(RUNTIME/"models/vlm4"),trust_remote_code=False)
    for piece in stream_generate(model,processor,prompt=sys.stdin.read(),image=None,
                                 temperature=0.,max_tokens=180,enable_thinking=False):
        sys.stdout.write(piece.text)
    mx.synchronize()


if __name__=="__main__":
    main()
