using System.Net;
using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;
using System.Net.Sockets;
using Opc.Ua;
using Opc.Ua.Configuration;
using Opc.Ua.Server;

namespace MicaCollector;

public sealed class UaTests
{
    // 只有测试进程运行模拟服务器，使用系统分配的本机空闲端口。
    sealed class DemoServer : StandardServer
    {
        protected override ServerProperties LoadServerProperties() => new()
        {
            ManufacturerName = "DEMO_", ProductName = "DEMO_Server",
            ProductUri = "urn:DEMO_Server", SoftwareVersion = "1.0", BuildNumber = "1",
            BuildDate = DateTime.UtcNow
        };
    }

    static async Task<DemoServer> Start(string dir, string url, CancellationToken token, bool anonymousOnly = false)
    {
        var telemetry = DefaultTelemetry.Create(_ => { });
        var config = new ApplicationConfiguration(telemetry)
        {
            ApplicationName = "DEMO_Server",
            ApplicationUri = $"urn:{Utils.GetHostName()}:DEMO_Server",
            ApplicationType = ApplicationType.Server,
            SecurityConfiguration = UaReader.Security(dir, "DEMO_Server"),
            TransportQuotas = new TransportQuotas { OperationTimeout = 5000 },
            ServerConfiguration = new ServerConfiguration
            {
                BaseAddresses = [url],
                SecurityPolicies = [new ServerSecurityPolicy
                {
                    SecurityMode = anonymousOnly ? MessageSecurityMode.None : MessageSecurityMode.SignAndEncrypt,
                    SecurityPolicyUri = anonymousOnly ? SecurityPolicies.None : SecurityPolicies.Basic256Sha256
                }],
                UserTokenPolicies = [new UserTokenPolicy(UserTokenType.Anonymous)]
            }
        };
        await config.ValidateAsync(ApplicationType.Server, token);
        var app = new ApplicationInstance(config, telemetry);
        Assert.True(await app.CheckApplicationInstanceCertificatesAsync(true, null, token));
        // 测试服务器只接受同一临时目录下由本次测试生成的客户端证书。
        config.CertificateValidator.CertificateValidation += (_, e) =>
            e.Accept = e.Error.StatusCode == StatusCodes.BadCertificateUntrusted &&
                Directory.EnumerateFiles(Path.Combine(dir, "..", "client", "own", "certs"), "*.der")
                    .Any(p => File.ReadAllBytes(p).SequenceEqual(e.Certificate.RawData));
        var server = new DemoServer();
        await app.StartAsync(server);
        return server;
    }

    [Fact]
    public void OnlyPinnedValidCertificateCanBypassHostName()
    {
        using var key = RSA.Create(2048);
        var request = new CertificateRequest("CN=DEMO_Server", key, HashAlgorithmName.SHA256, RSASignaturePadding.Pkcs1);
        var now = DateTimeOffset.UtcNow;
        using var cert = request.CreateSelfSigned(now.AddDays(-1), now.AddDays(1));
        string pin = UaReader.VerifyCertificate(cert, "", identity => identity.Subject.Contains("DEMO_Server"));
        Assert.Equal(pin, UaReader.VerifyCertificate(cert, pin, null));
        Assert.True(UaReader.CanAccept(StatusCodes.BadCertificateHostNameInvalid, cert, pin));
        Assert.False(UaReader.CanAccept(StatusCodes.BadCertificateHostNameInvalid, cert, new string('0', 64)));
        Assert.False(UaReader.CanAccept(StatusCodes.BadCertificateRevoked, cert, pin));
        using var expired = request.CreateSelfSigned(now.AddDays(-2), now.AddDays(-1));
        string oldPin = expired.GetCertHashString(HashAlgorithmName.SHA256);
        Assert.False(UaReader.CanAccept(StatusCodes.BadCertificateHostNameInvalid, expired, oldPin));
        var e = Assert.Throws<InvalidOperationException>(() => UaReader.VerifyCertificate(expired, oldPin, _ => true));
        Assert.Contains("已过期", e.Message);
    }

    static string LocalEndpoint()
    {
        using var probe = new TcpListener(IPAddress.Loopback, 0);
        probe.Start();
        return $"opc.tcp://localhost:{((IPEndPoint)probe.LocalEndpoint).Port}/DEMO_Server";
    }

