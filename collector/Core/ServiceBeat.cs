using System.Text.Json;

namespace MicaCollector;

// 属性顺序就是发出去的键顺序，和接收端的测试向量逐字节一致。时间都是「多久以前」。
public record WorkerExit(string why, int? code, long ago_ms);
public record ServiceGap(string kind, long ago_ms, long ms, string error);
public record ServiceStatus(string app, string @event, int every_s, long up_ms, long boot_ms, string last_end,
    string worker, int restarts, WorkerExit? exit, ServiceGap? gap, string error);

/// <summary>
/// 服务主进程自己发的心跳，每分钟一个包。采集子进程崩溃、卡死时照样发，
/// 恢复以后还说得出断线期间发生过什么。任何失败都不能影响采集。
/// uptime = Windows 已运行的毫秒数，包含睡眠的时间，不受改系统时间影响。
/// </summary>
public sealed class ServiceBeat
{
    public const int EverySeconds = 60;
    const int RetryMs = 10_000, SleepMs = 30_000, MergeMs = 30_000, WakeMs = 120_000;
    sealed record Saved(string End, ulong Session);
    sealed record Gap(string Kind, long From, long To, string Error);

    readonly Lock gate = new();
    readonly Source source;
    readonly string path;
    readonly Action<byte[]> send;
    readonly Action<string> log;
    readonly Func<long> uptime;
    readonly TimeProvider clock;
    readonly Sealer seal;
    readonly ulong session;
    readonly long began;
    readonly string lastEnd;
    ulong sequence;
    string worker = "stopped", error = "", pending = "start";
    int restarts;
    (string Why, int? Code, long At)? exit;
    Gap? gap;
    long next, last, ticked;
    bool failing, ended;

    public ServiceBeat(Source source, string path, Action<byte[]> send, Action<string> log,
        Func<long>? uptime = null, TimeProvider? clock = null)
    {
        this.source = source;
        this.path = path;
        this.send = send;
        this.log = log;
        this.uptime = uptime ?? (() => Environment.TickCount64);
        this.clock = clock ?? TimeProvider.System;
        seal = new Sealer(Convert.FromBase64String(source.Key), source.Code);
        Saved? saved = null;
        try { if (File.Exists(path)) saved = JsonSerializer.Deserialize<Saved>(File.ReadAllBytes(path)); }
        catch (Exception e) { log("上次的服务状态无法读取 " + e.Message); }
        // 上次没有写下「正常结束」，说明是断电、死机或进程被结束。
        lastEnd = saved?.End switch { null => "first", "stop" => "stop", "shutdown" => "shutdown", _ => "crash" };
        session = Math.Max((ulong)this.clock.GetUtcNow().ToUnixTimeMilliseconds(), (saved?.Session ?? 0) + 1);
        began = ticked = this.uptime();
        next = began;
        last = began - RetryMs;
        Save("running");
        log(lastEnd switch
        {
            "first" => "服务心跳已启动",
            "stop" => "服务心跳已启动，上次是正常停止",
            "shutdown" => "服务心跳已启动，上次是 Windows 关机或重启",
            _ => "服务心跳已启动，上次没有正常结束（断电、死机或进程被结束）"
        });
    }

    void Save(string end)
    {
        try { Settings.AtomicJson(path, new Saved(end, session)); }
        catch (Exception e) { log("服务状态写入失败 " + e.Message); }
    }

    static string Cut(string text) => text.Length <= 120 ? text
        : text[..(char.IsHighSurrogate(text[119]) ? 119 : 120)];

    public void WorkerStarted()
    {
        lock (gate) worker = "running";
    }

    /// <summary>why：exit = 自己退出，hung = 超过 60 秒没有进展被结束</summary>
    public void WorkerExited(string why, int? code)
    {
        lock (gate)
        {
            if (ended) return;
            worker = "stopped";
            restarts++;
            exit = (why, code, uptime());
            pending = "exit";
        }
    }

    public void WorkerError(string text)
    {
        lock (gate) error = Cut(text);
    }

    /// <summary>本机发不出去。数据每秒都发，子进程比每分钟一次的心跳先发现</summary>
    public void SendFailed(string text)
    {
        lock (gate) Note("send", uptime(), text);
    }

    void Note(string kind, long from, string text)
    {
        long now = uptime();
        // 刚唤醒时网卡还没好，发不出去是睡眠的后果，不另算。
        if (kind == "send" && gap is { Kind: "sleep" } && now - gap.To < WakeMs) return;
        gap = gap is { } g && g.Kind == kind && now - g.To <= MergeMs
            ? g with { To = now, Error = Cut(text) } : new Gap(kind, from, now, Cut(text));
    }

    /// <summary>每秒调用一次，到时间才发</summary>
    public void Tick()
    {
        lock (gate)
        {
            if (ended) return;
            long now = uptime();
            if (now - ticked > SleepMs)
            {
                Note("sleep", ticked, "");
                log($"电脑睡眠或卡住了 {(now - ticked) / 1000} 秒");
                next = now;
            }
            ticked = now;
            // 子进程反复退出时，最多每 10 秒说一次。
            if (now < next && (pending == "" || failing || now - last < RetryMs)) return;
            string name = pending == "" ? "beat" : pending;
            if (Emit(name))
            {
                pending = "";
                next = now + EverySeconds * 1000;
            }
            else next = now + RetryMs;
            last = now;
        }
    }

    bool Emit(string name)
    {
        long now = uptime();
        var body = new ServiceStatus(V4.App, name, EverySeconds, now - began, now, lastEnd, worker, restarts,
            exit is { } e ? new(e.Why, e.Code, now - e.At) : null,
            gap is { } g ? new(g.Kind, now - g.To, g.To - g.From, g.Error) : null, error);
        try
        {
            send(V4.Encode(V4.Service(body), source.Code, 0, session, ++sequence, clock.GetUtcNow().ToUnixTimeMilliseconds(), seal));
            if (failing) log("服务心跳恢复发送");
            failing = false;
            return true;
        }
        catch (Exception ex)
        {
            if (!failing) log("服务心跳发送失败 " + ex.Message);
            failing = true;
            Note("send", now, ex.Message);
            return false;
        }
    }

    /// <summary>停服务（stop）或关机（shutdown）前调用。UDP 可能丢，连发 3 次</summary>
    public void End(string how)
    {
        lock (gate)
        {
            if (ended) return;
            ended = true;
            Save(how);
            for (int i = 0; i < 3; i++)
            {
                if (i > 0) Thread.Sleep(100);
                Emit(how);
            }
        }
    }

    public async Task RunAsync(CancellationToken token)
    {
        while (!token.IsCancellationRequested)
        {
            try { Tick(); }
            catch (Exception e) { log("服务心跳异常 " + e.Message); }
            await Task.Delay(1000, token);
        }
    }
}
