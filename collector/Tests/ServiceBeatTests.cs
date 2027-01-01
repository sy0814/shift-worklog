using System.Security.Cryptography;
using System.Text.Json;

namespace MicaCollector;

public class ServiceBeatTests : IDisposable
{
    readonly DirectoryInfo root = Directory.CreateTempSubdirectory();
    public void Dispose() => root.Delete(true);
    static readonly Source Demo = new()
    {
        Code = 'A', Enabled = true, Key = Convert.ToBase64String(RandomNumberGenerator.GetBytes(32))
    };
    readonly List<(ulong Session, ulong Seq, JsonElement Body)> sent = [];
    readonly List<string> logs = [];
    long now = 5_000_000;
    string? broken;
    string StatePath => Path.Combine(root.FullName, "A.service.json");

    ServiceBeat Start() => new(Demo, StatePath, raw =>
    {
        if (broken != null) throw new IOException(broken);
        Assert.InRange(raw.Length, 88, 1200);
        var plain = ProtocolTests.Open(raw, Convert.FromBase64String(Demo.Key));
        Assert.Equal(6, plain[4]);
        sent.Add((BitConverter.ToUInt64(plain, 8), BitConverter.ToUInt64(plain, 16), JsonDocument.Parse(plain[40..^16]).RootElement));
    }, logs.Add, () => now);

    void Run(ServiceBeat beat, int seconds)
    {
        for (int i = 0; i < seconds; i++)
        {
            now += 1000;
            beat.Tick();
        }
    }

    string Event(int i) => sent[i].Body.GetProperty("event").GetString()!;
    JsonElement Last(string field) => sent[^1].Body.GetProperty(field);

    [Fact]
    public void OncePerMinute()
    {
        var beat = Start();
        Run(beat, 600);
        Assert.InRange(sent.Count, 10, 11);
        Assert.Equal("start", Event(0));
        Assert.All(Enumerable.Range(1, sent.Count - 1), i => Assert.Equal("beat", Event(i)));
        Assert.Equal("first", Last("last_end").GetString());
        Assert.Equal(5_000_000, Last("boot_ms").GetInt64() - Last("up_ms").GetInt64());
        Assert.Equal(Enumerable.Range(1, sent.Count).Select(i => (ulong)i), sent.Select(s => s.Seq));
    }

    [Theory]
    [InlineData("stop", "stop")]
    [InlineData("shutdown", "shutdown")]
    [InlineData(null, "crash")]
    public void RemembersHowItEnded(string? end, string expected)
    {
        var first = Start();
        Run(first, 1);
        if (end != null)
        {
            first.End(end);
            Assert.Equal(4, sent.Count);
            Assert.All(new[] { 1, 2, 3 }, i => Assert.Equal(end, Event(i)));
            Run(first, 120);
            Assert.Equal(4, sent.Count);
        }
        ulong session = sent[^1].Session;
        Run(Start(), 1);
        Assert.Equal(expected, Last("last_end").GetString());
        Assert.True(sent[^1].Session > session);
    }

    [Fact]
    public void DamagedStateIsNotReportedAsCrash()
    {
        File.WriteAllText(StatePath, "{");
        Run(Start(), 1);
        Assert.Equal("first", Last("last_end").GetString());
    }

    [Fact]
    public void WorkerExitIsSentAtOnceButNotFlooded()
    {
        var beat = Start();
        Run(beat, 30);
        Assert.Single(sent);
        beat.WorkerStarted();
        beat.WorkerError(new string('错', 119) + "😀");
        beat.WorkerExited("exit", -1073741819);
        Run(beat, 1);
        Assert.Equal("exit", Event(1));
        Assert.Equal("stopped", Last("worker").GetString());
        Assert.Equal(-1073741819, Last("exit").GetProperty("code").GetInt32());
        Assert.Equal(new string('错', 119), Last("error").GetString());
        for (int i = 0; i < 30; i++)
        {
            beat.WorkerStarted();
            beat.WorkerExited("hung", null);
            Run(beat, 1);
        }
        Assert.InRange(sent.Count, 4, 5);
        Assert.InRange(Last("restarts").GetInt32(), 20, 30);
        Assert.Equal(JsonValueKind.Null, Last("exit").GetProperty("code").ValueKind);
    }

