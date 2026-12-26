using System.Runtime.InteropServices;

namespace MicaCollector;

// Windows x64 默认按 8 字节对齐。VARIANT 的头为四个 WORD，联合体最大成员
// BRECORD 含两个指针，因此为 8 + 2 × 8 = 24 字节。
[StructLayout(LayoutKind.Sequential)]
internal struct NativeVariant
{
    public ushort Type, Reserved1, Reserved2, Reserved3;
    public IntPtr Payload, RecordInfo;
}

// OPCHANDLE 4 + FILETIME 两个 DWORD 8 + 质量和保留各 2 = 16，再加 VARIANT 24 = 40。
// FILETIME 按两个 DWORD 声明，以免 long 的 8 字节对齐把时间戳推至偏移 8。
[StructLayout(LayoutKind.Sequential)]
internal struct ItemState
{
    public int Client;
    public uint LowTime, HighTime;
    public ushort Quality, Reserved;
    public NativeVariant Value;
}

// 句柄 4 + 类型及保留 2 + 2 + 权限 4 + 长度 4 = 16，随后是 8 字节的指针。
[StructLayout(LayoutKind.Sequential)]
internal struct ItemResult
{
    public int Handle;
    public ushort Type, Reserved;
    public uint Rights, BlobSize;
    public IntPtr Blob;
}

internal static class DaLayout
{
    public static void AssertX64()
    {
        if (IntPtr.Size != 8 || Marshal.SizeOf<NativeVariant>() != 24 ||
            Marshal.SizeOf<ItemState>() != 40 || Marshal.OffsetOf<ItemState>("Value") != 16 ||
            Marshal.OffsetOf<ItemState>("LowTime") != 4 || Marshal.OffsetOf<ItemState>("Quality") != 12 ||
            Marshal.SizeOf<ItemResult>() != 24 || Marshal.OffsetOf<ItemResult>("Blob") != 16)
            throw new PlatformNotSupportedException("OPC DA 结构布局不符合 Windows x64 要求");
    }
}
