using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using Microsoft.VisualBasic.FileIO;

namespace MicaCollector;

public sealed record Source
{
    public char Code { get; init; }
    public bool Enabled { get; init; }
    public string Protocol { get; init; } = "ua";
    public string Address { get; init; } = "";
    public string ProgId { get; init; } = "OPCServer.WinCC";
    public string Policy { get; init; } = "Basic256Sha256";
    public string SecurityMode { get; init; } = "SignAndEncrypt";
    public string TrustedSha256 { get; init; } = "";
    public string User { get; init; } = "";
    public string PasswordEncrypted { get; init; } = "";
    [JsonIgnore] public string Password { get; init; } = "";
    public string Target { get; init; } = "";
    public int Port { get; init; } = 5100;
    public string KeyEncrypted { get; init; } = "";
    [JsonIgnore] public string Key { get; init; } = "";
    public int PeriodSeconds { get; init; } = 1;
    public int[] RepeatSeconds { get; init; } = [2, 60, 900];
    public int ArchiveDays { get; init; } = 7;
    public long ArchiveBytes { get; init; } = 16L << 30;
    public Tag[] Tags { get; init; } = [];

    public void ValidateUaMode()
    {
        if (SecurityMode is not ("Sign" or "SignAndEncrypt" or "None"))
            throw new ArgumentException("UA 安全模式无效");
        if (SecurityMode == "None" && (User.Length > 0 || Password.Length > 0))
            throw new ArgumentException("None 不加密、不验证身份，只允许匿名连接，不能填写用户名或密码");
    }

    public void Validate()
    {
        if (Code is < 'A' or > 'Z' || Protocol is not ("da" or "ua") || PeriodSeconds is not (1 or 2 or 5 or 10))
            throw new ArgumentException("来源、协议或采集周期无效");
        if (ArchiveDays is < 1 or > 3650 || ArchiveBytes < 1024 * 1024 ||
            RepeatSeconds.Length > 3 || RepeatSeconds.Any(t => t is < 1 or > 3600) ||
            !RepeatSeconds.SequenceEqual(RepeatSeconds.Distinct().Order()))
            throw new ArgumentException("请检查存档天数、容量和重发间隔");
        PointFile.Validate(Tags);
        if (Protocol == "ua" && Address.Contains('@'))
            throw new ArgumentException("UA 地址中不得包含用户名或密码，请使用单独的输入框");
        if (Protocol == "ua") ValidateUaMode();
        if (!Enabled) return;
        if (string.IsNullOrWhiteSpace(Address) || Tags.Length == 0)
            throw new ArgumentException("启用来源前请填写地址和点表");
        if (!IPAddress.TryParse(Target, out _) || Port is < 1 or > 65535)
            throw new ArgumentException("目标 IP 或端口无效");
        if (!Convert.TryFromBase64String(Key, new byte[32], out int n) || n != 32)
            throw new ArgumentException("密钥必须是 32 字节的 Base64 文本");
        if (Protocol == "ua" && SecurityMode != "None" && TrustedSha256.Length != 64)
            throw new ArgumentException("请先测试连接并核对服务器证书");
    }
}

public interface ISecrets
{
    string Seal(string value);
    string Open(string value);
}

public sealed class MachineSecrets : ISecrets
{
    public string Seal(string value) => OperatingSystem.IsWindows()
        ? Convert.ToBase64String(ProtectedData.Protect(Encoding.UTF8.GetBytes(value), null, DataProtectionScope.LocalMachine))
        : throw new PlatformNotSupportedException();
    public string Open(string value) => OperatingSystem.IsWindows()
        ? Encoding.UTF8.GetString(ProtectedData.Unprotect(Convert.FromBase64String(value), null, DataProtectionScope.LocalMachine))
        : throw new PlatformNotSupportedException();
}

public sealed class Settings(string path, ISecrets secrets)
{
    public static readonly string Root = Path.Combine(Environment.GetFolderPath(
        Environment.SpecialFolder.CommonApplicationData), "MicaCollector");