    [Fact]
    public void TellsAboutSendFailureAfterwards()
    {
        var beat = Start();
        Run(beat, 5);
        broken = "网络不可达";
        beat.SendFailed("网络不可达", now, now - 1000);
        for (int i = 0; i < 36; i++)
        {
            Run(beat, 5);
            beat.SendFailed("网络不可达", now, now - 1000);
        }
        broken = null;
        Run(beat, 70);
        var gap = Last("gap");
        Assert.Equal("send", gap.GetProperty("kind").GetString());
        Assert.InRange(gap.GetProperty("ms").GetInt64(), 180_000, 190_000);
        Assert.InRange(gap.GetProperty("ago_ms").GetInt64(), 50_000, 70_000);
        Assert.Equal("网络不可达", gap.GetProperty("error").GetString());
        Assert.Single(logs, l => l.Contains("发送失败"));
    }

    [Fact]
    public void SleepIsNotMistakenForNetwork()
    {
        var beat = Start();
        Run(beat, 5);
        now += 600_000;
        broken = "网卡还没好";
        beat.Tick();
        beat.SendFailed("网卡还没好", now, now - 1000);
        Run(beat, 20);
        broken = null;
        Run(beat, 15);
        Assert.Equal("sleep", Last("gap").GetProperty("kind").GetString());
        Assert.Equal(600_000, Last("gap").GetProperty("ms").GetInt64());
    }

    [Fact]
    public void BadDiskDoesNotStopIt()
    {
        Directory.CreateDirectory(StatePath);
        var beat = Start();
        Run(beat, 1);
        beat.End("stop");
        Assert.Equal(4, sent.Count);
        Assert.Contains(logs, l => l.Contains("写入失败"));
    }

    [Fact]
    public void LargestPacketFits()
    {
        var beat = Start();
        foreach (var text in new[] { new string('错', 200), new string('\u2028', 200), string.Concat(Enumerable.Repeat("😀", 100)) })
        {
            sent.Clear();
            beat.WorkerError(text);
            beat.WorkerExited("hung", int.MinValue);
            beat.SendFailed(text, now, now - 1000);
            Run(beat, 60);
            Assert.NotEmpty(sent);
            Assert.NotEmpty(Last("error").GetString()!);
        }
    }

    [Fact]
    public void FirstExitIsNotARestart()
    {
        var beat = Start();
        beat.WorkerStarted();
        beat.WorkerExited("exit", 1);
        Run(beat, 1);
        Assert.Equal(0, Last("restarts").GetInt32());
        beat.WorkerStarted();
        Run(beat, 60);
        Assert.Equal(1, Last("restarts").GetInt32());
    }

    /// <summary>发包卡住时，看门狗调用的方法必须立刻返回，否则卡死的子进程没人回收</summary>
    [Fact]
    public async Task StuckSendDoesNotBlockWatchdog()
    {
        using var entered = new ManualResetEventSlim();
        using var release = new ManualResetEventSlim();
        var beat = new ServiceBeat(Demo, StatePath, _ => { entered.Set(); release.Wait(); }, _ => { }, () => now);
        var sending = Task.Run(beat.Tick);
        Assert.True(entered.Wait(5000));
        try
        {
            await Task.Run(() =>
            {
                beat.WorkerStarted();
                beat.WorkerError(null);
                beat.SendFailed(null, now, now - 1000);
                beat.WorkerExited("exit", 1);
            }).WaitAsync(TimeSpan.FromSeconds(5));
        }
        finally { release.Set(); }
        await sending;
    }

