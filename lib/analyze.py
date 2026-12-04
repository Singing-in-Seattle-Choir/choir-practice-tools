#!/usr/bin/env python3
"""Find the backing track's real tempo and where bar 1 of the score falls in it.

Tempo: onset-strength envelope folded over candidate beat periods near the
score's tempo. Beat phase: kick-drum (low band) onsets. Bar position: chroma
change rate folded over the bar picks the downbeat; then chroma of the
backing per bar, correlated with the score's pitch classes at whole-bar
shifts, picks which bar is bar 1.

Finally the beats are tracked one by one. If the backing drifts from a
steady tempo by more than ~30 ms (played without a click), a tempo map (the
time of every quarter of the score) is written to --tempo-map.

Prints "BPM <x>", "OFFSET <seconds>" and maybe "TEMPO_MAP <path>" lines
(parsed by make_practice.py).
"""
import argparse, os, subprocess, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import midifile

SR = 22050


def load_audio(path):
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', path, '-ac', '1', '-ar', str(SR), '-f', 'f32le', '-'],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.float32)


def score_info(mid):
    div, tracks = midifile.read(mid)
    bpm, num, den = 120.0, 4, 4
    for t, k, s, d in tracks[0]:
        if k == 'meta' and s == 0x51 and t == 0:
            bpm = 6e7 / int.from_bytes(d, 'big')
        if k == 'meta' and s == 0x58 and t == 0:
            num, den = d[0], 2 ** d[1]
    bar_q = num * 4 / den
    end = max(e[0] for ev in tracks for e in ev)
    nbars = int(round(end / div / bar_q))
    M = np.zeros((nbars, 12))
    for ev in tracks:
        on = {}
        for t, k, s, d in ev:
            if k != 'ch':
                continue
            if s & 0xf0 == 0x90 and d[1] > 0:
                on[d[0]] = t
            elif d[0] in on:
                a = on.pop(d[0]); b = int(a / div / bar_q)
                if b < nbars:
                    M[b, d[0] % 12] += t - a
    return bpm, bar_q, nbars, M


def track_beats(x, bpm):
    """Beat times (s) by dynamic programming over an onset envelope (Ellis
    2007): the best chain of onsets spaced close to the given tempo."""
    hop, n = 128, 2048
    fr = np.lib.stride_tricks.sliding_window_view(x, n)[::hop] * np.hanning(n)
    e = np.log1p(100 * np.abs(np.fft.rfft(fr, axis=1))).sum(1)
    o = np.maximum(0, np.diff(e, prepend=e[0]))
    o = np.maximum(0, o - np.convolve(o, np.ones(64) / 64, 'same'))
    o /= o.std() + 1e-9
    fps = SR / hop
    per = 60 / bpm * fps
    lo, hi = int(per * 0.8), int(per * 1.25)
    score, back = o.copy(), -np.ones(len(o), int)
    for t in range(hi, len(o)):
        p = np.arange(t - hi, t - lo)
        cand = score[p] - 400.0 * np.log((t - p) / per) ** 2
        k = int(np.argmax(cand))
        score[t], back[t] = o[t] + cand[k], p[k]
    t = len(o) - 2 * int(per) + int(np.argmax(score[-2 * int(per):]))
    beats = []
    while t >= 0:
        beats.append(t)
        t = back[t]
    return np.array(beats[::-1]) / fps + n / 2 / SR


def unslip(q, t, per):
    """Undo half-beat slips of the beat tracker. In compound meter (12/8, 6/8)
    the quarter is not a felt beat, and the tracker can drift by an eighth over
    a few beats and then follow the grid again: the beats look like a short
    ritardando, but everything after it is late by exactly an eighth (seen in
    a 12/8 backing at a steady 117 BPM). Find such steps (tempo steady on both
    sides, step of ~half a quarter), take them out and bridge the transition."""
    t = t.copy()
    for _ in range(4):
        best = None
        for k in range(16, len(t) - 16):
            X = np.c_[q, np.ones_like(q), (q >= k).astype(float)]
            sol, *_ = np.linalg.lstsq(X, t, rcond=None)
            sse = float(np.sum((X @ sol - t) ** 2))
            if best is None or sse < best[0]:
                best = (sse, k, sol)
        if best is None:
            break
        _, k, (b, a, s) = best
        if not 0.35 * per < abs(s) < 0.65 * per:
            break
        t[q >= k] -= s
        r = t - (a + b * q)
        lo = hi = k
        while lo > 0 and abs(r[lo - 1]) > per / 16:
            lo -= 1
        while hi < len(t) - 1 and abs(r[hi]) > per / 16:
            hi += 1
        lo = max(lo - 1, 0)
        t[lo:hi + 1] = np.interp(q[lo:hi + 1], [q[lo], q[hi]], [t[lo], t[hi]])
        print(f'tempo map: the beat tracker slipped by {1000 * s:+.0f} ms (half a beat) '
              f'around quarter {k}; corrected')
    return t


