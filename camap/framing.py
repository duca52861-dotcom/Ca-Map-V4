"""Keep the complete product visible when the source is much wider than the delivery."""
from .inspect_media import probe


def display_size(meta):
    w,h=meta["width"],meta["height"]
    return (h,w) if int(meta.get("rotation",0))%180 else (w,h)


def fit(asset,w,h,i):
    width,height=display_size(asset.get("media") or probe(asset["path"]))
    if .91<=width*h/(height*w)<=1.09:
        return (f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,"
                f"crop={w}:{h},setsar=1,format=yuv420p")
    # Full foreground. A subdued, low-resolution extension fills the empty region.
    # Give every branch distinct pad names for multi-input filter graphs.
    return (f"split=2[plate{i}][hero{i}];"
            f"[plate{i}]scale={w//3}:{h//3}:force_original_aspect_ratio=increase,"
            f"crop={w//3}:{h//3},setsar=1,boxblur=10:2,eq=brightness=-0.16:saturation=0.68,"
            f"scale={w}:{h}[base{i}];"
            f"[hero{i}]scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos,"
            f"setsar=1[main{i}];[base{i}][main{i}]overlay=(W-w)/2:(H-h)*0.42:shortest=1,format=yuv420p")
