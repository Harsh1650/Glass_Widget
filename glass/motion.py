"""Numbers in motion: blends, and springs."""

import math

DEG = math.pi / 180


def clamp(x, lo=0.0, hi=1.0):
    return lo if x < lo else hi if x > hi else x


def lerp(a, b, t):
    return a + (b - a) * t


def mix(a, b, t):
    return tuple(p + (q - p) * t for p, q in zip(a, b))


def smooth(t):
    t = clamp(t)
    return t * t * (3 - 2 * t)


class Spring:
    """A damped spring. `response` is roughly how long it takes to arrive and
    `damping` below 1 lets it overshoot. Unlike a timed curve it can be sent
    somewhere new mid-flight without a jolt."""

    __slots__ = ("x", "v", "to", "w", "z", "eps")
    instant = False                         # Windows' animations are switched off

    def __init__(self, x, response, damping, eps=0.0006):
        self.x, self.v, self.to, self.eps = float(x), 0.0, float(x), eps
        self.tune(response, damping)

    def tune(self, response, damping):
        self.w, self.z = 2 * math.pi / response, damping

    def jump(self, x):
        self.x, self.v, self.to = float(x), 0.0, float(x)

    def shift(self, by):
        """Move the spring and where it is going, as when all around it moves."""
        self.x += by
        self.to += by

    def arrived(self):
        """Not only without speed, which it is when it sets off, too."""
        return self.x == self.to and self.v == 0.0

    def step(self, dt):
        """Whether it is still moving."""
        if self.arrived():
            return False
        if Spring.instant:
            self.jump(self.to)
            return True
        n = max(1, math.ceil(dt * 240))
        h = dt / n
        stiff, drag = self.w * self.w, 2 * self.z * self.w
        for _ in range(n):
            self.v += (stiff * (self.to - self.x) - drag * self.v) * h
            self.x += self.v * h
        if abs(self.to - self.x) < self.eps and abs(self.v) < self.eps * 12:
            self.x, self.v = self.to, 0.0
        return True
