// Normalize Deskflow-owned V5 DIBs that Windows advertises but cannot decode.
// Work runs outside the keyboard-hook thread. Clipboard pixels are never logged.
using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Forms;

public sealed class ClipboardImage {
    public byte[] Dib,Png;
    public int Width,Height;
}

public static class ClipboardImageCodec {
    public static ClipboardImage Convert(byte[] source) {
        if(source==null || source.Length<40 || source.Length>64*1024*1024)return null;
        int header=BitConverter.ToInt32(source,0),width=BitConverter.ToInt32(source,4),signedHeight=BitConverter.ToInt32(source,8);
        long height=Math.Abs((long)signedHeight);
        if(width<=0 || height==0 || height>int.MaxValue || width>(64*1024*1024/4)/height)return null;
        long pixels=(long)width*height*4;
        if(header+pixels!=source.Length || BitConverter.ToInt16(source,12)!=1 || BitConverter.ToInt16(source,14)!=32)return null;
        bool legacy=header==40 && BitConverter.ToInt32(source,16)==0;
        bool v5=header==124 && source.Length>=124 && BitConverter.ToInt32(source,16)==3 &&
                BitConverter.ToUInt32(source,40)==0x00FF0000 && BitConverter.ToUInt32(source,44)==0x0000FF00 &&
                BitConverter.ToUInt32(source,48)==0x000000FF;
        if(!legacy && !v5)return null;
        var dib=new byte[40+(int)pixels];
        Buffer.BlockCopy(source,0,dib,0,40);
        Buffer.BlockCopy(source,header,dib,40,(int)pixels);
        BitConverter.GetBytes(40).CopyTo(dib,0);
        BitConverter.GetBytes(0).CopyTo(dib,16); // Canonical 32-bit BI_RGB.
        BitConverter.GetBytes((int)pixels).CopyTo(dib,20);
        BitConverter.GetBytes(0).CopyTo(dib,32);
        BitConverter.GetBytes(0).CopyTo(dib,36);
        bool opaque=legacy || BitConverter.ToUInt32(source,52)==0;
        if(!opaque) {
            opaque=true;
            for(int i=43;i<dib.Length;i+=4)if(dib[i]!=0){opaque=false;break;}
        }
        if(opaque)for(int i=43;i<dib.Length;i+=4)dib[i]=255;
        byte[] png;
        using(var bitmap=new Bitmap(width,(int)height,PixelFormat.Format32bppArgb)) {
            var bits=bitmap.LockBits(new Rectangle(0,0,width,(int)height),ImageLockMode.WriteOnly,PixelFormat.Format32bppArgb);
            try {
                int stride=width*4;
                for(int y=0;y<(int)height;y++) {
                    int row=signedHeight<0?y:(int)height-1-y;
                    Marshal.Copy(dib,40+row*stride,IntPtr.Add(bits.Scan0,y*bits.Stride),stride);
                }
            } finally {bitmap.UnlockBits(bits);}
            using(var stream=new MemoryStream()){bitmap.Save(stream,ImageFormat.Png);png=stream.ToArray();}
        }
        return new ClipboardImage {Dib=dib,Png=png,Width=width,Height=(int)height};
    }
}

