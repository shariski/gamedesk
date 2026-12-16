// WASAPI loopback: system playback only. No microphone and no audio driver changes.
using System;
using System.Diagnostics;
using System.IO;
using System.IO.Pipes;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Security.AccessControl;
using System.Security.Principal;

namespace GameDesk {
    public sealed class LoopbackAudio : IDisposable {
        const int Rate = 48000;
        const int Align = 4; // stereo, signed 16-bit PCM
        volatile bool stopping;
        Thread thread;
        NamedPipeServerStream pipe;
        public string Error { get; private set; }

        public void Start(string pipeName) {
            thread = new Thread(() => Capture(pipeName));
            thread.IsBackground = true;
            thread.SetApartmentState(ApartmentState.MTA);
            thread.Start();
        }
        static void Check(int result) { Marshal.ThrowExceptionForHR(result); }
        static long Clock() {
            return (long)(Stopwatch.GetTimestamp() * (10000000.0 / Stopwatch.Frequency));
        }
        void Capture(string name) {
            IAudioClient client = null;
            IAudioCaptureClient capture = null;
            IMMDevice device = null;
            IMMDeviceEnumerator enumerator = null;
            try {
                enumerator = (IMMDeviceEnumerator)new MMDeviceEnumerator();
                Check(enumerator.GetDefaultAudioEndpoint(0, 1, out device)); // render, multimedia
                Guid iid = typeof(IAudioClient).GUID;
                object service;
                Check(device.Activate(ref iid, 23, IntPtr.Zero, out service));
                client = (IAudioClient)service;
                WaveFormat format = new WaveFormat {
                    tag = 1, channels = 2, rate = Rate, bytesPerSecond = Rate * Align,
                    blockAlign = Align, bits = 16, extra = 0
                };
                // Shared loopback with the Windows audio engine's format conversion.
                Check(client.Initialize(0, 0x88020000, 1000000, 0, ref format, IntPtr.Zero));
                iid = typeof(IAudioCaptureClient).GUID;
                Check(client.GetService(ref iid, out service));
                capture = (IAudioCaptureClient)service;
                PipeSecurity security = new PipeSecurity();
                security.SetAccessRuleProtection(true, false);
                security.AddAccessRule(new PipeAccessRule(WindowsIdentity.GetCurrent().User,
                    PipeAccessRights.FullControl, AccessControlType.Allow));
                pipe = new NamedPipeServerStream(name, PipeDirection.Out, 1,
                    PipeTransmissionMode.Byte, PipeOptions.Asynchronous, 0, 65536, security);
                IAsyncResult pending = pipe.BeginWaitForConnection(null, null);
                while (!stopping && !pending.AsyncWaitHandle.WaitOne(100)) { }
                if (stopping) return;
                pipe.EndWaitForConnection(pending);
                BinaryWriter writer = new BinaryWriter(pipe, Encoding.ASCII, true);
                writer.Write(Encoding.ASCII.GetBytes("RIFF")); writer.Write(uint.MaxValue);
                writer.Write(Encoding.ASCII.GetBytes("WAVEfmt ")); writer.Write(16);
                writer.Write((short)1); writer.Write((short)2); writer.Write(Rate);
                writer.Write(Rate * Align); writer.Write((short)Align); writer.Write((short)16);
                writer.Write(Encoding.ASCII.GetBytes("data")); writer.Write(uint.MaxValue);
                writer.Flush();
                long origin = Clock();
                long written = 0;
                byte[] buffer = new byte[192000];
                byte[] silence = new byte[19200];
                Check(client.Start());
                while (!stopping) {
                    uint packets;
                    Check(capture.GetNextPacketSize(out packets));
                    while (packets != 0 && !stopping) {
                        IntPtr data; uint frames, flags; ulong position, timestamp;
                        Check(capture.GetBuffer(out data, out frames, out flags, out position, out timestamp));
                        try {
                            long at = ((flags & 4) == 0 && timestamp != 0)
                                ? Math.Max(0, (long)((timestamp - (double)origin) * Rate / 10000000.0))
                                : written;
                            WriteSilence(pipe, silence, ref written, at);
                            int skip = (int)Math.Min(frames, Math.Max(0, written - at));
                            int count = ((int)frames - skip) * Align;
                            if (count > buffer.Length) buffer = new byte[count];
                            if (count > 0) {
                                if ((flags & 2) != 0) Array.Clear(buffer, 0, count);
                                else Marshal.Copy(IntPtr.Add(data, skip * Align), buffer, 0, count);
                                pipe.Write(buffer, 0, count);
                                written += count / Align;
                            }
                        } finally { Check(capture.ReleaseBuffer(frames)); }
                        Check(capture.GetNextPacketSize(out packets));
                    }
                    // Preserve the timeline when no application is playing sound. Leave
                    // 200 ms for packets already queued by the Windows audio engine.
                    long target = Math.Max(0, (Clock() - origin - 2000000) * Rate / 10000000);
                    WriteSilence(pipe, silence, ref written, target);
                    Thread.Sleep(5);
                }
            } catch (Exception ex) {
                if (!stopping) Error = ex.GetType().Name + ": " + ex.Message;
            } finally {
                if (client != null) { try { client.Stop(); } catch { } }
                if (pipe != null) { try { pipe.Dispose(); } catch { } }
                foreach (object obj in new object[] { capture, client, device, enumerator }) {
                    if (obj != null && Marshal.IsComObject(obj)) Marshal.ReleaseComObject(obj);
                }
            }
        }
        static void WriteSilence(Stream output, byte[] zeros, ref long written, long target) {
            while (written < target) {
                int frames = (int)Math.Min(zeros.Length / Align, target - written);
                output.Write(zeros, 0, frames * Align); written += frames;
            }
        }
        public void Dispose() {
            stopping = true;
            if (thread != null && !thread.Join(1000) && pipe != null) {
                try { pipe.Dispose(); } catch { }
                thread.Join(1000);
            }
        }
    }
    [StructLayout(LayoutKind.Sequential, Pack = 2)] struct WaveFormat {
        public ushort tag, channels; public int rate, bytesPerSecond;
        public ushort blockAlign, bits, extra;
    }
    [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")] class MMDeviceEnumerator { }
    [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMMDeviceEnumerator {
        [PreserveSig] int EnumAudioEndpoints(int flow, uint state, out IntPtr devices);
        [PreserveSig] int GetDefaultAudioEndpoint(int flow, int role, out IMMDevice device);
    }
    [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMMDevice {
        [PreserveSig] int Activate(ref Guid iid, uint context, IntPtr parameters,
            [MarshalAs(UnmanagedType.IUnknown)] out object result);
    }
    [ComImport, Guid("1CB9AD4C-DBFA-4C32-B178-C2F568A703B2"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IAudioClient {
        [PreserveSig] int Initialize(int mode, uint flags, long duration, long period,
            ref WaveFormat format, IntPtr session);
        [PreserveSig] int GetBufferSize(out uint frames);
        [PreserveSig] int GetStreamLatency(out long latency);
        [PreserveSig] int GetCurrentPadding(out uint frames);
        [PreserveSig] int IsFormatSupported(int mode, IntPtr format, out IntPtr closest);
        [PreserveSig] int GetMixFormat(out IntPtr format);
        [PreserveSig] int GetDevicePeriod(out long standard, out long minimum);
        [PreserveSig] int Start();
        [PreserveSig] int Stop();
        [PreserveSig] int Reset();
        [PreserveSig] int SetEventHandle(IntPtr handle);
        [PreserveSig] int GetService(ref Guid iid, [MarshalAs(UnmanagedType.IUnknown)] out object result);
    }
    [ComImport, Guid("C8ADBD64-E71E-48A0-A4DE-185C395CD317"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IAudioCaptureClient {
        [PreserveSig] int GetBuffer(out IntPtr data, out uint frames, out uint flags,
            out ulong position, out ulong timestamp);
        [PreserveSig] int ReleaseBuffer(uint frames);
        [PreserveSig] int GetNextPacketSize(out uint frames);
    }
}
