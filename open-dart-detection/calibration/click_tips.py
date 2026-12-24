"""Build validation_tips.json. seed_from_centroids() gives an automatable baseline (uses the
certified blob centroids). main() opens an OpenCV window so a human can click the precise
board-contact point per camera, overriding the seed. Headless callers use the seed."""
import json
from pathlib import Path

import cv2

from calibration.io_util import CALIB_OUT, load_anchors
from trainer import frames_io

OUT = Path(CALIB_OUT) / "validation_tips.json"


def camera_picture(dirpath, cam):
    """The stored camera picture as BGR, or None when that camera has no readable picture."""
    return frames_io.read_cam(dirpath, cam)


def seed_from_centroids() -> list:
    seed = []
    for a in load_anchors():
        if a["multi"]:
            continue
        tips = [list(c) if c else None for c in a["centroids"]]
        seed.append({"id": a["id"], "session": a["session"], "score": a["score"],
                     "dir": a["dir"], "tips": tips, "source": "centroid"})
    return seed


def main():  # pragma: no cover (interactive)
    entries = seed_from_centroids()
    for e in entries:
        for cam in range(3):
            img = camera_picture(e["dir"], cam)
            if img is None:
                raise FileNotFoundError("no picture for camera %d in %s" % (cam, e["dir"]))
            clicked = {}

            def on_click(event, x, y, flags, param):
                if event == cv2.EVENT_LBUTTONDOWN:
                    clicked["pt"] = [float(x), float(y)]

            win = f"{e['id']} cam{cam} ({e['score']}) - click tip, any key to accept/skip"
            cv2.namedWindow(win)
            cv2.setMouseCallback(win, on_click)
            while True:
                vis = img.copy()
                if "pt" in clicked:
                    cv2.circle(vis, (int(clicked["pt"][0]), int(clicked["pt"][1])), 5, (0, 255, 0), -1)
                cv2.imshow(win, vis)
                if cv2.waitKey(20) & 0xFF != 255:
                    break
            cv2.destroyWindow(win)
            if "pt" in clicked:
                e["tips"][cam] = clicked["pt"]
                e["source"] = "clicked"
    OUT.parent.mkdir(parents=True, exist_ok=True)   # scratch dir is gitignored, may not exist
    OUT.write_text(json.dumps(entries, indent=2))
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
