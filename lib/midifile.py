#!/usr/bin/env python3
"""Minimal MIDI I/O: read a MuseScore export, pull one part's notes with
lyrics, write a single-part piano MIDI at a given tempo."""
import re, struct, sys


def _vlq_read(d, i):
    v = 0
    while True:
        b = d[i]; i += 1; v = (v << 7) | (b & 0x7f)
        if not b & 0x80:
            return v, i


def _vlq(n):
    b = [n & 0x7f]; n >>= 7
    while n:
        b.append(0x80 | (n & 0x7f)); n >>= 7
    return bytes(reversed(b))


def read(path):
    """Return (ticks_per_quarter, [track events]); event = (tick, kind, status/type, data)."""
    d = open(path, 'rb').read()
    if d[:4] != b'MThd':
        raise ValueError(f'{path}: not a MIDI file')
    _, ntr, div = struct.unpack('>HHH', d[8:14])
    i = 14; tracks = []
    for _ in range(ntr):
        ln = struct.unpack('>I', d[i + 4:i + 8])[0]; j = i + 8; end = j + ln
        t = 0; rs = 0; ev = []
        while j < end:
            dt, j = _vlq_read(d, j); t += dt; s = d[j]
            if s == 0xff:
                ty = d[j + 1]; l, j = _vlq_read(d, j + 2); ev.append((t, 'meta', ty, d[j:j + l])); j += l
            elif s in (0xf0, 0xf7):
                l, j = _vlq_read(d, j + 1); j += l
            else:
                if s & 0x80:
                    rs = s; j += 1
                n = 1 if rs & 0xf0 in (0xc0, 0xd0) else 2
                ev.append((t, 'ch', rs, d[j:j + n])); j += n
        tracks.append(ev); i = end
    return div, tracks


def track_names(tracks):
    names = []
    for ev in tracks:
        n = [e[3].decode('utf-8', 'replace') for e in ev if e[1] == 'meta' and e[2] == 3]
        names.append(n[0] if n else '')
    return names


def _track_notes(div, tracks, idx):
    on, notes, lyr = {}, [], {}
    for t, k, s, d in tracks[idx]:
        if k == 'meta' and s == 5:
            lyr[t] = d.decode('utf-8', 'replace')
        if k != 'ch':
            continue
        typ = s & 0xf0
        if typ == 0x90 and d[1] > 0:
            on[d[0]] = t
        elif typ == 0x80 or (typ == 0x90 and d[1] == 0):
            if d[0] in on:
                notes.append([on.pop(d[0]), t, d[0]])
    notes.sort()
    # A syllable on the continuation of a tied note has no note-on of its own
    # (MIDI merges the tie): split the sounding note there so it gets sung.
    for t in sorted(lyr):
        if any(n[0] == t for n in notes):
            continue
        for i, n in enumerate(notes):
            if n[0] < t < n[1]:
                print(f'note: {track_names(tracks)[idx]}: lyric {lyr[t]!r} on a tied note '
                      f'at bar {t / div / 4 + 1:.2f}, splitting the note', file=sys.stderr)
                notes.insert(i + 1, [t, n[1], n[2]]); n[1] = t
                break
    for n in notes:
        n.append(lyr.pop(n[0], None))
    if lyr:
        raise SystemExit(f'lyrics without notes at ticks {sorted(lyr)[:5]}')
    return notes


def merge_glissandi(notes):
    """MuseScore exports a glissando as a run of short chromatic notes without
    lyrics at the end of the source note. Put the run back into the source
    note and return {target_start_tick: glissando_length_ticks}, so a singer
    can slide instead of singing a staircase."""
    out, gliss, i = [], {}, 0
    while i < len(notes):
        j = i
        while j < len(notes) and notes[j][1] - notes[j][0] < 100 and notes[j][3] is None:
            j += 1
        if j - i >= 2 and out and j < len(notes):
            src, run, dst = out[-1], notes[i:j], notes[j]
            steps = [b[2] - a[2] for a, b in zip([src] + run, run + [dst])]
            touching = run[0][0] - src[1] < 20 and dst[0] - run[-1][1] < 20 and \
                all(b[0] - a[1] < 20 for a, b in zip(run, run[1:]))
            if touching and all(0 < abs(d) <= 2 for d in steps) and len({d > 0 for d in steps}) == 1:
                src[1] = dst[0]
                gliss[dst[0]] = dst[0] - run[0][0]
                i = j
                continue
        out.extend(notes[i:max(j, i + 1)])
        i = max(j, i + 1)
    return out, gliss


def has_divisi(notes):
    """True if the part ever sounds two notes at once (a divisi/chord)."""
    return any(b[0] < a[1] for a, b in zip(notes, notes[1:]))


