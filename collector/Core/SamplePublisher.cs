using System.Text.Json;

namespace MicaCollector;

// 每路只有一个采集线程修改类型。周期心跳只读取已完整构造的点表快照。
public sealed class SamplePublisher
{
    sealed record Snapshot(string Protocol, string Address, string ProgId, Dictionary<string, byte> Kinds);
    readonly Source source;
    readonly string path;
    readonly Archive archive;
    readonly Delivery sender;
    readonly Action<string> error;
    readonly byte[] kinds;
    readonly Queue<long> recent = new();
    readonly HashSet<long> seen = new();
    Packet[] table = [];
    bool dirty;

    public SamplePublisher(Source source, string path, Archive archive, Delivery sender, Action<string> error)
    {
        this.source = source;
        this.path = path;
        this.archive = archive;
        this.sender = sender;
        this.error = error;
        // 旧配置中 1 也是尚未试读时的默认值。勾选过的开关量可以直接使用。
        kinds = source.Tags.Select(t => t.Kind == 2 ? (byte)2 : (byte)0).ToArray();
        try
        {
            if (File.Exists(path) && JsonSerializer.Deserialize<Snapshot>(File.ReadAllBytes(path)) is { } saved &&
                saved.Protocol == source.Protocol && saved.Address == source.Address && saved.ProgId == source.ProgId)
            {
                for (int i = 0; i < kinds.Length; i++)
                    if (saved.Kinds.TryGetValue(source.Tags[i].ItemID, out byte kind) && kind is 1 or 2)
                        kinds[i] = kind;
            }
        }
        catch (Exception e) { error("点类型缓存无法读取，将重新识别 " + e.Message); }
        if (kinds.All(k => k != 0)) table = BuildTable();
    }

    // 暂未识别的坏点保留原序号，等首次有效读取后再加入，不影响其他点。
    IEnumerable<int> Known => Enumerable.Range(0, kinds.Length).Where(i => kinds[i] != 0);
    Packet[] BuildTable() => V3.Table(Known.Select(i =>
        ((ushort)(i + 1), source.Tags[i] with { Kind = kinds[i] })));

    public void Pulse(Progress p, bool announce)
    {
        var current = Volatile.Read(ref table);
        if (announce) sender.Post(current);
        var status = new Heartbeat(source.Protocol, p.State, p.Error[..Math.Min(p.Error.Length, 120)],
            source.Tags.Length, p.Good, source.PeriodSeconds * 1000, archive.Oldest);
        sender.Post([V3.Pulse(current.FirstOrDefault()?.Version ?? 0, status)]);
    }

    public void Sample(long stamp, Reading[] values)
    {
        bool changed = false;
        for (int i = 0; i < values.Length; i++)
        {
            // 浮点非有限值仍能确认数字类型。文字使用数字点的空值表示。
            if (!values[i].Good && (kinds[i] != 0 || (values[i].Quality & 0xC0) != 0xC0 ||
                values[i].Value is not (string or float or double))) continue;
            byte kind = values[i].Value is bool ? (byte)2 : (byte)1;
            if (kinds[i] == kind) continue;
            kinds[i] = kind;
            changed = dirty = true;
        }
        if (dirty)
        {
            try
            {
                Settings.AtomicJson(path, new Snapshot(source.Protocol, source.Address, source.ProgId,
                    Known.ToDictionary(i => source.Tags[i].ItemID, i => kinds[i])));
                dirty = false;
            }
            catch (Exception e) { error("点类型缓存写入失败 " + e.Message); }
        }
        if (changed || table.Length == 0)
        {
            var next = BuildTable();
            if (next.Length == 0) return;
            Volatile.Write(ref table, next);
            sender.Post(next);
        }
        // 按采集顺序保留最近 3600 轮，回拨后仍允许采集此前未见过的时间。
        if (!seen.Add(stamp)) return;
        recent.Enqueue(stamp);
        if (recent.Count > 3600) seen.Remove(recent.Dequeue());
        var data = V3.Data(table[0].Version, stamp, Known.Select(i => ((ushort)(i + 1), values[i]))).ToArray();
        sender.Post(data);
        try { archive.Append(stamp, table, data); }
        catch (Exception e) { error("本机存档失败 " + e.Message); }
    }
}
