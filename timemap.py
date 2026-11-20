"""Score time -> backing time.

Either a constant tempo plus the time of bar 1, or a tempo map: the time in
the backing of every quarter note of the score (as tracked by analyze.py, for
backings that are not played to a click). The file format is one
"<quarter> <seconds>" pair per line, '#' starts a comment.

`speed` maps to a time-stretched backing (0.85 = 15% slower): all times are
divided by it and all tempos multiplied by it.
"""
import numpy as np


class TimeMap:
    def __init__(self, bpm=None, offset=0.0, path=None, speed=1.0):
        self.speed = speed
        if path:
            q, t = np.loadtxt(path, comments='#', unpack=True, ndmin=2)
            self.q, self.t = q.astype(float), t.astype(float)
            # beyond the map: continue at the tempo of its last/first 8 quarters
            self.head = (self.t[8] - self.t[0]) / (self.q[8] - self.q[0])
            self.tail = (self.t[-1] - self.t[-9]) / (self.q[-1] - self.q[-9])
        else:
            if bpm is None:
                raise ValueError('need a bpm or a tempo map')
            self.q = np.array([0.0, 1.0])
            self.t = np.array([offset, offset + 60.0 / bpm])
            self.head = self.tail = 60.0 / bpm

    def sec(self, quarter):
        """Backing time (s) of a score position given in quarter notes from bar 1."""
        q = np.asarray(quarter, dtype=float)
        t = np.interp(q, self.q, self.t)
        t = np.where(q < self.q[0], self.t[0] + (q - self.q[0]) * self.head, t)
        t = np.where(q > self.q[-1], self.t[-1] + (q - self.q[-1]) * self.tail, t)
        return t / self.speed if t.ndim else float(t) / self.speed

    def tick_sec(self, tick, div=480):
        return self.sec(np.asarray(tick, dtype=float) / div)

    @property
    def offset(self):
        """Time of bar 1 in the backing."""
        return self.sec(0.0)

    def tempos(self, quarters, div=480):
        """[(tick, bpm)] with a tempo change at every quarter note: what a
        sequencer needs to play the score in step with the backing."""
        out = []
        for q in range(int(np.ceil(quarters)) + 1):
            dt = self.sec(q + 1) - self.sec(q)
            out.append((q * div, round(60.0 / dt, 4)))
        return out

    @property
    def is_constant(self):
        return len(self.q) == 2