def divisi_line(notes, upper):
    """One line of a part that splits into two voices: the upper or the lower
    note wherever two sound together, the shared note everywhere else. A
    chord's syllable goes to both lines (MuseScore puts it on one note only)."""
    groups = {}
    for n in notes:
        groups.setdefault(n[0], []).append(n)
    line = []
    for start in sorted(groups):
        g = groups[start]
        lyric = next((n[3] for n in g if n[3] is not None), None)
        if len(g) > 1:
            pick = max(g, key=lambda n: n[2]) if upper else min(g, key=lambda n: n[2])
        else:
            pick = g[0]
            # a single note entering while the other voice holds: it belongs
            # to whichever side of the held note it is on
            held = [n[2] for n in notes if n[0] < start < n[1]]
            if held and (pick[2] < max(held)) == upper:
                continue
        line.append([pick[0], pick[1], pick[2], lyric])
    for a, b in zip(line, line[1:]):          # a held note gives way to the next one
        a[1] = min(a[1], b[0])
    return line


def sung_parts(path):
    """Names of the parts that have lyrics; a part with divisi becomes two,
    "<name>_1" (upper) and "<name>_2" (lower)."""
    div, tracks = read(path)
    out = []
    for i, name in enumerate(track_names(tracks)):
        if not any(e[1] == 'meta' and e[2] == 5 for e in tracks[i]):
            continue
        out += [f'{name}_1', f'{name}_2'] if has_divisi(_track_notes(div, tracks, i)) else [name]
    return out


def part_notes(path, part, gliss=False):
    """Notes of one part as [start_tick, end_tick, midi_pitch, lyric_or_None].

    `part` is a track name (case-insensitive, e.g. "Bass"), a track index, or
    "<name>_1" / "<name>_2" for the upper / lower line of a part with divisi.
    Lyrics come from MuseScore's lyric meta events: a syllable that continues
    the word has no trailing space, None means a melisma (held syllable).
    Glissandi are merged back into their notes (see merge_glissandi); with
    gliss=True the {target_start_tick: length_ticks} map is returned too."""
    div, tracks = read(path)
    line = None
    if isinstance(part, int) or str(part).isdigit():
        idx = int(part)
    else:
        names = [n.lower() for n in track_names(tracks)]
        m = re.fullmatch(r'(.+)_([12])', part.lower())
        if part.lower() not in names and m and m.group(1) in names:
            idx, line = names.index(m.group(1)), m.group(2)
        elif part.lower() in names:
            idx = names.index(part.lower())
        else:
            raise SystemExit(f'part "{part}" not found; tracks: {track_names(tracks)}')
    notes, gl = merge_glissandi(_track_notes(div, tracks, idx))
    lyrics = [n[3] for n in notes if n[3]]
    if lyrics and not any(l.endswith(' ') for l in lyrics):
        raise SystemExit(f'{path}: part "{part}": no syllable ends with a space, so where the words '
                         'end is lost: export the MIDI with MuseScore 4.6 or later')
    if line:
        notes = divisi_line(notes, upper=line == '1')
    return (div, notes, gl) if gliss else (div, notes)


PIANO_LEAD = 1.0   # seconds of silence write_piano puts before bar 1


def write_piano(path, div, notes, tmap):
    """Write a type-0 MIDI (acoustic grand) of `notes` with the tempo of every
    quarter from the TimeMap. Bar 1 comes after a PIANO_LEAD-second lead-in
    (one quarter), not at its place in the backing: that place can be before
    the backing starts, so the rendered audio is shifted like the voices."""
    tempo = lambda bpm: b'\xff\x51\x03' + struct.pack('>I', round(6e7 / bpm))[1:]
    shift = div
    ev = [(0, tempo(60.0 / PIANO_LEAD)), (0, b'\xc0\x00')]
    end = max(n[1] for n in notes) / div
    ev += [(shift + t, tempo(b)) for t, b in tmap.tempos(end, div)]
    for a, b, p, _ in notes:
        ev.append((a + shift, bytes([0x90, p, 80])))
        ev.append((b + shift - 10, bytes([0x80, p, 0])))
    ev.sort(key=lambda e: (e[0], e[1][0] not in (0x80, 0xff)))
    out = b''; t = 0
    for tt, d in ev:
        out += _vlq(tt - t) + d; t = tt
    out += b'\x00\xff\x2f\x00'
    with open(path, 'wb') as f:
        f.write(b'MThd' + struct.pack('>IHHH', 6, 0, 1, div) + b'MTrk' + struct.pack('>I', len(out)) + out)


if __name__ == '__main__':
    import sys
    if len(sys.argv) < 3:
        sys.exit('usage: midifile.py SCORE.mid PART   # dump notes with lyrics')
    div, notes = part_notes(sys.argv[1], sys.argv[2])
    for a, b, p, l in notes:
        print(f'bar {a / div / 4 + 1:7.2f}  len {(b - a) / div:5.2f}q  pitch {p:3d}  {l!r}')
