// Headless OpenUtau renderer for choir practice tracks.
//
//   openutau-render singers
//   openutau-render render <spec.json> <out-dir>
//   openutau-render g2p ru < words.txt
//
// g2p prints "word<TAB>phonemes" for each word on stdin (one per line), using
// OpenUtau's own G2P for the language (dictionary, else its neural model).
//
// spec.json:
//   { "name": "song", "bpm": 127.0, "tempos": [[tick, bpm], ...] (optional tempo map),
//     "tracks": [ { "name": "Bass", "singer": "<singer id>", "color": "04 Vinyl",
//                   "phonemizer": "OpenUtau.Core.DiffSinger.DiffSingerEnglishPhonemizer",
//                   "notes": [ [posTick, durTick, midiTone, "lyric", glideTicks?], ... ] } ] }
//
// Ticks are 480 per quarter. Lyrics follow OpenUtau conventions: the whole word
// on its first note, "+" for each following syllable, "+~" to hold a vowel.
// glideTicks > 0 makes the pitch slide into the note from the previous one
// over that many ticks (a glissando) instead of the default 80 ms portamento.
//
// It builds the project with the OpenUtau core API, saves <out-dir>/<name>.ustx
// (open it in the OpenUtau GUI to inspect or tweak), loads it back exactly as
// the GUI would, waits for the phonemizers and renders every track to
// <out-dir>/<name>_<track>.wav, like File > Export Audio > Export Wav Files.
//
// The init sequence (ToolsManager, DocManager, SingerManager on a dedicated
// "main" thread) follows OpenUtau's SplashWindow and its UI tests.

using System.Collections.Concurrent;
using System.Text;
using System.Text.Json;
using OpenUtau.Api;
using OpenUtau.Classic;
using OpenUtau.Core;
using OpenUtau.Core.Format;
using OpenUtau.Core.Ustx;
using Serilog;

namespace OpenUtauRender;

public static class Program {
    public static int Main(string[] args) {
        Encoding.RegisterProvider(CodePagesEncodingProvider.Instance);
        Log.Logger = new LoggerConfiguration()
            .MinimumLevel.Warning()
            .WriteTo.Console(standardErrorFromLevel: Serilog.Events.LogEventLevel.Verbose)
            .CreateLogger();
        if (args.Length == 0 || (args[0] == "render" && args.Length != 3) || (args[0] == "g2p" && args.Length != 2)) {
            Console.Error.WriteLine("usage: openutau-render singers | render <spec.json> <out-dir> | g2p ru < words");
            return 2;
        }
        if (args[0] == "g2p") {
            return G2p(args[1]);
        }
        using var loop = new MainLoop();
        var errors = new ErrorCollector();
        loop.Run(() => {
            Directory.CreateDirectory(PathManager.Inst.CachePath);
            ToolsManager.Inst.Initialize();
            DocManager.Inst.Initialize(loop.Thread, loop);
            DocManager.Inst.PostOnUIThread = action => loop.Run(action);
            DocManager.Inst.AddSubscriber(errors);
            SingerManager.Inst.Initialize();
        }).Wait();
        Console.Error.WriteLine($"OpenUtau data: {PathManager.Inst.DataPath}");
        var rc = args[0] switch {
            "singers" => Singers(),
            "render" => Render(loop, args[1], args[2]),
            _ => 2,
        };
        foreach (var m in errors.Messages) {
            Console.Error.WriteLine("error: " + m);
            rc = rc == 0 ? 1 : rc;
        }
        return rc;
    }

    static int G2p(string lang) {
        IG2p g2p = lang switch {
            "ru" => new OpenUtau.Core.G2p.RussianG2p(),
            _ => throw new ArgumentException($"g2p: unsupported language {lang}"),
        };
        var stdin = new StreamReader(Console.OpenStandardInput(), Encoding.UTF8);
        var stdout = new StreamWriter(Console.OpenStandardOutput(), new UTF8Encoding(false)) { AutoFlush = false };
        string? line;
        while ((line = stdin.ReadLine()) != null) {
            var w = line.Trim();
            if (w.Length == 0) continue;
            var ph = g2p.Query(w.ToLowerInvariant());
            stdout.WriteLine($"{w}\t{(ph == null ? "" : string.Join(' ', ph))}");
        }
        stdout.Flush();
        return 0;
    }

    static int Singers() {
        foreach (var s in SingerManager.Inst.Singers.Values.OrderBy(s => s.Id, StringComparer.Ordinal)) {
            s.EnsureLoaded();
            var colors = s.Subbanks.Select(b => b.Color).ToHashSet().OrderBy(c => c);
            Console.WriteLine($"{s.Id}\t{s.Name}\t{s.SingerType}\tcolors: {string.Join(", ", colors)}\tdefault phonemizer: {s.DefaultPhonemizer}");
        }
        return 0;
    }

    sealed record TrackSpec(string name, string singer, string? color, string phonemizer, List<JsonElement[]> notes);
    sealed record Spec(string name, double bpm, List<TrackSpec> tracks, List<double[]>? tempos = null);

