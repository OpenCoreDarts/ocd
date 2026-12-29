"""Reading the printed numbers all around the board, to know which field is the 20."""
import math

import cv2
import numpy as np
import pytest

from calibration import number_ring
from calibration.board_model import SECTOR_ORDER
from calibration.frames import apply_rotation
from calibration.tests.synthetic_rig import Camera, pictures

UPSIDE_DOWN = {10, 15, 2, 17, 3, 19, 7, 16}


def numbered(cam: Camera, size_mm=20.0, stroke=3, lower_turned=True, only=range(20), ink=(225, 225, 225)):
    """An empty board with its number ring, in another typeface than the reader compares with."""
    img = pictures({0: cam})[0].copy()
    s, half = 4, 240
    layer = np.zeros((2 * half * s, 2 * half * s), np.uint8)
    for i in only:
        number = str(SECTOR_ORDER[i])
        font, scale = cv2.FONT_HERSHEY_DUPLEX, size_mm * s / 22.0
        (w, h), _ = cv2.getTextSize(number, font, scale, stroke * s // 2)
        tile = np.zeros((h + 40, w + 40), np.uint8)
        cv2.putText(tile, number, (20, h + 20), font, scale, 255, stroke * s // 2, cv2.LINE_AA)
        turn = -18.0 * i + (180.0 if lower_turned and SECTOR_ORDER[i] in UPSIDE_DOWN else 0.0)
        a = math.radians(90 - 18 * i)
        at = (half * s + 200 * s * math.cos(a), half * s - 200 * s * math.sin(a))
        m = cv2.getRotationMatrix2D((tile.shape[1] / 2, tile.shape[0] / 2), turn, 1.0)
        m[:, 2] += np.array([at[0] - tile.shape[1] / 2, at[1] - tile.shape[0] / 2])
        layer = np.maximum(layer, cv2.warpAffine(tile, m, layer.shape[::-1]))
    to_mm = np.array([[1 / s, 0, -half], [0, -1 / s, half], [0, 0, 1.0]])
    shown = cv2.warpPerspective(layer, np.linalg.inv(cam.H) @ to_mm, img.shape[1::-1], flags=cv2.INTER_AREA)
    a = shown[..., None].astype(np.float32) / 255
    return (img * (1 - a) + np.array(ink, np.float32) * a).astype(np.uint8)


def turned(cam: Camera, k: int) -> np.ndarray:
    """What the solver hands over: right in everything but the turn. `k` puts it right."""
    return apply_rotation(cam.H, (20 - k) % 20)


@pytest.mark.parametrize("azimuth, k", [(90, 0), (210, 3), (330, 7), (90, 12), (210, 19)])
def test_the_turn_is_read_from_the_numbers(azimuth, k):
    cam = Camera(azimuth)
    read = number_ring.read_turn(numbered(cam), turned(cam, k))
    assert read is not None and read.k == k and read.sure


@pytest.mark.parametrize("size_mm, stroke", [(16.0, 1), (24.0, 5)])
def test_thin_wire_numbers_and_thick_printed_ones_are_read(size_mm, stroke):
    cam = Camera(210)
    read = number_ring.read_turn(numbered(cam, size_mm, stroke), turned(cam, 5))
    assert read is not None and read.k == 5


def test_a_ring_with_every_number_the_same_way_up_is_read():
    cam = Camera(330)
    read = number_ring.read_turn(numbered(cam, lower_turned=False), turned(cam, 8))
    assert read is not None and read.k == 8 and read.sure


def test_numbers_that_cannot_be_seen_are_made_up_for_by_their_neighbours():
    cam = Camera(210)
    read = number_ring.read_turn(numbered(cam, only=[0, 1, 2, 3, 4, 9, 10, 11, 12, 13, 17, 18]), turned(cam, 14))
    assert read is not None and read.k == 14


def test_a_board_without_numbers_gives_no_sure_answer():
    cam = Camera(210)
    read = number_ring.read_turn(pictures({0: cam})[0], turned(cam, 5))
    assert read is None or not read.sure


def test_a_picture_that_shows_nothing_gives_no_answer():
    cam = Camera(210)
    assert number_ring.read_turn(np.zeros((720, 1280, 3), np.uint8), cam.H) is None
    assert number_ring.read_turn(numbered(cam), np.zeros((3, 3))) is None
