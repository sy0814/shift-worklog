using System.Buffers.Binary;
using System.IO.Hashing;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace MicaCollector;

public record Tag(string ItemID, string Alias = "", string Unit = "", byte Kind = 1);
public record Reading(object? Value, ushort Quality, long? SourceMs = null)
{
    public static readonly Reading Bad = new(null, 0);
    public bool Good => (Quality & 0xC0) == 0xC0 && Value switch
    {
        bool or byte or sbyte or short or ushort or int or uint or long or ulong or decimal => true,
        float f => float.IsFinite(f),
        double d => double.IsFinite(d),
        _ => false
    };
}

// 只保留包体。每次真正发出前再填发送时间、标志并签名。
public record Packet(byte Type, uint Version, ushort Count, byte[] Body);
public record Heartbeat(string protocol, string state, string error, int points, int good,
    int period_ms, long spool_oldest, string app = "1.0.0");

public static class V3
{
    public const int MaxBody = 1200 - 40 - 16;
    public static byte[] Encode(Packet packet, char source, ushort flags, ulong session,
        ulong sequence, long sentMs, byte[] key)
    {
        if (source is < 'A' or > 'Z' || sequence == 0 || flags > 3 || key.Length != 32 || packet.Body.Length > MaxBody)
            throw new ArgumentException("来源、密钥或包长度错误");
        using var stream = new MemoryStream(1200);
        using var w = new BinaryWriter(stream);
        w.Write("MWC3"u8);
        w.Write(packet.Type);
        w.Write((byte)source);
        w.Write(flags);
        w.Write(session);
        w.Write(sequence);
        w.Write(sentMs);
        w.Write(packet.Version);
        w.Write(packet.Count);
        w.Write((ushort)0);
        w.Write(packet.Body);
        var mac = HMACSHA256.HashData(key, stream.GetBuffer().AsSpan(0, (int)stream.Length));
        w.Write(mac, 0, 16);
        return stream.ToArray();
    }

    static readonly JsonSerializerOptions HeartbeatJson = new()
    {
        Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping
    };

    public static Packet Pulse(uint version, Heartbeat status) =>
        new(3, version, 0, JsonSerializer.SerializeToUtf8Bytes(status, HeartbeatJson));

    public static IEnumerable<Packet> Data(uint version, long sampleMs, IEnumerable<(ushort Index, Reading Value)> rows)
    {
        foreach (var chunk in rows.Chunk((MaxBody - 8) / 20))
        {
            using var stream = new MemoryStream();
            using var w = new BinaryWriter(stream);
            w.Write(sampleMs);
            foreach (var (id, value) in chunk)
            {
                var kind = !value.Good ? 0 : value.Value is bool ? 2 : 1;
                w.Write(id);
                w.Write((byte)kind);
                w.Write((byte)0);
                w.Write(value.Quality);
                w.Write((ushort)0);
                // 用更宽的中间值避免相减溢出，按接收端的有符号 32 位范围截断。
                w.Write(value.SourceMs is long t
                    ? (int)Math.Clamp((decimal)t - sampleMs, int.MinValue, int.MaxValue)
                    : int.MinValue);
                w.Write(kind == 0 ? 0d : Convert.ToDouble(value.Value));
            }
            yield return new Packet(1, version, (ushort)chunk.Length, stream.ToArray());
        }
    }

    public static Packet[] Table(IEnumerable<Tag> tags) =>
        Table(tags.Select((tag, i) => ((ushort)(i + 1), tag)));

    public static Packet[] Table(IEnumerable<(ushort Index, Tag Tag)> tags)
    {
        var crc = new Crc32();
        var parts = new List<Packet>();
        using var stream = new MemoryStream();
        ushort count = 0;
        void Finish()
        {
            parts.Add(new Packet(2, 0, count, stream.ToArray()));
            count = 0;
            stream.SetLength(0);
        }
        foreach (var (index, tag) in tags.OrderBy(t => t.Index))
        {
            using var row = new MemoryStream();
            using var w = new BinaryWriter(row);
            w.Write(index);
            w.Write(tag.Kind);
            foreach (var s in new[] { tag.ItemID, tag.Alias, tag.Unit })
            {
                byte[] bytes = Encoding.UTF8.GetBytes(s);
                w.Write(checked((ushort)bytes.Length));
                w.Write(bytes);
            }
            if (row.Length + 4 > MaxBody) throw new ArgumentException("单个点的文字超过包长度限制");
            if (stream.Length + row.Length > MaxBody) Finish();
            if (count == 0) stream.Write(new byte[4]);
            count++;
            var entry = row.ToArray();
            crc.Append(entry);
            stream.Write(entry);
        }
        if (count != 0) Finish();
        var version = crc.GetCurrentHashAsUInt32();
        for (int i = 0; i < parts.Count; i++)
        {
            parts[i] = parts[i] with { Version = version };
            BinaryPrimitives.WriteUInt16LittleEndian(parts[i].Body, (ushort)(i + 1));
            BinaryPrimitives.WriteUInt16LittleEndian(parts[i].Body.AsSpan(2), (ushort)parts.Count);
        }
        return parts.ToArray();
    }
}
