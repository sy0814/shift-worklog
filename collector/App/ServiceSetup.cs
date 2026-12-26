using Microsoft.Win32;
using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Principal;
using System.ServiceProcess;

namespace MicaCollector;

internal static class ServiceSetup
{
    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr OpenSCManager(string? machine, string? database, uint access);
    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr CreateService(IntPtr manager, string name, string display, uint access, uint type,
        uint start, uint error, string path, string? group, IntPtr tag, string? dependencies, string account, string? password);
    [DllImport("advapi32.dll", SetLastError = true)]
    static extern bool DeleteService(IntPtr service);
    [DllImport("advapi32.dll")]
    static extern bool CloseServiceHandle(IntPtr handle);

    [StructLayout(LayoutKind.Sequential)]
    struct FailureActions
    {
        public uint ResetSeconds;
        public IntPtr RebootMessage, Command;
        public uint Count;
        public IntPtr Actions;
    }

    [DllImport("advapi32.dll", EntryPoint = "ChangeServiceConfig2W", SetLastError = true)]
    static extern bool SetRecovery(IntPtr service, uint level, ref FailureActions actions);
    [DllImport("advapi32.dll", EntryPoint = "ChangeServiceConfig2W", SetLastError = true)]
    static extern bool SetDelayedStart(IntPtr service, uint level, ref int enabled);

    static void ConfigureRecovery(IntPtr service)
    {
        // SC_ACTION 每项为两个 DWORD（动作 1 表示重启，延迟单位为毫秒）。
        // 一天无故障后计数清零，第三次及以后均等待一分钟。
        int[] actions = [1, 5000, 1, 30000, 1, 60000];
        var settings = new FailureActions
        {
            ResetSeconds = 86400, Count = 3, Actions = Marshal.AllocHGlobal(actions.Length * sizeof(int))
        };
        try
        {
            Marshal.Copy(actions, 0, settings.Actions, actions.Length);
            int delayed = 1;
            if (!SetRecovery(service, 2, ref settings) || !SetDelayedStart(service, 3, ref delayed))
                throw new Win32Exception();
        }
        finally { Marshal.FreeHGlobal(settings.Actions); }
    }

    static FileSystemAccessRule Grant(SecurityIdentifier sid, FileSystemRights rights) => new(
        sid, rights, InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit,
        PropagationFlags.None, AccessControlType.Allow);

    public static void PrepareDirectory()
    {
        using var identity = WindowsIdentity.GetCurrent();
        if (!new WindowsPrincipal(identity).IsInRole(WindowsBuiltInRole.Administrator))
            throw new InvalidOperationException("请右键选择“以管理员身份运行”，以管理服务和保护配置目录。");
        var dir = new DirectoryInfo(Settings.Root);
        if (dir.Exists)
        {
            if (dir.Attributes.HasFlag(FileAttributes.ReparsePoint) || !dir.GetAccessControl().AreAccessRulesProtected)
                throw new InvalidOperationException("配置目录权限不安全，请检查目录所有者和继承权限。");
            return;
        }
        var acl = new DirectorySecurity();
        acl.SetAccessRuleProtection(true, false);
        acl.AddAccessRule(Grant(new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid, null), FileSystemRights.FullControl));
        acl.AddAccessRule(Grant(new SecurityIdentifier(WellKnownSidType.LocalSystemSid, null), FileSystemRights.FullControl));
        dir.Create(acl);
    }

    public static void Install(string account, string password, string? executable = null)
    {
        bool useDefault = string.IsNullOrWhiteSpace(account);
        if (useDefault) account = @"NT AUTHORITY\NetworkService";
        var sid = useDefault ? new SecurityIdentifier(WellKnownSidType.NetworkServiceSid, null) :
            (SecurityIdentifier)new NTAccount(account.StartsWith(@".\") ? Environment.MachineName + account[1..] : account)
                .Translate(typeof(SecurityIdentifier));
        var manager = OpenSCManager(null, null, 3);
        if (manager == 0) throw new Win32Exception();
        try
        {
            // 直接调用服务管理器，密码不传给命令行，也不写配置文件。
            var service = CreateService(manager, Program.ServiceName, "MICA 只读采集服务", 0x10012, 0x10,
                2, 1, $"\"{executable ?? Environment.ProcessPath}\" --service", null, 0, null, account, useDefault ? null : password);
            if (service == 0) throw new Win32Exception();
            try
            {
                ConfigureRecovery(service);
                var dir = new DirectoryInfo(Settings.Root);
                var acl = dir.GetAccessControl();
                acl.AddAccessRule(Grant(sid, FileSystemRights.Modify));
                dir.SetAccessControl(acl);
            }
            catch { DeleteService(service); throw; }
            finally { CloseServiceHandle(service); }
        }
        finally { CloseServiceHandle(manager); }
    }

    public static void Control(string command)
    {
        using var service = new ServiceController(Program.ServiceName);
        if (command == "启动")
        {
            // 旧版本原地升级时，也为既有的自动启动服务应用恢复设置。
            if (service.StartType == ServiceStartMode.Automatic)
            {
                using var handle = service.ServiceHandle;
                ConfigureRecovery(handle.DangerousGetHandle());
            }
            service.Start();
            service.WaitForStatus(ServiceControllerStatus.Running, TimeSpan.FromSeconds(25));
            return;
        }
        if (service.Status != ServiceControllerStatus.Stopped)
        {
            service.Stop();
            service.WaitForStatus(ServiceControllerStatus.Stopped, TimeSpan.FromSeconds(25));
        }
        if (command != "卸载") return;
        string? account = Registry.GetValue(
            @$"HKEY_LOCAL_MACHINE\SYSTEM\CurrentControlSet\Services\{Program.ServiceName}", "ObjectName", null) as string;
        if (!DeleteService(service.ServiceHandle.DangerousGetHandle())) throw new Win32Exception();
        if (string.IsNullOrEmpty(account)) return;
        // 只撤销安装时授予本服务账户的修改权限，保留管理员设置的其他规则。
        try
        {
            var sid = (SecurityIdentifier)new NTAccount(account.StartsWith(@".\") ? Environment.MachineName + account[1..] : account)
                .Translate(typeof(SecurityIdentifier));
            var dir = new DirectoryInfo(Settings.Root);
            var acl = dir.GetAccessControl();
            acl.RemoveAccessRuleSpecific(Grant(sid, FileSystemRights.Modify));
            dir.SetAccessControl(acl);
        }
        catch (IdentityNotMappedException) { Program.Log("service", "账户无法解析，请检查旧账户的目录权限"); }
    }
}
