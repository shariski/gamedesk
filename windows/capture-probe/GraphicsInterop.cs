using System.Runtime.InteropServices;
using Vortice.Direct3D11;
using Vortice.DXGI;
using Windows.Graphics.Capture;
using Windows.Graphics.DirectX.Direct3D11;
using WinRT;

namespace GameDesk.CaptureProbe;

internal static class GraphicsInterop
{
    private static readonly Guid CaptureItemId = new("79C3F95B-31F7-4EC2-A464-632EF5D30760");
    private static readonly Guid Texture2DId = new("6F15AAF2-D208-4E89-9AB4-489535D34F9C");

    public static GraphicsCaptureItem ItemForWindow(nint window)
    {
        var interop = GraphicsCaptureItem.As<ICaptureItemInterop>();
        Marshal.ThrowExceptionForHR(interop.CreateForWindow(window, CaptureItemId, out var abi));
        try { return GraphicsCaptureItem.FromAbi(abi); }
        finally { Marshal.Release(abi); }
    }

    public static IDirect3DDevice WrapDevice(ID3D11Device device)
    {
        using var dxgi = device.QueryInterface<IDXGIDevice>();
        Marshal.ThrowExceptionForHR(CreateDirect3D11DeviceFromDXGIDevice(dxgi.NativePointer, out var abi));
        try { return MarshalInterface<IDirect3DDevice>.FromAbi(abi); }
        finally { Marshal.Release(abi); }
    }

    public static IDirect3DSurface WrapSurface(ID3D11Texture2D texture)
    {
        using var dxgi = texture.QueryInterface<IDXGISurface>();
        Marshal.ThrowExceptionForHR(CreateDirect3D11SurfaceFromDXGISurface(dxgi.NativePointer, out var abi));
        try { return MarshalInterface<IDirect3DSurface>.FromAbi(abi); }
        finally { Marshal.Release(abi); }
    }

    public static ID3D11Texture2D GetTexture(IDirect3DSurface surface)
    {
        var access = surface.As<IDxgiAccess>();
        Marshal.ThrowExceptionForHR(access.GetInterface(Texture2DId, out var pointer));
        return new ID3D11Texture2D(pointer);
    }

    [ComImport]
    [Guid("3628E81B-3CAC-4C60-B7F4-23CE0E0C3356")]
    [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface ICaptureItemInterop
    {
        [PreserveSig] int CreateForWindow(nint window, in Guid iid, out nint item);
    }

    [ComImport]
    [Guid("A9B3D012-3DF2-4EE3-B8D1-8695F457D3C1")]
    [InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IDxgiAccess
    {
        [PreserveSig] int GetInterface(in Guid iid, out nint value);
    }

    [DllImport("d3d11.dll")]
    private static extern int CreateDirect3D11DeviceFromDXGIDevice(nint dxgi, out nint device);

    [DllImport("d3d11.dll")]
    private static extern int CreateDirect3D11SurfaceFromDXGISurface(nint dxgi, out nint surface);
}
