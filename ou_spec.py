"""Build an openutau-render spec (JSON) from the score MIDI.

Lyrics are converted to OpenUtau's conventions: the whole word goes on its
first note, every following syllable of the word is "+", and a melisma (a
note without a lyric) is "+~" (hold the vowel). Positions stay in MIDI ticks
(MuseScore exports 480 per quarter, same as OpenUtau); where bar 1 sits in
the backing is applied later, in the mix.

Usage: ou_spec.py SCORE.mid OUT.json --bpm 127 --track Bass=TIGER_DS:04%20Vinyl ...
"""
import argparse, json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import midifile

ENGLISH = 'OpenUtau.Core.DiffSinger.DiffSingerEnglishPhonemizer'
VOCALISE = re.compile(r'h?[aeiouаоуэыие]+h?|h?m+', re.I)  # words made of a vowel only
RESING = 8  # quarters


def clean(word):
    w = word.strip().strip(',.!?;:"').lower()
    w = re.sub(r"in'$", 'in', w)          # lovin' -> lovin
    return w.lstrip("'") or 'a'           # 'cause -> cause


def parse_pronounce(item):
    """'pamm=p aa m' -> ('pamm', 'p aa m')"""
    word, _, ph = item.partition('=')
    if not ph.strip():
        raise SystemExit(f'pronounce: expected WORD=PHONEMES, got {item!r}')
    return clean(word), ' '.join(ph.split())


def part_notes(midi, part, max_bar=None, pronounce=None):
    """[pos, dur, tone, lyric, glide] in OpenUtau lyric conventions; glide > 0
    means the pitch slides into this note over that many ticks (a glissando).
    `pronounce` maps a word to its phonemes ("pamm" -> "p aa m"); they go to
    OpenUtau as a phonetic hint, "pamm[p aa m]", replacing the dictionary."""
    pronounce = pronounce or {}

    def lyric(texts):
        w = clean(''.join(texts))
        return f'{w}[{pronounce[w]}]' if w in pronounce else w

    div, notes, gliss = midifile.part_notes(midi, part, gliss=True)
    if div != 480:
        raise SystemExit(f'expected 480 ticks per quarter, got {div}')
    out, word, texts = [], [], []
    for start, end, pitch, lyr in notes:
        if max_bar and start >= (max_bar - 1) * 4 * div:
            break
        n = [start, end - start, pitch, None, gliss.get(start, 0)]
        if lyr is None:                    # melisma: hold the current vowel
            n[3] = '+~'
            (word if word else out).append(n)
            continue
        if word and start - (word[-1][0] + word[-1][1]) >= 20:
            # a rest inside a word ("lo - vin'"): OpenUtau can't carry "+"
            # across it, so sing the part before the rest as its own word
            word[0][3] = lyric(texts)
            out.extend(word); word, texts = [], []
        n[3] = '+' if word else ''         # first note gets the whole word below
        word.append(n); texts.append(lyr.strip())
        if lyr.endswith(' '):              # word complete
            word[0][3] = lyric(texts)
            out.extend(word); word, texts = [], []
    if word:
        word[0][3] = lyric(texts); out.extend(word)
    # MuseScore ends every note a tick early; OpenUtau only joins "+"/"+~"
    # notes to a word when they touch, so close gaps shorter than a 1/32 rest.
    for a, b in zip(out, out[1:]):
        if 0 < b[0] - (a[0] + a[1]) < 20:
            a[1] = b[0] - a[0]
    # A vowel held over a very long melisma (~8 s of "Ah" in "Because") makes
    # DiffSinger fall silent for the whole phrase. Re-sing a vocalise ("ah",
    # "ooh", "а") on the note that would carry it past 8 quarters; other words
    # are left alone.
    attack = None
    for n in out:
        if n[3] != '+~':
            attack = n if VOCALISE.fullmatch(re.sub(r'\[.*', '', n[3])) else None
        elif attack and n[0] + n[1] - attack[0] > RESING * div:
            n[3] = attack[3]; attack = n
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('midi'); ap.add_argument('out')
    ap.add_argument('--name', default='song')
    ap.add_argument('--bpm', type=float, required=True)
    ap.add_argument('--track', action='append', required=True, metavar='PART=SINGER[:COLOR]')
    ap.add_argument('--phonemizer', default=ENGLISH)
    ap.add_argument('--max-bar', type=int, help='stop before this bar (for quick tests)')
    ap.add_argument('--pronounce', action='append', default=[], metavar='WORD=PHONEMES',
                    help='e.g. "pamm=p aa m" (DiffSinger English phonemes)')
    a = ap.parse_args()
    pron = dict(parse_pronounce(x) for x in a.pronounce)
    tracks = []
    for t in a.track:
        part, _, rest = t.partition('=')
        singer, _, color = rest.partition(':')
        tracks.append(dict(name=part, singer=singer, color=color or None, phonemizer=a.phonemizer,
                           notes=part_notes(a.midi, part, a.max_bar, pron)))
    with open(a.out, 'w') as f:
        json.dump(dict(name=a.name, bpm=a.bpm, tracks=tracks), f, ensure_ascii=False)


if __name__ == '__main__':
    main()