    [Fact]
    public void ShortSleepIsNoticed()
    {
        var beat = Start();
        Run(beat, 5);
        now += 20_000;
        beat.Tick();
        Assert.Equal("sleep", Last("gap").GetProperty("kind").GetString());
    }

    [Fact]
    public void TwoSleepsAreNotMerged()
    {
        var beat = Start();
        Run(beat, 5);
        now += 17_000;
        beat.Tick();
        Run(beat, 11);
        now += 16_000;
        beat.Tick();
        Assert.Equal(16_000, Last("gap").GetProperty("ms").GetInt64());
    }

    [Fact]
    public void WorkerSuccessEndsWakeProtection()
    {
        var beat = Start();
        Run(beat, 5);
        now += 600_000;
        broken = "断开";
        beat.Tick();
        Run(beat, 8);
        long worked = now;
        for (int i = 0; i < 20; i++)
        {
            Run(beat, 1);
            beat.SendFailed("断开", now, worked);
        }
        broken = null;
        Run(beat, 60);
        Assert.Equal("send", Last("gap").GetProperty("kind").GetString());
    }

    [Fact]
    public void SendFailureRightAfterWakingIsStillSleep()
    {
        var beat = Start();
        Run(beat, 5);
        long before = now;
        now += 600_000;
        broken = "网卡还没好";
        for (int i = 0; i < 27; i++)
        {
            beat.Tick();
            beat.SendFailed("网卡还没好", now, before);
            now += 1000;
        }
        broken = null;
        Run(beat, 15);
        beat.SendFailed("网卡还没好", now - 15_000, before); // 恢复以后才读到的旧失败
        Run(beat, 60);
        Assert.Equal("sleep", Last("gap").GetProperty("kind").GetString());
    }

    [Fact]
    public void SlowDiskAtStartIsNotSleep()
    {
        var beat = new ServiceBeat(Demo, StatePath, raw =>
            sent.Add((0, 0, JsonDocument.Parse(ProtocolTests.Open(raw, Convert.FromBase64String(Demo.Key))[40..^16]).RootElement)),
            _ => now += 11_000, () => now);
        beat.Tick();
        Run(beat, 1);
        Assert.Equal(JsonValueKind.Null, Last("gap").ValueKind);
    }

    /// <summary>发送期间又退出一次，时钟读数相同也要再说一次</summary>
    [Fact]
    public void ExitDuringSendIsSentAgain()
    {
        ServiceBeat beat = null!;
        int count = 0;
        beat = new ServiceBeat(Demo, StatePath, _ => { if (++count == 2) beat.WorkerExited("exit", 2); }, _ => { }, () => now);
        beat.Tick();
        beat.WorkerExited("exit", 1);
        Run(beat, 10);
        Assert.Equal(2, count);
        Run(beat, 11);
        Assert.Equal(3, count);
    }

    [Fact]
    public void SendFailureAfterWakingIsKept()
    {
        var beat = Start();
        Run(beat, 5);
        now += 600_000;
        beat.Tick();
        Run(beat, 45);
        for (int i = 0; i < 5; i++)
        {
            beat.SendFailed("断开", now, now - 1000);
            Run(beat, 5);
        }
        Run(beat, 60);
        Assert.Equal("send", Last("gap").GetProperty("kind").GetString());
    }

    [Fact]
    public void OnlyLocalFailuresCountAsBlocked()
    {
        var sender = new Delivery(Demo with { Tags = [new("DEMO_A")] }, _ => throw new IOException("断开"), _ => { });
        sender.Post(V4.Table([new Tag("DEMO_A")]));
        sender.Step(0);
        Assert.Equal((1, "断开", 0), (sender.Blocked, sender.BlockedError, sender.SentBefore));
        Assert.True(sender.BlockedAt > 0);
        sender.Post(Enumerable.Repeat(V4.Pulse(0, new("da", "running", "", 1, 1, 1000, 0)), 17000));
        Assert.True(sender.Failures > 1);
        Assert.Equal(1, sender.Blocked);
    }
}
