"""tracking.py — MediaPipe Tasks API wrapper. Produces raw detection data only (landmarks,
hand_size); cursor coordinates are cursor_mapper.py's job
(Mimari İlke #5: Tracking/CursorMapper/Gesture never merge).

This is the ONLY module in the package that imports mediapipe, on purpose — it's excluded
from the pure-logic unit test suite (needs a real model file + real/synthetic image), unlike
filters.py/cursor_mapper.py/gestures/, which import nothing heavier than stdlib.

Locale fix (see mediapipe_mouse.py Faz 0 for the full writeup): must run before `import
mediapipe`. Faz 0 found that on this machine's tr_TR.UTF-8 locale, HandLandmarker.
create_from_options() fails outright unless the process's C locale is forced to 'C' via an
actual locale.setlocale() call (not just os.environ mutation) before mediapipe is imported.
setlocale() is idempotent, so it's safe to call again here even if the entrypoint already did.
"""

import locale

locale.setlocale(locale.LC_ALL, "C")

import sys

# MediaPipe imports sounddevice for its audio tasks, which are not used here. Without a sound
# server that import raises an error MediaPipe does not catch, and MouseKontrol could not start.
# None makes the import a plain ImportError, which MediaPipe handles.
sys.modules.setdefault("sounddevice", None)

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import cv2
import mediapipe as mp
from mediapipe.tasks.python.core.base_options import BaseOptions
from mediapipe.tasks.python.vision.core.vision_task_running_mode import VisionTaskRunningMode
from mediapipe.tasks.python.vision.hand_landmarker import HandLandmarker, HandLandmarkerOptions

from .cursor_mapper import calculate_dist


@dataclass
class RawDetection:
    landmarks: list
    hand_size: float


class HandTracker:
    def __init__(self, tracking_cfg):
        # Read here, not by MediaPipe: on Windows it cannot open a path with non-ASCII letters.
        model = Path(tracking_cfg.model_path).read_bytes()
        options = HandLandmarkerOptions(
            base_options=BaseOptions(model_asset_buffer=model),
            running_mode=VisionTaskRunningMode.VIDEO,
            num_hands=1,
            min_hand_detection_confidence=tracking_cfg.min_hand_detection_confidence,
            min_hand_presence_confidence=tracking_cfg.min_hand_presence_confidence,
            min_tracking_confidence=tracking_cfg.min_tracking_confidence,
        )
        self.landmarker = HandLandmarker.create_from_options(options)
        self._start = time.monotonic()

    def _timestamp_ms(self) -> int:
        return int((time.monotonic() - self._start) * 1000)

    def detect(self, bgr_frame) -> Optional[RawDetection]:
        rgb = cv2.cvtColor(bgr_frame, cv2.COLOR_BGR2RGB)
        mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
        result = self.landmarker.detect_for_video(mp_image, self._timestamp_ms())

        if not result.hand_landmarks:
            return None

        landmarks = result.hand_landmarks[0]
        hand_size = calculate_dist(landmarks[0], landmarks[9])  # wrist -> MCP
        return RawDetection(landmarks=landmarks, hand_size=hand_size)

    def close(self):
        self.landmarker.close()