    Source[] Read()
    {
        if (!File.Exists(path)) return [new() { Code = 'A' }, new() { Code = 'B' }];
        using var file = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read | FileShare.Delete);
        return JsonSerializer.Deserialize<Source[]>(file) ?? throw new InvalidDataException("配置内容为空");
    }

    // 服务只枚举已启用的代码，子进程仅解密自己的凭据。
    public char[] EnabledCodes() => Read().Where(s => s.Enabled && s.Code is >= 'A' and <= 'Z')
        .Select(s => s.Code).Distinct().ToArray();

    public Source[] Load(char? code = null)
    {
        return Read().Where(s => code == null || s.Code == code).Select(s => s with
        {
            Key = s.KeyEncrypted == "" ? "" : secrets.Open(s.KeyEncrypted),
            Password = s.PasswordEncrypted == "" ? "" : secrets.Open(s.PasswordEncrypted)
        }).ToArray();
    }

    public void Save(Source[] sources)
    {
        foreach (var s in sources) s.Validate();
        if (sources.DistinctBy(s => s.Code).Count() != sources.Length)
            throw new ArgumentException("来源代码重复");
        var encrypted = sources.Select(s => s with
        {
            KeyEncrypted = s.Key == "" ? "" : secrets.Seal(s.Key),
            PasswordEncrypted = s.Password == "" ? "" : secrets.Seal(s.Password)
        });
        AtomicJson(path, encrypted);
    }

    public static void AtomicJson<T>(string path, T data)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(path))!);
        string tmp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            using (var file = File.Create(tmp))
            {
                JsonSerializer.Serialize(file, data, new JsonSerializerOptions { WriteIndented = true });
                file.Flush(true);
            }
            File.Move(tmp, path, true);
        }
        finally { File.Delete(tmp); }
    }
}

public static class PointFile
{
    const string Prefix = "=+-@'";
    public static void Validate(Tag[] tags)
    {
        if (tags.Length > 1000 || tags.DistinctBy(t => t.ItemID).Count() != tags.Length)
            throw new ArgumentException("每路最多 1000 点，ItemID 不得重复");
        foreach (var t in tags)
            if (string.IsNullOrWhiteSpace(t.ItemID) || t.Kind is not (1 or 2) ||
                (t.ItemID + t.Alias + t.Unit).Any(char.IsControl))
                throw new ArgumentException("位号为空、类型错误或含控制字符");
        V4.Table(tags);
    }

    public static Tag[] Load(string path)
    {
        if (new FileInfo(path).Length > 2097152) throw new ArgumentException("CSV 文件超过 2 MB");
        using var parser = new TextFieldParser(path, new UTF8Encoding(false, true));
        parser.SetDelimiters(",");
        var tags = new List<Tag>();
        while (!parser.EndOfData)
        {
            var fields = parser.ReadFields()!;
            if (tags.Count == 0 && fields[0].Equals("ItemID", StringComparison.OrdinalIgnoreCase)) continue;
            if (fields.Length > 3) throw new FormatException("列顺序应为 ItemID、别名、单位");
            string Field(int i)
            {
                var s = fields.ElementAtOrDefault(i)?.Trim() ?? "";
                return s.Length > 1 && s[0] == '\'' && Prefix.Contains(s[1]) ? s[1..] : s;
            }
            tags.Add(new Tag(Field(0), Field(1), Field(2)));
        }
        Validate(tags.ToArray());
        return tags.ToArray();
    }

    public static void Save(string path, Tag[] tags)
    {
        Validate(tags);
        static string Quote(string s)
        {
            if (s.Length > 0 && Prefix.Contains(s[0])) s = "'" + s;
            return "\"" + s.Replace("\"", "\"\"") + "\"";
        }
        File.WriteAllLines(path, tags.Select(t => $"{Quote(t.ItemID)},{Quote(t.Alias)},{Quote(t.Unit)}")
            .Prepend("ItemID,Alias,Unit"), new UTF8Encoding(true));
    }
}