    [Fact]
    public async Task AnonymousNoneRequiresExplicitSelectionAndRejectsCredentials()
    {
        using var limit = new CancellationTokenSource(TimeSpan.FromSeconds(40));
        var root = Directory.CreateTempSubdirectory();
        var token = limit.Token;
        var source = new Source { Code = 'B', Enabled = true, Address = LocalEndpoint(), Target = "192.0.2.1",
            Key = Convert.ToBase64String(RandomNumberGenerator.GetBytes(32)),
            Tags = [new(VariableIds.Server_ServiceLevel.ToString())] };
        Assert.Equal("SignAndEncrypt", source.SecurityMode);
        string client = Path.Combine(root.FullName, "client");
        using var server = await Start(Path.Combine(root.FullName, "server"), source.Address, token, true);
        try
        {
            await using (var secure = new UaReader(source, client))
                await Assert.ThrowsAsync<InvalidOperationException>(() => secure.ConnectAsync(token));
            source = source with { SecurityMode = "None", Policy = "None" };
            source.Validate();
            foreach (var unsafeSource in new[] { source with { User = "DEMO_User" }, source with { Password = "DEMO_Password" } })
            {
                Assert.Throws<ArgumentException>(unsafeSource.Validate);
                await using var bad = new UaReader(unsafeSource, client);
                await Assert.ThrowsAsync<ArgumentException>(() => bad.ConnectAsync(token));
            }
            await using var reader = new UaReader(source, client, _ => throw new Exception("匿名连接意外请求信任"));
            await reader.ConnectAsync(token);
            Assert.True((await reader.ReadAsync(source.Tags, token))[0].Good);
        }
        finally
        {
            await server.StopAsync(CancellationToken.None);
            root.Delete(true);
        }
    }

    [Fact]
    public async Task SecureBrowseReadBadPointAndReconnect()
    {
        using var limit = new CancellationTokenSource(TimeSpan.FromSeconds(70));
        var token = limit.Token;
        var root = Directory.CreateTempSubdirectory();
        string client = Path.Combine(root.FullName, "client");
        string serverPath = Path.Combine(root.FullName, "server");
        string url = LocalEndpoint();
        var source = new Source { Address = url.Replace("localhost", IPAddress.Loopback.ToString()), Code = 'A',
            Tags = [new(VariableIds.Server_ServiceLevel.ToString()), new("ns=1;s=DEMO_MISSING")] };
        var server = await Start(serverPath, url, token);
        try
        {
            await using (var denied = new UaReader(source, client))
                await Assert.ThrowsAsync<InvalidOperationException>(() => denied.ConnectAsync(token));
            await using (var reader = new UaReader(source, client, cert => cert.Subject.Contains("DEMO_Server")))
            {
                await reader.ConnectAsync(token);
                source = source with { TrustedSha256 = reader.Fingerprint };
                Assert.Contains(await reader.BrowseAsync(null, token), n => n.Id == ObjectIds.Server.ToString());
                var children = await reader.BrowseAsync(ObjectIds.Server.ToString(), token);
                Assert.Contains(children, n => n.Variable && n.Id == source.Tags[0].ItemID);
            }

            var first = new TaskCompletionSource<Reading[]>(TaskCreationOptions.RunContinuationsAsynchronously);
            var dropped = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            var recovered = new TaskCompletionSource<Reading[]>(TaskCreationOptions.RunContinuationsAsynchronously);
            var supervisor = new Supervisor(source, () => new UaReader(source, client), (_, data) =>
            {
                first.TrySetResult(data);
                if (dropped.Task.IsCompleted) recovered.TrySetResult(data);
            }, p =>
            {
                if (p.State != "error") return;
                if (first.Task.IsCompletedSuccessfully) dropped.TrySetResult();
                else first.TrySetException(new Exception(p.Error));
            });
            var run = supervisor.RunAsync(token);
            var data = await first.Task.WaitAsync(token);
            Assert.True(data[0].Good);
            Assert.False(data[1].Good);
            await server.StopAsync(token);
            server.Dispose();
            await dropped.Task.WaitAsync(token);
            server = await Start(serverPath, url, token);
            var again = await recovered.Task.WaitAsync(token);
            Assert.True(again[0].Good);
            Assert.Equal(0, again[1].Quality);
            await limit.CancelAsync();
            await run;
        }
        finally
        {
            await limit.CancelAsync();
            await server.StopAsync(CancellationToken.None);
            server.Dispose();
            root.Delete(true);
        }
    }
}
