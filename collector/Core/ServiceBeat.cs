using System.Text.Json;

namespace MicaCollector;

// 属性顺序就是发出去的键顺序，和接收端的测试向量逐字节一致。时间都是「多久以前」。
public record WorkerExit(string why, int? code, long ago_ms);
public record ServiceGap(string kind, long ago_ms, long ms, string error);
public record ServiceStatus(string app, string @event, int every_s, long up_ms, long boot_ms, string last_end,
    string worker, int restarts, WorkerExit? exit, ServiceGap? gap, string error);

/// <summary>
/// 服务主进程自己发的心跳，每分钟一个包。采集子进程崩溃、卡死时照样发，
/// 恢复以后还说得出断线期间发生过什么。任何失败都不能影响采集：
/// 看门狗只碰 gate（只改内存），发包、写文件、写日志都在 io 里做，卡住也挡不到它。
/// uptime = Windows 已运行的毫秒数，包含睡眠的时间，不受改系统时间影响。
/// </summary>
public sealed class ServiceBeat
{
    public const int EverySeconds = 60;
    // 超过 15 秒没有数据就算断线，睡眠的门槛要比它低。
    const int RetryMs = 10_000, SleepMs = 10_000, MergeMs = 30_000, WakeMinMs = 15_000, WakeMs = 120_000;
    sealed record Saved(string End, ulong Session);
    sealed record Gap(string Kind, long From, long To, string Error);

    readonly Lock gate = new(), io = new();
    readonly Source source;
    readonly string path;
    readonly Action<byte[]> send;
    readonly Action<string> log;
    readonly Func<long> uptime;
    readonly TimeProvider clock;
    readonly Sealer seal;
    readonly long began;

    // 只在 io 里用
    ulong session, sequence;
    string lastEnd = "first";
    bool opened, failing, closed;
    long next, last, ticked;

