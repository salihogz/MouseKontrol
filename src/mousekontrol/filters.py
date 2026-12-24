"""filters.py — OneEuroFilter. Pure, no dependencies. Ported unchanged from mouse_logic.py
(Faz 0).
"""

import math


class OneEuroFilter:
    """Low-pass filter for smooth cursor tracking. Algorithm unchanged from the original
    AIMouseArchitect (mediapipe_mouse.py pre-Faz-0)."""

    def __init__(self, freq, mincutoff=1.0, beta=0.0, dcutoff=1.0):
        self.freq, self.mincutoff = freq, mincutoff
        self.beta, self.dcutoff = beta, dcutoff
        self.x_prev, self.dx_prev = None, 0.0

    def _alpha(self, cutoff):
        te = 1.0 / self.freq
        tau = 1.0 / (2 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / te)

    def __call__(self, x, freq=None):
        if freq:
            self.freq = freq
        if self.x_prev is None:
            self.x_prev = x
            return x

        dx = (x - self.x_prev) * self.freq
        alpha_d = self._alpha(self.dcutoff)
        edx = self.dx_prev + alpha_d * (dx - self.dx_prev)

        cutoff = self.mincutoff + self.beta * abs(edx)
        alpha = self._alpha(cutoff)
        result = self.x_prev + alpha * (x - self.x_prev)

        self.x_prev, self.dx_prev = result, edx
        return result

    def reset(self):
        self.x_prev, self.dx_prev = None, 0.0
