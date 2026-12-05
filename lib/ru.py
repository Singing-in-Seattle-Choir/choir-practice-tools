"""Russian lyrics -> phonetic hints for OpenUtau DiffSinger singers.

1. OpenUtau's own Russian G2P (dictionary with stress, else its neural
   model) gives Russian phonemes: `openutau-render g2p ru`. Stressed vowels
   are aa/ee/ii/oo/uu/yy, reduced ones a/ay/i/u/y, ja/je/jo/ju/uj follow a
   soft consonant or j, a doubled consonant is soft (tt = t').
2. They become the singer's phonemes:
   - a Russian singer (one with dsdict-ru.yaml, e.g. the LUNAI voices) maps
     them with the `replacements` of its own dictionary (aa -> ru/a, tt ->
     ru/tj) and is sung by OpenUtau's DIFFS RU phonemizer;
   - TIGER has no Russian, so it gets the nearest TIGER sounds (TIGER table
     below): pure a/e/i/o/u, ly, ny, hx, ts...; softness survives only in
     ly, ny and a short y glide before a/o/u; ы and и are both sung "i".

Before G2P each word is tidied: a one-letter preposition without a vowel
(в, с, к) is looked up on its own and glued to the next word with voicing
assimilation (в пространстве -> f p...), stray hyphens from syllable splits
are dropped (гос-подин), Latin look-alike letters become Cyrillic, and a
vocalise (аааа, уууу) is sung as one vowel. After G2P a j is put back
between vowels (мигают: a j u), which the G2P leaves implicit.
"""
import os, re, subprocess, sys

RUSSIAN = 'OpenUtau.Core.DiffSinger.DiffSingerRussianPhonemizer'
VOWELS = 'аеёиоуыэюя'
LATIN = str.maketrans('aeopcxyk', 'аеорсхук')
RU_VOWELS = {'a', 'aa', 'ay', 'ee', 'i', 'ii', 'ja', 'je', 'jo', 'ju', 'oo', 'u', 'uj', 'uu', 'y', 'yy'}
IOTATED = {'i', 'ja', 'je', 'jo', 'ju', 'uj'}

TIGER = {
    # vowels
    'a': 'a', 'aa': 'a', 'ay': 'ah', 'ee': 'ee', 'je': 'ee', 'i': 'ih', 'ii': 'iy',
    'ja': 'a', 'jo': 'oo', 'ju': 'uu', 'uj': 'uu', 'oo': 'oo', 'u': 'uu', 'uu': 'uu',
    'y': 'ih', 'yy': 'ih',
    # consonants (doubled = soft)
    'b': 'b', 'bb': 'b', 'c': 'ts', 'ch': 'ch', 'd': 'd', 'dd': 'd', 'f': 'f', 'ff': 'f',
    'g': 'g', 'gg': 'g', 'h': 'hx', 'hh': 'hx', 'j': 'y', 'k': 'kx', 'kk': 'kx',
    'l': 'l', 'll': 'ly', 'm': 'm', 'mm': 'm', 'n': 'n', 'nn': 'ny', 'p': 'px', 'pp': 'px',
    'r': 'rs', 'rr': 'rs', 's': 's', 'ss': 's', 'sch': 'sh', 'sh': 'sh', 't': 'tx', 'tt': 'tx',
    'v': 'v', 'vv': 'v', 'z': 'z', 'zz': 'z', 'zh': 'zh',
}
SOFT = {'bb', 'dd', 'ff', 'gg', 'hh', 'kk', 'mm', 'pp', 'rr', 'ss', 'tt', 'vv', 'zz'}
BACK_SOFT_VOWELS = {'ja', 'jo', 'ju', 'uj'}
DEVOICE = {'v': 'f', 'z': 's', 'b': 'p', 'd': 't', 'g': 'k', 'zh': 'sh'}
VOICE = {v: k for k, v in DEVOICE.items()}
VOICELESS = {'p', 'pp', 't', 'tt', 'k', 'kk', 'f', 'ff', 's', 'ss', 'sh', 'sch', 'h', 'hh', 'c', 'ch'}
VOICED_OBSTRUENTS = {'b', 'bb', 'd', 'dd', 'g', 'gg', 'z', 'zz', 'zh'}
CLITIC = {'в': 'v', 'с': 's', 'к': 'k'}
KEEP_HYPHEN = re.compile(r'-(нибудь|то|либо|ка|таки)$')
POSTFIX = {'ся', 'сь'}

# Words the G2P gets wrong in any song, in its phonemes. A song's `pronounce`
# (practice.conf) adds to these and wins. The G2P reads чт and чн letter by
# letter, and picks берёг / далёко for берег / далеко.
PRONOUNCE = {
    'что': 'sh t oo', 'чтобы': 'sh t oo b y', 'чтоб': 'sh t oo p', 'ничто': 'nn i sh t oo',
    'конечно': 'k a nn je sh n ay', 'скучно': 's k uu sh n ay', 'нарочно': 'n a r oo sh n ay',
    'яичница': 'j i ii sh nn i c ay',
    'берег': 'bb je r i k', 'далеко': 'd a ll i k oo',
}


def tokens(word):
    """'в\\xa0пространстве' -> ['в', 'пространстве']; 'гос-подин' -> ['господин']"""
    if re.search('[a-z]', word):
        word = word.translate(LATIN)
    out = []
    for t in word.replace('\xa0', ' ').split():
        if not KEEP_HYPHEN.search(t):
            t = t.replace('-', '')
        t = t.strip('-')
        if t:
            out.append(t)
    return out


