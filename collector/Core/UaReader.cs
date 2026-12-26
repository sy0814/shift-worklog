using Opc.Ua;
using Opc.Ua.Client;
using Opc.Ua.Configuration;
using System.Security.Cryptography;
using System.Text;
using System.Security.Cryptography.X509Certificates;

namespace MicaCollector;

public sealed record ServerIdentity(string Subject, string Issuer, DateTime Expires, string Sha256);

public sealed class UaReader(Source source, string pki, Func<ServerIdentity, bool>? confirm = null) : IReader
{
    static readonly ITelemetryContext Telemetry = DefaultTelemetry.Create(_ => { });
    ISession? session;
    public string Fingerprint { get; private set; } = "";

    public static SecurityConfiguration Security(string path, string name) => new()
    {
        ApplicationCertificates = [new CertificateIdentifier
        {
            StoreType = "Directory", StorePath = Path.Combine(path, "own"),
            SubjectName = $"CN={name}, DC=localhost",
            CertificateType = ObjectTypeIds.RsaSha256ApplicationCertificateType
        }],
        TrustedPeerCertificates = new CertificateTrustList { StoreType = "Directory", StorePath = Path.Combine(path, "trusted") },
        TrustedIssuerCertificates = new CertificateTrustList { StoreType = "Directory", StorePath = Path.Combine(path, "issuers") },
        RejectedCertificateStore = new CertificateStoreIdentifier { StoreType = "Directory", StorePath = Path.Combine(path, "rejected") },
        AutoAcceptUntrustedCertificates = false,
        AddAppCertToTrustedStore = false,
        RejectSHA1SignedCertificates = true,
        MinimumCertificateKeySize = 2048
    };

    public async Task ConnectAsync(CancellationToken token)
    {
        var uri = new Uri(source.Address);
        if (uri.Scheme != "opc.tcp" || uri.UserInfo.Length != 0)
            throw new ArgumentException("请填写 opc.tcp:// 开头且不含账号的地址");
        source.ValidateUaMode();
        var mode = Enum.Parse<MessageSecurityMode>(source.SecurityMode);
        var policy = mode == MessageSecurityMode.None ? SecurityPolicies.None : SecurityPolicies.GetUri(source.Policy);
        if (string.IsNullOrEmpty(policy) || (mode != MessageSecurityMode.None && policy == SecurityPolicies.None))
            throw new ArgumentException("请选择有效的 UA 签名策略");
        var name = "MicaCollector-" + source.Code;
        var config = new ApplicationConfiguration(Telemetry)
        {
            ApplicationName = name,
            ApplicationUri = $"urn:{Utils.GetHostName()}:{name}",
            ApplicationType = ApplicationType.Client,
            SecurityConfiguration = Security(pki, name),
            TransportQuotas = new TransportQuotas { OperationTimeout = 10000 },
            ClientConfiguration = new ClientConfiguration { DefaultSessionTimeout = 30000 }
        };
        await config.ValidateAsync(ApplicationType.Client, token);
        var app = new ApplicationInstance(config, Telemetry);
        if (!await app.CheckApplicationInstanceCertificatesAsync(true, null, token))
            throw new InvalidOperationException("无法生成或加载 UA 客户端证书");

        using var discovery = await DiscoveryClient.CreateAsync(config, uri, DiagnosticsMasks.None, token);
        var endpoints = await discovery.GetEndpointsAsync(null, token);
        var endpoint = endpoints.FirstOrDefault(e => e.SecurityPolicyUri == policy &&
            e.SecurityMode == mode && e.EndpointUrl.StartsWith("opc.tcp://", StringComparison.OrdinalIgnoreCase))
            ?? throw new InvalidOperationException("服务器没有所选 UA 安全策略的端点");
        if (mode != MessageSecurityMode.None)
        {
            var cert = Utils.ParseCertificateChainBlob(endpoint.ServerCertificate, Telemetry, false)[0];
            Fingerprint = VerifyCertificate(cert, source.TrustedSha256, confirm);
            string pin = Fingerprint;
            config.CertificateValidator.CertificateValidation += (_, e) =>
            {
                e.Accept = CanAccept(e.Error.StatusCode, e.Certificate, pin);
            };
        }
        endpoint.EndpointUrl = uri.AbsoluteUri;
        var selected = new ConfiguredEndpoint(null, endpoint, EndpointConfiguration.Create(config));
        var user = string.IsNullOrEmpty(source.User) ? new UserIdentity() :
            new UserIdentity(source.User, Encoding.UTF8.GetBytes(source.Password));
        // 签名端点已逐字节核对证书指纹，禁止重新发现或自动降级。
        // 以固定证书确认身份，允许 IP 地址与证书中的 DNS 名不一致。
        try
        {
            session = await new DefaultSessionFactory(Telemetry).CreateAsync(config, selected,
                false, false, name, 30000, user, null, token);
        }
        catch (ServiceResultException e) when (e.StatusCode == StatusCodes.BadCertificateTimeInvalid ||
                                              e.StatusCode == StatusCodes.BadCertificateIssuerTimeInvalid)
        {
            throw new InvalidOperationException("UA 证书或签发者证书已过期或尚未生效，请检查系统时间并联系管理员换证。", e);
        }
    }