public sealed class ClipboardImageRepair:NativeWindow,IDisposable {
    sealed class Snapshot {public byte[] Dib;public uint Sequence;}
    const uint DibFormat=8;
    readonly uint marker,png,normalized;
    readonly System.Threading.Timer timer;
    readonly IntPtr window;
    int busy,dirty,repairs,retries;
    volatile bool disposed;
    volatile string lastError="";
    int lastWidth,lastHeight,lastPngBytes;
    [DllImport("user32.dll",SetLastError=true)] static extern bool AddClipboardFormatListener(IntPtr window);
    [DllImport("user32.dll")] static extern bool RemoveClipboardFormatListener(IntPtr window);
    [DllImport("user32.dll",SetLastError=true)] static extern bool OpenClipboard(IntPtr window);
    [DllImport("user32.dll")] static extern bool CloseClipboard();
    [DllImport("user32.dll")] static extern bool EmptyClipboard();
    [DllImport("user32.dll")] static extern IntPtr GetClipboardData(uint format);
    [DllImport("user32.dll",SetLastError=true)] static extern IntPtr SetClipboardData(uint format,IntPtr data);
    [DllImport("user32.dll")] static extern bool IsClipboardFormatAvailable(uint format);
    [DllImport("user32.dll",CharSet=CharSet.Unicode)] static extern uint RegisterClipboardFormat(string name);
    [DllImport("user32.dll")] static extern uint GetClipboardSequenceNumber();
    [DllImport("user32.dll")] static extern IntPtr GetClipboardOwner();
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr window,out uint pid);
    [DllImport("kernel32.dll")] static extern UIntPtr GlobalSize(IntPtr handle);
    [DllImport("kernel32.dll")] static extern IntPtr GlobalLock(IntPtr handle);
    [DllImport("kernel32.dll")] static extern bool GlobalUnlock(IntPtr handle);
    [DllImport("kernel32.dll")] static extern IntPtr GlobalAlloc(uint flags,UIntPtr bytes);
    [DllImport("kernel32.dll")] static extern IntPtr GlobalFree(IntPtr handle);
    [DllImport("gdi32.dll")] static extern bool DeleteObject(IntPtr handle);

    public ClipboardImageRepair() {
        marker=RegisterClipboardFormat("Deskflow Ownership");png=RegisterClipboardFormat("PNG");
        normalized=RegisterClipboardFormat("GameDesk Normalized Image 1");
        CreateHandle(new CreateParams {Caption="GameDesk clipboard image repair",Parent=new IntPtr(-3)});
        window=Handle;
        timer=new System.Threading.Timer(Repair,null,Timeout.Infinite,Timeout.Infinite);
        if(!AddClipboardFormatListener(window))throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
        Schedule(); // Repair an already received screenshot too.
    }
    protected override void WndProc(ref Message message) {
        if(message.Msg==0x031D && timer!=null)Schedule();
        base.WndProc(ref message);
    }
    void Wake(){if(!disposed)try{timer.Change(150,Timeout.Infinite);}catch(ObjectDisposedException){}}
    void Schedule(){if(!disposed){Interlocked.Exchange(ref dirty,1);Wake();}}
    bool DeskflowOwnsImage() {
        if(!IsClipboardFormatAvailable(marker) || !IsClipboardFormatAvailable(DibFormat) || IsClipboardFormatAvailable(normalized))return false;
        if(IsClipboardFormatAvailable(png))return true; // Upgrade a previously normalized screenshot once.
        uint pid;GetWindowThreadProcessId(GetClipboardOwner(),out pid);
        try {using(var process=Process.GetProcessById((int)pid))return process.ProcessName.Equals("deskflow-core",StringComparison.OrdinalIgnoreCase);}catch{return false;}
    }
    Snapshot Read() {
        if(!DeskflowOwnsImage() || !OpenClipboard(window))return null;
        try {
            if(!DeskflowOwnsImage())return null;
            IntPtr handle=GetClipboardData(DibFormat);
            ulong size=GlobalSize(handle).ToUInt64();
            if(size<40 || size>64*1024*1024)return null;
            IntPtr memory=GlobalLock(handle);if(memory==IntPtr.Zero)return null;
            try {
                if(Marshal.ReadInt32(memory)!=124 && Marshal.ReadInt32(memory)!=40)return null;
                var data=new byte[(int)size];Marshal.Copy(memory,data,0,data.Length);
                return new Snapshot {Dib=data,Sequence=GetClipboardSequenceNumber()};
            } finally {GlobalUnlock(handle);}
        } finally {CloseClipboard();}
    }
    static IntPtr Allocate(byte[] data) {
        IntPtr handle=GlobalAlloc(2,new UIntPtr((uint)data.Length));
        if(handle==IntPtr.Zero)throw new OutOfMemoryException();
        IntPtr memory=GlobalLock(handle);
        if(memory==IntPtr.Zero){GlobalFree(handle);throw new InvalidOperationException("Clipboard allocation cannot be locked");}
        try {Marshal.Copy(data,0,memory,data.Length);}finally{GlobalUnlock(handle);}
        return handle;
    }
    bool Publish(Snapshot source,ClipboardImage image) {
        IntPtr dib=IntPtr.Zero,encoded=IntPtr.Zero,owned=IntPtr.Zero,stamp=IntPtr.Zero,bitmap=IntPtr.Zero;
        try {
            // Allocate before opening/emptying so allocation errors leave the original intact.
            dib=Allocate(image.Dib);encoded=Allocate(image.Png);owned=Allocate(new byte[]{0});stamp=Allocate(new byte[]{1});
            using(var stream=new MemoryStream(image.Png))using(var pixels=new Bitmap(stream))bitmap=pixels.GetHbitmap();
            if(disposed || !OpenClipboard(window))return false;
            try {
                // A newer user copy must never be overwritten by a finished conversion.
                if(GetClipboardSequenceNumber()!=source.Sequence || !DeskflowOwnsImage())return false;
                if(!EmptyClipboard())throw new InvalidOperationException("Clipboard cannot be emptied");
                if(SetClipboardData(DibFormat,dib)==IntPtr.Zero)throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
                dib=IntPtr.Zero;
                if(SetClipboardData(2,bitmap)==IntPtr.Zero)throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
                bitmap=IntPtr.Zero;
                if(SetClipboardData(png,encoded)==IntPtr.Zero)throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
                encoded=IntPtr.Zero;
                // Preserve Deskflow's ownership marker to avoid syncing our own normalization back.
                if(SetClipboardData(marker,owned)==IntPtr.Zero)throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
                owned=IntPtr.Zero;
                if(SetClipboardData(normalized,stamp)==IntPtr.Zero)throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
                stamp=IntPtr.Zero;return true;
            } finally {CloseClipboard();}
        } finally {
            if(dib!=IntPtr.Zero)GlobalFree(dib);
            if(encoded!=IntPtr.Zero)GlobalFree(encoded);
            if(owned!=IntPtr.Zero)GlobalFree(owned);
            if(stamp!=IntPtr.Zero)GlobalFree(stamp);
            if(bitmap!=IntPtr.Zero)DeleteObject(bitmap);
        }
    }
    void Repair(object unused) {
        if(disposed || Interlocked.CompareExchange(ref busy,1,0)!=0)return;
        Interlocked.Exchange(ref dirty,0);
        try {
            var source=Read();if(source==null)return;
            var image=ClipboardImageCodec.Convert(source.Dib);if(image==null)return;
            if(Publish(source,image)) {
                lastWidth=image.Width;lastHeight=image.Height;lastPngBytes=image.Png.Length;
                retries=0;lastError="";Interlocked.Increment(ref repairs);
            } else if(!disposed && ++retries<4)Interlocked.Exchange(ref dirty,1);
        } catch(Exception e){lastError=e.Message;}
        finally {
            Interlocked.Exchange(ref busy,0);
            if(!disposed && Interlocked.CompareExchange(ref dirty,0,0)!=0)Wake();
        }
    }
    public string Status(){return String.Format("{{\"repairs\":{0},\"width\":{1},\"height\":{2},\"png_bytes\":{3},\"error\":\"{4}\"}}",repairs,lastWidth,lastHeight,lastPngBytes,lastError.Replace("\\","\\\\").Replace("\"","\\\"").Replace("\r"," ").Replace("\n"," "));}
    public void Dispose(){disposed=true;timer.Dispose();RemoveClipboardFormatListener(window);DestroyHandle();}
}