def vocalise(t):
    """'аааа' -> 'а' (sung on one vowel), else None"""
    return t[0] if len(set(t)) == 1 and t[0] in VOWELS else None


def g2p(words, render, env):
    words = sorted(set(words))
    if not words:
        return {}
    r = subprocess.run([render, 'g2p', 'ru'], input='\n'.join(words) + '\n', env=env,
                       capture_output=True, encoding='utf-8', check=True)
    res = {}
    for line in r.stdout.splitlines():
        w, _, ph = line.partition('\t')
        res[w] = ph.split()
    missing = [w for w in words if not res.get(w)]
    if missing:
        raise SystemExit(f'Russian G2P gave nothing for: {", ".join(missing)}')
    return res


def iotate(ph, word):
    """Put back the j between vowels: мигают a uj -> a j uj; a final reduced
    -я (наблюдая: ...aa i) is sung as "ja"."""
    out = []
    for i, p in enumerate(ph):
        if p in IOTATED and i and ph[i - 1] in RU_VOWELS:
            out.append('j')
            if p == 'i' and i == len(ph) - 1 and word.endswith('я'):
                p = 'ay'
        out.append(p)
    return out


def words_to_ru(words, render, env, respell=None, pronounce=None):
    """{lyric word: [Russian G2P phonemes]}. `respell` maps a word to what to
    sing instead ('якак' -> 'я как'); `pronounce` gives a word's phonemes
    directly ('берег' -> 'bb je r i k'), on top of PRONOUNCE."""
    respell, pronounce = respell or {}, {**PRONOUNCE, **(pronounce or {})}
    toks = {w: tokens(respell.get(w, w)) for w in words}
    lookup = {t: vocalise(t) or t for ts in toks.values() for t in ts if t not in CLITIC and t not in pronounce}
    found = g2p(lookup.values(), render, env)
    ru = {t: iotate(found[q], t) for t, q in lookup.items()}
    ru.update({t: p.split() for t, p in pronounce.items()})
    out = {}
    for w, ts in toks.items():
        phs, pending = [], []
        for t in ts:
            if t in CLITIC:
                pending.append(CLITIC[t])
                continue
            p = list(ru[t])
            for c in reversed(pending):        # voicing assimilation to the next word
                if p[0] in VOICELESS:
                    c = DEVOICE.get(c, c)
                elif p[0] in VOICED_OBSTRUENTS:
                    c = VOICE.get(c, c)
                p.insert(0, c)
            pending = []
            phs += p
        out[w] = phs + pending                 # a lone preposition: sing it as written
    return out


def to_tiger(ph):
    out = []
    for i, p in enumerate(ph):
        out.append(TIGER[p])
        if p in SOFT and i + 1 < len(ph) and ph[i + 1] in BACK_SOFT_VOWELS:
            out.append('y')
    return out


def singer_dict(singer_dir):
    """The singer's dsdict-ru.yaml (dsdur/ first, as DIFFS RU loads it), or None."""
    for d in ('dsdur', '.'):
        p = os.path.join(singer_dir, d, 'dsdict-ru.yaml')
        if os.path.isfile(p):
            return p
    return None


def load_replacements(path):
    """`replacements` of a dsdict yaml ({from: a, to: ru/A} lines) -> dict"""
    rep, on = {}, False
    for line in open(path, encoding='utf-8'):
        if re.match(r'^\w+:', line):
            on = line.startswith('replacements:')
            continue
        m = on and re.match(r'^\s*-\s*\{\s*from:\s*"?([^",}]+)"?\s*,\s*to:\s*"?([^",}]+)"?\s*\}', line)
        if m:
            rep[m.group(1).strip()] = m.group(2).strip()
    return rep


class Singer:
    """How a singer sings Russian: its phonemizer and phoneme mapping."""

    def __init__(self, singer_dir):
        d = singer_dict(singer_dir)
        self.native = d is not None
        self.phonemizer = RUSSIAN if self.native else None   # None: keep the default (English)
        self.rep = load_replacements(d) if d else None

    def phonemes(self, ru):
        if not self.native:
            return to_tiger(ru)
        missing = sorted({p for p in ru if p not in self.rep})
        if missing:
            raise SystemExit(f'Russian phonemes {missing} have no replacement in the singer\'s dsdict-ru.yaml')
        return [self.rep[p] for p in ru]


def join_postfix(notes):
    """A lone "ся"/"сь" right after a word (a typo in the score, "крутят ся")
    is joined to that word."""
    start = None
    for i, n in enumerate(notes):
        if n[3] in POSTFIX and start is not None and '[' not in notes[start][3] \
                and n[0] - (notes[i - 1][0] + notes[i - 1][1]) < 20:
            notes[start][3] += n[3]
            n[3] = '+'
        elif n[3] not in ('+', '+~'):
            start = i


def apply(tracks, singers_dir, render, env, respell=None, pronounce=None):
    """Turn the Russian words of openutau-render spec tracks into phonetic
    hints for each track's singer, in place; sets the track's phonemizer."""
    for t in tracks:
        join_postfix(t['notes'])
    words = {n[3] for t in tracks for n in t['notes'] if n[3] not in ('+', '+~')}
    ru = words_to_ru(words, render, env, respell, pronounce)
    for w in sorted(ru):
        print(f'ru: {w} -> {" ".join(ru[w])}', file=sys.stderr)
    for t in tracks:
        s = Singer(os.path.join(singers_dir, t['singer']))
        if s.phonemizer:
            t['phonemizer'] = s.phonemizer
        for n in t['notes']:
            if n[3] in ru:
                n[3] = f'{n[3].replace(" ", "_")}[{" ".join(s.phonemes(ru[n[3]]))}]'