    // 只在 gate 里用
    string worker = "stopped", error = "", pending = "start";
    int restarts, exits;
    bool started, waking;
    (string Why, int? Code, long At)? exit;
    Gap? gap;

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
        began = next = ticked = this.uptime();
        last = began - RetryMs;
    }

    // 读写状态文件可能慢，不放在构造函数里，免得推迟采集启动。
    void Open()
    {
        if (opened) return;
        opened = true;
        Saved? saved = null;
        try { if (File.Exists(path)) saved = JsonSerializer.Deserialize<Saved>(File.ReadAllBytes(path)); }
        catch (Exception e) { log("上次的服务状态无法读取 " + e.Message); }
        // 上次没有写下「正常结束」，说明是断电、死机或进程被结束。
        lastEnd = saved?.End switch { null => "first", "stop" => "stop", "shutdown" => "shutdown", _ => "crash" };
        session = Math.Max((ulong)clock.GetUtcNow().ToUnixTimeMilliseconds(), (saved?.Session ?? 0) + 1);
        Save("running");
        log(lastEnd switch
        {
            "first" => "服务心跳已启动",
            "stop" => "服务心跳已启动，上次是正常停止",
            "shutdown" => "服务心跳已启动，上次是 Windows 关机或重启",
            _ => "服务心跳已启动，上次没有正常结束（断电、死机或进程被结束）"
        });
        // 读写文件慢不算睡眠。
        ticked = uptime();
    }

    void Save(string end)
    {
        try { Settings.AtomicJson(path, new Saved(end, session)); }
        catch (Exception e) { log("服务状态写入失败 " + e.Message); }
    }

    // 状态文件可能是手工改过或写坏的，文字可能为空。
    static string Cut(string? text, int length = 120) => text == null ? "" : text.Length <= length ? text
        : text[..(length > 0 && char.IsHighSurrogate(text[length - 1]) ? length - 1 : length)];

    public void WorkerStarted()
    {
        lock (gate)
        {
            worker = "running";
            if (started) restarts++;
            started = true;
        }
    }

    /// <summary>why：exit = 自己退出，hung = 超过 60 秒没有进展被结束</summary>
    public void WorkerExited(string why, int? code)
    {
        lock (gate)
        {
            worker = "stopped";
            exit = (why, code, uptime());
            exits++;
            pending = "exit";
        }
    }

    public void WorkerError(string? text)
    {
        lock (gate) error = Cut(text);
    }

    /// <summary>本机发不出去。数据每秒都发，子进程比每分钟一次的心跳先发现</summary>
    public void SendFailed(string? text)
    {
        lock (gate) Note("send", uptime(), text);
    }

    /// <summary>子进程最近一次真正发出去的时间。唤醒以后发出去过，保护就到此为止</summary>
    public void SendWorked(long at)
    {
        lock (gate)
            if (gap is { Kind: "sleep" } g && at > g.To) waking = false;
    }

    void Note(string kind, long from, string? text)
    {
        long now = uptime();
        // 刚唤醒时网卡还没好，发不出去是睡眠的后果，不另算。发得出去以后再断就是另一回事。
        if (kind == "send" && gap is { Kind: "sleep" } && now - gap.To < (waking ? WakeMs : WakeMinMs)) return;
        // 连着的发送失败算一次，两次睡眠各算各的。
        gap = kind == "send" && gap is { Kind: "send" } g && now - g.To <= MergeMs
            ? g with { To = now, Error = Cut(text) } : new Gap(kind, from, now, Cut(text));
    }

    /// <summary>每秒调用一次，到时间才发</summary>
    public void Tick()
    {
        lock (io)
        {
            if (closed) return;
            Open();
            long now = uptime(), slept = now - ticked;
            string name;
            int told;
            lock (gate)
            {
                if (slept > SleepMs)
                {
                    Note("sleep", ticked, "");
                    waking = true;
                    next = now;
                }
                (name, told) = (pending, exits);
            }
            if (slept > SleepMs) log($"电脑睡眠或卡住了 {slept / 1000} 秒");
            // 子进程反复退出时，最多每 10 秒说一次。
            if (now >= next || (name != "" && !failing && now - last >= RetryMs))
            {
                bool sent = Emit(name == "" ? "beat" : name);
                if (sent)
                    lock (gate)
                    {
                        // 发的时候又退出了一次，下次再说。
                        if (exits == told) pending = "";
                        waking = false;
                    }
                next = now + (sent ? EverySeconds * 1000 : RetryMs);
                last = now;
            }
            // 自己发包、写日志花的时间不算睡眠。
            ticked = uptime();
        }
    }

    Packet Body(string name)
    {
        ServiceStatus status;
        lock (gate)
        {
            long now = uptime();
            status = new ServiceStatus(V4.App, name, EverySeconds, now - began, now, lastEnd, worker, restarts,
                exit is { } e ? new(e.Why, e.Code, now - e.At) : null,
                gap is { } g ? new(g.Kind, now - g.To, g.To - g.From, g.Error) : null, error);
        }
        // 有的字写成 JSON 要 6 到 12 字节。太长就缩短错误文字，其余内容一定要发出去。
        for (int length = 120; ; length -= 20)
        {
            var packet = V4.Service(status with
            {
                error = Cut(status.error, length),
                gap = status.gap == null ? null : status.gap with { error = Cut(status.gap.error, length) }
            });
            if (packet.Body.Length <= V4.MaxBody || length == 0) return packet;
        }
    }

    bool Emit(string name)
    {
        var raw = V4.Encode(Body(name), source.Code, 0, session, ++sequence, clock.GetUtcNow().ToUnixTimeMilliseconds(), seal);
        try { send(raw); }
        catch (Exception ex)
        {
            if (!failing) log("服务心跳发送失败 " + ex.Message);
            failing = true;
            SendFailed(ex.Message);
            return false;
        }
        if (failing) log("服务心跳恢复发送");
        failing = false;
        return true;
    }

    /// <summary>停服务（stop）或关机（shutdown）时调用。UDP 可能丢，连发 3 次。调用的一方要限时等待</summary>
    public void End(string how)
    {
        lock (io)
        {
            if (closed) return;
            Open();
            closed = true;
            Save(how);
            for (int i = 0; i < 3; i++)
            {
                if (i > 0) Thread.Sleep(100);
                try { Emit(how); }
                catch (Exception e) { log("服务心跳异常 " + e.Message); }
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