    internal static string VerifyCertificate(X509Certificate2 cert, string trusted, Func<ServerIdentity, bool>? confirm)
    {
        if (DateTime.UtcNow > cert.NotAfter.ToUniversalTime())
            throw new InvalidOperationException($"UA 服务器证书已过期（{cert.NotAfter:g}），请检查系统时间并联系管理员换证。");
        if (DateTime.UtcNow < cert.NotBefore.ToUniversalTime())
            throw new InvalidOperationException($"UA 服务器证书尚未生效（{cert.NotBefore:g}），请检查系统时间。");
        var identity = new ServerIdentity(cert.Subject, cert.Issuer, cert.NotAfter,
            cert.GetCertHashString(HashAlgorithmName.SHA256));
        if (!string.Equals(trusted, identity.Sha256, StringComparison.OrdinalIgnoreCase) && confirm?.Invoke(identity) != true)
            throw new InvalidOperationException("服务器证书未经确认或已更换，请在配置界面核对 SHA-256 指纹");
        return identity.Sha256;
    }

    internal static bool CanAccept(StatusCode status, X509Certificate2 cert, string pin)
    {
        return (status == StatusCodes.BadCertificateUntrusted || status == StatusCodes.BadCertificateHostNameInvalid) &&
            cert.GetCertHashString(HashAlgorithmName.SHA256) == pin &&
            DateTime.UtcNow >= cert.NotBefore.ToUniversalTime() && DateTime.UtcNow <= cert.NotAfter.ToUniversalTime();
    }

    public async Task<List<BrowseItem>> BrowseAsync(string? parent, CancellationToken token)
    {
        var request = new BrowseDescription
        {
            NodeId = parent == null ? ObjectIds.ObjectsFolder : NodeId.Parse(parent),
            BrowseDirection = BrowseDirection.Forward,
            ReferenceTypeId = ReferenceTypeIds.HierarchicalReferences,
            IncludeSubtypes = true, ResultMask = (uint)BrowseResultMask.All
        };
        var result = (await session!.BrowseAsync(null, null, 0, [request], token)).Results[0];
        var children = new List<BrowseItem>();
        while (true)
        {
            if (StatusCode.IsBad(result.StatusCode)) throw new ServiceResultException(result.StatusCode);
            foreach (var r in result.References)
            {
                if (r.NodeId.ServerIndex != 0 || r.NodeClass is not (NodeClass.Object or NodeClass.Variable)) continue;
                var id = ExpandedNodeId.ToNodeId(r.NodeId, session.NamespaceUris);
                if (id != null) children.Add(new(id.ToString(), r.DisplayName.Text, r.NodeClass == NodeClass.Variable));
            }
            if (result.ContinuationPoint is not { Length: > 0 }) return children;
            result = (await session.BrowseNextAsync(null, false, [result.ContinuationPoint], token)).Results[0];
        }
    }

    public async Task<Reading[]> ReadAsync(Tag[] tags, CancellationToken token)
    {
        var readings = Enumerable.Repeat(Reading.Bad, tags.Length).ToArray();
        // 每轮重新尝试坏点，某个无效 NodeId 不阻塞同组的其它点。
        foreach (var block in Enumerable.Range(0, tags.Length).Chunk(100))
        {
            var ids = new ReadValueIdCollection();
            var rows = new List<int>();
            foreach (int i in block)
            {
                NodeId id;
                try { id = NodeId.Parse(tags[i].ItemID); }
                catch (Exception e) when (e is ServiceResultException or FormatException or ArgumentException) { continue; }
                ids.Add(new ReadValueId { NodeId = id, AttributeId = Attributes.Value });
                rows.Add(i);
            }
            if (ids.Count == 0) continue;
            var response = await session!.ReadAsync(null, 0, TimestampsToReturn.Source, ids, token);
            ClientBase.ValidateResponse(response.Results, ids);
            for (int i = 0; i < rows.Count; i++)
            {
                var value = response.Results[i];
                ushort quality = StatusCode.IsGood(value.StatusCode) ? (ushort)0xC0 :
                    StatusCode.IsUncertain(value.StatusCode) ? (ushort)0x40 : (ushort)0;
                readings[rows[i]] = new Reading(value.Value, quality, value.SourceTimestamp == DateTime.MinValue
                    ? null : new DateTimeOffset(DateTime.SpecifyKind(value.SourceTimestamp, DateTimeKind.Utc)).ToUnixTimeMilliseconds());
            }
        }
        return readings;
    }

    public async ValueTask DisposeAsync()
    {
        if (session == null) return;
        try { await session.CloseAsync(2000, true, CancellationToken.None); }
        finally { session.Dispose(); }
    }
}