    static int Render(MainLoop loop, string specPath, string outDir) {
        var spec = JsonSerializer.Deserialize<Spec>(File.ReadAllText(specPath))
            ?? throw new InvalidDataException(specPath);
        outDir = Path.GetFullPath(outDir);
        Directory.CreateDirectory(outDir);
        var ustx = Path.Combine(outDir, spec.name + ".ustx");

        // 1. build the project with the core API and save it as ustx
        loop.Run(() => {
            var project = Ustx.Create();
            project.tempos = spec.tempos is { Count: > 0 }
                ? spec.tempos.Select(t => new UTempo((int)t[0], t[1])).ToList()
                : [new UTempo(0, spec.bpm)];
            project.timeSignatures = [new UTimeSignature(0, 4, 4)];
            project.tracks = [];
            project.parts = [];
            foreach (var (t, i) in spec.tracks.Select((t, i) => (t, i))) {
                var singer = SingerManager.Inst.GetSinger(t.singer)
                    ?? throw new ArgumentException($"singer not found: {t.singer} (see `openutau-render singers`)");
                var factory = PhonemizerFactory.Get(t.phonemizer)
                    ?? throw new ArgumentException($"phonemizer not found: {t.phonemizer}");
                var track = new UTrack(t.name) { TrackNo = i, Singer = singer, Phonemizer = factory.Create() };
                project.tracks.Add(track);
                var part = new UVoicePart { trackNo = i, position = 0, name = t.name };
                var end = 0;
                foreach (var n in t.notes) {
                    var note = project.CreateNote(n[2].GetInt32(), n[0].GetInt32(), n[1].GetInt32());
                    note.lyric = n[3].GetString() ?? "a";
                    if (n.Length > 4 && n[4].GetInt32() > 0) {
                        // glissando: slide from the previous note over the given ticks
                        var bpm = spec.tempos?.LastOrDefault(t => t[0] <= note.position)?[1] ?? spec.bpm;
                        var ms = (float)(n[4].GetInt32() * 60000.0 / 480 / bpm);
                        note.pitch.data.Clear();
                        note.pitch.AddPoint(new PitchPoint(-ms, 0, PitchPointShape.io));
                        note.pitch.AddPoint(new PitchPoint(0, 0, PitchPointShape.io));
                    }
                    part.notes.Add(note);
                    end = Math.Max(end, note.End);
                }
                part.Duration = end + 1920;
                project.parts.Add(part);
            }
            Ustx.Save(ustx, project);
        }).Wait();
        Console.Error.WriteLine($"saved {ustx}");

        // 2. load it back as the GUI does, with each track's voice color preset
        var project = loop.Run(() => {
            var p = Formats.ReadProject([ustx]) ?? throw new InvalidDataException($"cannot read {ustx}");
            foreach (var (t, track) in spec.tracks.Zip(p.tracks)) {
                if (string.IsNullOrEmpty(t.color) || track.Singer == null) {
                    continue;
                }
                track.Singer.EnsureLoaded();
                var colors = track.Singer.Subbanks.Select(b => b.Color).ToHashSet().OrderBy(c => c).ToArray();
                var idx = Array.IndexOf(colors, t.color);
                if (idx < 0) {
                    throw new ArgumentException($"{t.name}: voice color \"{t.color}\" not in [{string.Join(", ", colors)}]");
                }
                var exp = p.expressions[Ustx.CLR].Clone();
                exp.options = colors;
                exp.max = colors.Length - 1;
                exp.CustomDefaultValue = idx;
                track.VoiceColorExp = exp;
            }
            DocManager.Inst.ExecuteCmd(new LoadProjectNotification(p));
            return p;
        }).Result;
        foreach (var track in project.tracks) {
            if (track.Singer == null || !track.Singer.Found) {
                Console.Error.WriteLine($"track {track.TrackName}: singer not found");
                return 1;
            }
        }

        // 3. wait for phonemizers, then render each track
        WaitIdle(loop, project);
        var export = Path.Combine(outDir, spec.name + ".wav");
        PlaybackManager.Inst.RenderToFiles(project, export).Wait();
        foreach (var track in project.tracks) {
            Console.WriteLine(PathManager.Inst.GetExportPath(export, track));
        }
        return 0;
    }

    static void WaitIdle(MainLoop loop, UProject project) {
        var stable = 0;
        var t0 = DateTime.Now;
        while (stable < 5) {
            Thread.Sleep(200);
            var ready = loop.Run(() => project.parts.OfType<UVoicePart>()
                .All(p => p.notes.Count == 0 || p.PhonemesUpToDate && p.renderPhrases.Count > 0)).Result;
            stable = ready ? stable + 1 : 0;
            if (DateTime.Now - t0 > TimeSpan.FromMinutes(10)) {
                throw new TimeoutException("phonemizers did not finish in 10 minutes");
            }
        }
    }
}

sealed class ErrorCollector : ICmdSubscriber {
    public ConcurrentQueue<string> Messages { get; } = new();

    public void OnNext(UCommand cmd, bool isUndo) {
        if (cmd is ErrorMessageNotification error) {
            Messages.Enqueue(error.e?.ToString() ?? error.message);
        }
    }
}

/// <summary>A single-thread TaskScheduler standing in for the GUI's UI thread.</summary>
sealed class MainLoop : TaskScheduler, IDisposable {
    readonly BlockingCollection<Task> queue = [];

    public Thread Thread { get; }

    public MainLoop() {
        Thread = new Thread(() => {
            foreach (var task in queue.GetConsumingEnumerable()) {
                TryExecuteTask(task);
            }
        }) { IsBackground = true, Name = "main" };
        Thread.Start();
    }

    public Task Run(Action action) =>
        Task.Factory.StartNew(action, CancellationToken.None, TaskCreationOptions.None, this);

    public Task<T> Run<T>(Func<T> func) =>
        Task.Factory.StartNew(func, CancellationToken.None, TaskCreationOptions.None, this);

    protected override void QueueTask(Task task) => queue.Add(task);

    protected override bool TryExecuteTaskInline(Task task, bool taskWasPreviouslyQueued) =>
        Thread.CurrentThread == Thread && TryExecuteTask(task);

    protected override IEnumerable<Task> GetScheduledTasks() => queue.ToArray();

    public void Dispose() => queue.CompleteAdding();
}