def tempo_map(x, bpm, off, quarters):
    """Times of the score's quarters in the backing, from tracked beats.
    Returns (q, t, max drift from the best constant tempo in s), or None if
    the beats can't be trusted."""
    beats = track_beats(x, bpm)
    per = 60 / bpm
    k0 = int(np.argmin(abs(beats - off)))
    if abs(beats[k0] - off) > 0.25 * per:
        print('tempo map: tracked beats fall between the grid beats, ignoring them')
        return None
    t = beats[k0:k0 + int(quarters) + 1]
    ibi = np.diff(t)
    if len(t) < quarters * 0.9 or ibi.min() < 0.7 * per or ibi.max() > 1.4 * per:
        print('tempo map: beat tracking is unreliable here, ignoring it')
        return None
    q = np.arange(len(t), dtype=float)
    t = unslip(q, t, per)
    b, a = np.polyfit(q, t, 1)                       # best constant tempo: t = a + b*q
    r = t - (a + b * q)
    k = np.ones(5) / 5                               # smooth out ~5 ms tracking jitter
    rs = np.convolve(r, k, 'same') / np.convolve(np.ones_like(r), k, 'same')
    return q, a + b * q + rs, float(np.abs(rs).max()), 60 / b, a


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('backing'); ap.add_argument('score_mid')
    ap.add_argument('--around', type=float, help='only consider tempos within 8%% of this BPM')
    ap.add_argument('--tempo-map', metavar='PATH', help='where to write the tempo map if the backing needs one')
    ap.add_argument('--transpose', type=int, default=0, metavar='SEMITONES',
                    help='the backing will be pitch-shifted by this much to match the score (it is that much '
                         'lower now): compare harmony with the score moved down by it')
    a = ap.parse_args()

    x = load_audio(a.backing)
    dur = len(x) / SR
    sbpm, bar_q, nbars, M = score_info(a.score_mid)
    M = np.roll(M, -a.transpose, axis=1)          # score pitch p sounds as p - transpose in the backing
    bpb = int(round(bar_q))
    Mn = M / (np.linalg.norm(M, axis=1, keepdims=True) + 1e-9)
    voiced = M.sum(1) > 0

    hop, n = 128, 2048
    fr = np.lib.stride_tricks.sliding_window_view(x, n)[::hop] * np.hanning(n)
    F = np.abs(np.fft.rfft(fr, axis=1)); f = np.fft.rfftfreq(n, 1 / SR)
    ft = np.arange(len(F)) * hop / SR + n / 2 / SR

    def onsets(lo, hi):
        e = np.log1p(100 * F[:, (f >= lo) & (f < hi)]).sum(1)
        o = np.maximum(0, np.diff(e, prepend=e[0]))
        return np.maximum(0, o - np.convolve(o, np.ones(32) / 32, 'same'))

    full, low = onsets(30, 11000), onsets(30, 120)

    def sharpness(bpm):
        h, _ = np.histogram((ft * bpm / 60) % 1, bins=48, weights=full)
        return h.max() / h.mean()

    # Tempo candidates: the score's marking is often only a hint (here 128 vs
    # 127, or 120 vs 132), so take the strongest periodicities in a wide window
    # and let the harmony decide between them.
    lo, hi = (a.around * 0.92, a.around * 1.08) if a.around else (sbpm * 0.7, sbpm * 1.45)
    grid = np.arange(lo, hi, 0.01)
    sh = np.array([sharpness(b) for b in grid])
    peaks = [i for i in range(1, len(sh) - 1) if sh[i] >= sh[i - 1] and sh[i] >= sh[i + 1]]
    cands = []
    for i in sorted(peaks, key=lambda i: -sh[i]):
        if all(abs(grid[i] - c) > 1.0 for c, _ in cands):
            cands.append((round(grid[i], 2), sh[i]))
        if len(cands) == 3:
            break

    def evaluate(bpm):
        per = 60 / bpm
        h, _ = np.histogram((ft / per) % 1, bins=96, weights=low)
        phase = (np.argmax(h) + 0.5) / 96 * per
        # chroma per beat, from (phase - 4 bars) on
        start = phase - 4 * bpb * per
        nfr = int((dur - start) / per) + 1
        seg = int(per * SR); win = np.hanning(seg)
        fs = np.fft.rfftfreq(seg, 1 / SR); m = (fs > 60) & (fs < 2000)
        pc = np.round(12 * np.log2(fs[m] / 440) + 69).astype(int) % 12
        C = np.zeros((nfr, 12))
        for i in range(nfr):
            s0 = int((start + i * per) * SR)
            if 0 <= s0 and s0 + seg <= len(x):
                C[i] = np.bincount(pc, np.abs(np.fft.rfft(x[s0:s0 + seg] * win))[m] ** 2, 12)
        Cn = C / (np.linalg.norm(C, axis=1, keepdims=True) + 1e-9)
        # downbeat: harmony tends to change on beat 1
        nov = np.zeros(nfr)
        ok = (C[1:].sum(1) > 0) & (C[:-1].sum(1) > 0)
        nov[1:][ok] = 1 - (Cn[1:] * Cn[:-1]).sum(1)[ok]
        fold = np.array([nov[r::bpb].mean() for r in range(bpb)])
        r = int(np.argmax(fold))
        # which bar: chroma vs score at whole-bar shifts, from 4 bars before
        # the backing starts to wherever the score still fits in it
        res = []
        for j in range(int((dur - start) / (bpb * per)) + 1):
            k = r + j * bpb
            if start + (k + (nbars - 1) * bpb) * per > dur:     # the score must end inside the backing
                break
            sc = []
            for b in np.nonzero(voiced)[0]:
                i0 = k + b * bpb
                if i0 + bpb > nfr:
                    break
                c = C[i0:i0 + bpb].sum(0)
                sc.append(c @ Mn[b] / (np.linalg.norm(c) + 1e-9))
            if len(sc) > voiced.sum() * 0.9:
                res.append((float(np.mean(sc)), start + k * per))
        res.sort(reverse=True)
        return res, fold

    print(f'backing: {dur:.2f}s; score: {nbars} bars, tempo marking {sbpm:.2f}')
    best = None
    for bpm, shp in cands:
        res, fold = evaluate(bpm)
        if not res:
            continue
        print(f'tempo {bpm:7.2f} (beat-fold sharpness {shp:.1f}): chord-change rate by beat '
              + ' '.join(f'{v:.2f}' for v in fold) + '; bar 1 at '
              + ', '.join(f'{off:+.3f}s (corr {sc:.3f})' for sc, off in res[:3]))
        if best is None or res[0][0] > best[2]:
            best = (bpm, res[0][1], res[0][0], res[1][0] if len(res) > 1 else 0)
    if best is None:
        sys.exit('no tempo candidate fits the score into the backing')
    bpm, off, corr, runner_up = best
    print(f'chosen: tempo {bpm:.2f}, bar 1 at {off:.3f}s, corr {corr:.3f} (next bar position {runner_up:.3f})')
    print(f'score at this tempo ends at {off + nbars * bar_q * 60 / bpm:.2f}s')
    if corr - runner_up < 0.05:
        print('WARNING: bar position is ambiguous, check by ear')
    if abs(bpm - sbpm) > 0.05:
        print(f'NOTE: backing tempo differs from the score ({bpm:.2f} vs {sbpm:.2f}); use the measured one')

    # A backing played without a click drifts around its average tempo; if it
    # drifts by more than ~30 ms the voices need the tracked beats, not a grid.
    tm = tempo_map(x, bpm, off, nbars * bar_q)
    if tm:
        q, t, drift, fit_bpm, fit_off = tm
        print(f'tracked {len(q)} quarters: best constant tempo {fit_bpm:.2f}, bar 1 at {t[0]:.3f}s; '
              f'the beats drift up to {1000 * drift:.0f} ms from it')
        if drift > 0.03 and a.tempo_map:
            with open(a.tempo_map, 'w') as f:
                f.write('# score quarter -> time in the backing (s), from tracked beats; made by analyze.py\n')
                for qq, tt in zip(q, t):
                    f.write(f'{int(qq)} {tt:.4f}\n')
            print(f'TEMPO_MAP {a.tempo_map}')
        elif drift > 0.03:
            print('NOTE: the backing is not steady; pass --tempo-map to write a tempo map')
        bpm, off = round(fit_bpm, 3), round(float(t[0]), 3)
    print(f'BPM {bpm}')
    print(f'OFFSET {off:.3f}')


if __name__ == '__main__':
    main()
