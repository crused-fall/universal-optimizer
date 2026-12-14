"""Compare two local screenshots with explicit player observations.

    uo quality A.png B.png --same-view
    uo quality A.png B.png --same-view --hud pass --sharpness pass --ghosting pass --flicker pass
"""
from __future__ import annotations

import argparse
import hashlib
import io
import math
import uuid

from uo import bench
from uo.experiment import _local
from uo.records import VERSION, dumps, number

ASPECTS = ("sharpness", "hud", "ghosting", "flicker")
RATINGS = ("pass", "fail", "unknown")


def _image(path):
    import numpy as np
    from PIL import Image

    if path.stat().st_size > 48 * 1024 * 1024:
        raise ValueError("oversized image")
    data = path.read_bytes()
    with Image.open(io.BytesIO(data), formats=["JPEG", "PNG"]) as image:
        if (min(image.size) < 64 or image.width * image.height > 12_000_000
                or getattr(image, "n_frames", 1) != 1 or image.mode not in ("RGB", "L", "RGBA")):
            raise ValueError("expected a single SDR screenshot, 64 px minimum, up to 12 MP")
        if image.mode == "RGBA" and image.getextrema()[-1] != (255, 255):
            raise ValueError("transparent image")
        return np.asarray(image.convert("L"), dtype=np.float32), hashlib.sha256(data).hexdigest()


def classify(review, *, round_id=None):
    """Evaluate a structured review again when replaying a saved B round."""
    if (not isinstance(review, dict) or review.get("comparable") is not True
            or review.get("same_view_confirmed") is not True or review.get("kind") != "quality"
            or review.get("version") != VERSION):
        return "unknown"
    import re
    hashes = review.get("hashes")
    if (not isinstance(hashes, list) or len(hashes) != 2 or hashes[0] == hashes[1]
            or not all(isinstance(x, str) and re.fullmatch("[0-9a-f]{64}", x) for x in hashes)
            or round_id is not None and review.get("round_id") != round_id):
        return "unknown"
    if (not number(review.get("view_ssim")) or not .85 <= review["view_ssim"] <= 1
            or not number(review.get("luma_ssim")) or not -1 <= review["luma_ssim"] <= 1):
        return "unknown"
    ratings = review.get("observations")
    if not isinstance(ratings, dict) or review.get("source") != "player":
        return "unknown"
    if any(ratings.get(k) == "fail" for k in ASPECTS):
        return "fail"
    if all(ratings.get(k) == "pass" for k in ASPECTS):
        return "pass"
    return "unknown"


def compare(a, b, *, same_view=False, **ratings):
    import numpy as np
    from skimage.filters import sobel
    from skimage.metrics import structural_similarity
    from skimage.transform import resize

    if set(ratings) - set(ASPECTS) or any(v not in RATINGS for v in ratings.values()):
        raise ValueError("invalid quality observations")
    root = bench.WORKSPACE.resolve() / "runs"
    if root.resolve() != root:
        raise ValueError("redirected runs folder")
    first, last = (_image(_local(root, path)) for path in (a, b))
    left, right = first[0], last[0]
    reasons = []
    review = dict(version=VERSION, kind="quality", hashes=[first[1], last[1]], reasons=reasons,
                  observations={k: ratings.get(k, "unknown") for k in ASPECTS},
                  source="player" if ratings else "static", status="unknown", comparable=False,
                  same_view_confirmed=same_view is True)
    if left.shape != right.shape:
        reasons.append("resolution_mismatch")
        return review
    if np.array_equal(left, right):
        reasons.append("duplicate_image")
        return review
    if min(left.std(), right.std()) < 3:
        reasons.append("insufficient_detail")
        return review
    # Screen for large scene changes at low resolution before interpreting pixel differences.
    size = tuple(max(32, min(s, round(192 * s / max(left.shape)))) for s in left.shape)
    previews = [resize(x, size, anti_aliasing=True, preserve_range=True) for x in (left, right)]
    alignment = structural_similarity(*previews, data_range=255)
    review["view_ssim"] = round(float(alignment), 5)
    if same_view is not True:
        reasons.append("view_unconfirmed")
    if not math.isfinite(alignment) or alignment < .85:
        reasons.append("view_mismatch")
    if reasons:
        return review
    review["comparable"] = True
    review["luma_ssim"] = round(float(structural_similarity(left, right, data_range=255)), 5)
    review["mean_edge_strength"] = [round(float(sobel(x).mean()), 5) for x in (left, right)]
    review["status"] = classify(review)
    if review["status"] == "unknown":
        reasons.extend("unknown_" + k for k, v in review["observations"].items() if v == "unknown")
    return review


def save(review):
    from uo.settings import _safe
    folder = _safe(bench.WORKSPACE.resolve() / "runs" / uuid.uuid4().hex)
    folder.mkdir()
    result = dict(review, id=folder.name)
    with (folder / "quality.json").open("x", encoding="utf8") as out:
        out.write(dumps(result))
    return result


def command(args):
    try:
        review = compare(args.a, args.b, same_view=args.same_view,
                         **{k: getattr(args, k) for k in ASPECTS if getattr(args, k)})
        if args.round_id:
            review["round_id"] = args.round_id
        print(dumps(save(review) if args.save else review), end="")
    except (OSError, ValueError, OverflowError) as exc:
        bench.die(str(exc))


def register(sub):
    p = sub.add_parser("quality", help="matched screenshot and player motion review",
                       description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for side in ("a", "b"):
        p.add_argument(side, help="path relative to runs/ (PNG or JPEG)")
    p.add_argument("--round-id", help="bind the screenshot pair to its measured B round")
    p.add_argument("--same-view", action="store_true", help="player confirms matched scene and camera")
    p.add_argument("--save", action="store_true", help="save a local review for uo_get_results")
    for aspect in ASPECTS:
        p.add_argument("--" + aspect, choices=RATINGS)
    p.set_defaults(func=command)
