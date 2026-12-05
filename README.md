# choir-practice-tools

Тренировочные партии для хора, которые **поют со словами**. Скрипты берут
хоровую партитуру MuseScore (SATB, с текстом) и минусовку, если она есть, и
делают mp3 для каждой партии: голос партии отдельно, вместе с остальными
партиями (их тише), с минусовкой, с пианино, на обычной и на медленной
скорости.

Поют нейросетевые певцы [LUNAI Project](https://lunaiproject.github.io/)
(DiffSinger) в движке [OpenUtau](https://github.com/openutau/OpenUtau),
по-русски и по-английски.

## Что получается

    practice/
    ├── Soprano/
    │   ├── song_soprano.mp3              партия одна
    │   ├── song_soprano+all.mp3          и остальные партии тише
    │   ├── song_soprano+minus.mp3        с минусовкой
    │   ├── song_soprano+all+minus.mp3
    │   └── song_soprano+piano….mp3       то же, но партию дублирует пианино
    ├── Alto/  Tenor/  Bass/
    ├── song_SATB.mp3                     все партии вместе
    └── song_SATB+minus.mp3               все партии с минусовкой

Каждая спетая партия проверяется по высоте: скрипт сверяет её с нотами и
пишет, сколько нот промахнулось больше чем на 60 центов.

## Как это работает

    партитура.mscz ─MuseScore─▶ MIDI с текстом
                                 │
    минусовка ─analyze.py─▶ темп и начало такта 1 (или карта темпа)
                                 │
    текст ─(ru.py: русский G2P)─▶ фонемы ─openutau-render─▶ голос каждой партии
                                 │
                      check.py (высота) · fluidsynth (пианино) · ffmpeg (сведение, mp3)

## Быстрый старт (Fedora)

    sudo dnf install musescore dotnet-sdk-10.0 ffmpeg python3-numpy git curl unzip \
        fluidsynth fluid-soundfont-gm
    ./setup_openutau.sh        # один раз: OpenUtau и голоса LUNAI в ~/.cache/choir-practice

Без `dotnet-sdk-10.0` `setup_openutau.sh` скачает готовый рендерер для
Linux x86-64 из [релизов](https://github.com/Singing-in-Seattle-Choir/choir-practice-tools/releases).

Положите рядом с партитурой и минусовкой `practice.conf`:

    [practice]
    score = Песня.mscz
    backing = backing.mp3
    out_dir = practice
    language = ru
    piano = yes
    speeds = 1.0 0.85

и запустите:

    python3 make_practice.py путь/к/песне

При первом запуске `analyze.py` сам найдёт темп минусовки и начало
первого такта и допишет их в `practice.conf`.

Всё остальное (ключи `practice.conf`, выбор певцов и тембров, ударения и
произношение, a cappella, минусовка в другой тональности, как устроен
каждый шаг и известные ограничения) описано в **[HOWTO.md](HOWTO.md)**.

## Файлы

| файл | что делает |
|---|---|
| `make_practice.py` | весь конвейер одной командой |
| `setup_openutau.sh` | ставит OpenUtau, голоса LUNAI и собирает (или скачивает) рендерер |
| `build_release.sh` | собирает готовый рендерер для релиза |
| `voice_lab.py` | пробы певцов и тембров на куске песни |
| `openutau-render/` | консольный рендерер на ядре OpenUtau (C#) |
| `lib/analyze.py` | темп минусовки и смещение такта 1 |
| `lib/ou_spec.py` | MIDI с текстом → задание для `openutau-render` |
| `lib/ru.py` | русский текст → фонемы певца, словарь исправлений G2P |
| `lib/check.py` | сверка высоты спетого с нотами |
| `lib/mix.py`, `lib/mix_choir.py` | сведение: одна партия / все партии вместе |
| `lib/midifile.py`, `lib/timemap.py` | MIDI; время партитуры → время в минусовке |

В корне то, что запускают руками; в `lib/` шаги конвейера и модули, которые
вызывает `make_practice.py`.

## Лицензии

Код — [MIT](LICENSE).

Голоса LUNAI в репозиторий не входят, `setup_openutau.sh` скачивает их
сам. Их можно использовать **только некоммерчески** и с подписью
«&lt;Имя&gt; from LUNAI Project» ([условия](https://lunaiproject.github.io/termsofuse)); скрипты пишут её в комментарий каждого mp3.
OpenUtau распространяется под лицензией MIT. В готовом рендерере из
релизов лицензии всего, что в него входит (OpenUtau, .NET, пакеты NuGet),
лежат рядом с ним: `THIRD-PARTY-NOTICES.txt` и `licenses/`.
