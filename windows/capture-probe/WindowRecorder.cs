using System.Collections.Concurrent;
using System.Diagnostics;
using System.Threading.Channels;
using Vortice.Direct3D;
using Vortice.Direct3D11;
using Vortice.DXGI;
using Windows.Graphics.Capture;
using Windows.Graphics.DirectX;
using Windows.Graphics.DirectX.Direct3D11;
using Windows.Media.Core;
using Windows.Media.MediaProperties;
using Windows.Media.Transcoding;
using Windows.Storage;

namespace GameDesk.CaptureProbe;

internal sealed record CaptureResult(int Width, int Height, int TargetFps, int SubmittedFrames,
    int FullBufferDrops, int SkippedByPacing, long FirstFrameQpc, long ClockFrequency,
    double FrameSpanSeconds, string Adapter, bool HardwareAccelerationRequested, int Bytes);

internal static class WindowRecorder
{
    private sealed record Slot(ID3D11Texture2D Texture, IDirect3DSurface Surface) : IDisposable
    {
        public void Dispose()
        {
            (Surface as IDisposable)?.Dispose();
            Texture.Dispose();
        }
    }

    private sealed record Frame(Slot Slot, TimeSpan Timestamp);

    public static async Task<CaptureResult> RecordAsync(nint window, string file, int fps, TimeSpan length)
    {
        if (!GraphicsCaptureSession.IsSupported())
            throw new PlatformNotSupportedException("Windows Graphics Capture is unavailable in this desktop session.");
        if (fps is not 30 and not 60 || length < TimeSpan.FromSeconds(1) || length > TimeSpan.FromMinutes(2))
            throw new ArgumentOutOfRangeException(nameof(length));

        string output = Path.GetFullPath(file);
        if (File.Exists(output))
            throw new IOException($"Recording already exists: {output}");
        string partial = output + ".partial";
        using (new FileStream(partial, FileMode.CreateNew, FileAccess.Write)) { }
        try
        {
            var result = await CaptureAsync(window, partial, fps, length);
            File.Move(partial, output);
            return result;
        }
        finally
        {
            File.Delete(partial);
        }
    }

    private static async Task<CaptureResult> CaptureAsync(nint window, string file, int fps, TimeSpan length)
    {
        var item = GraphicsInterop.ItemForWindow(window);
        if (item.Size.Width < 320 || item.Size.Height < 180)
            throw new InvalidOperationException("Window is too small for a capture test.");
        using var device = D3D11.D3D11CreateDevice(DriverType.Hardware,
            DeviceCreationFlags.BgraSupport | DeviceCreationFlags.VideoSupport, FeatureLevel.Level_11_0);
        using var context = device.ImmediateContext;
        using var multi = context.QueryInterface<ID3D11Multithread>();
        multi.SetMultithreadProtected(true);
        using var dxgi = device.QueryInterface<IDXGIDevice>();
        using var adapter = dxgi.GetAdapter();
        string adapterName = adapter.Description.Description;
        var winrtDevice = GraphicsInterop.WrapDevice(device);
        using var winrtLifetime = winrtDevice as IDisposable;
        const DirectXPixelFormat pixelFormat = DirectXPixelFormat.B8G8R8A8UIntNormalized;
        var size = await MeasureSizeAsync(winrtDevice, item, pixelFormat);
        using var pool = Direct3D11CaptureFramePool.CreateFreeThreaded(winrtDevice, pixelFormat, 2, size);
        using var session = pool.CreateCaptureSession(item);
        session.IsCursorCaptureEnabled = false;

        uint height = (uint)Math.Min(720, size.Height) & ~1u;
        uint width = (uint)Math.Min(1280, (int)Math.Round((double)size.Width * height / size.Height)) & ~1u;
        height = (uint)Math.Round((double)size.Height * width / size.Width) & ~1u;
        var channel = Channel.CreateBounded<Frame>(new BoundedChannelOptions(2)
        {
            SingleReader = true, SingleWriter = true, FullMode = BoundedChannelFullMode.Wait
        });
        var free = new ConcurrentQueue<Slot>();
        var slots = new List<Slot>(6);
        var desc = new Texture2DDescription(Format.B8G8R8A8_UNorm, (uint)size.Width, (uint)size.Height,
            mipLevels: 1, bindFlags: BindFlags.RenderTarget | BindFlags.ShaderResource);
        var input = VideoEncodingProperties.CreateUncompressed(MediaEncodingSubtypes.Bgra8,
            (uint)size.Width, (uint)size.Height);
        input.FrameRate.Numerator = (uint)fps;
        input.FrameRate.Denominator = 1;
        var source = new MediaStreamSource(new VideoStreamDescriptor(input)) { BufferTime = TimeSpan.Zero };
        var profile = MediaEncodingProfile.CreateMp4(VideoEncodingQuality.HD720p);
        profile.Audio = null;
        profile.Video.Width = width;
        profile.Video.Height = height;
        profile.Video.FrameRate.Numerator = (uint)fps;
        profile.Video.FrameRate.Denominator = 1;
        profile.Video.Bitrate = fps == 60 ? 8_000_000u : 5_000_000u;
        var encoder = new MediaTranscoder { HardwareAccelerationEnabled = true };
        var storage = await StorageFile.GetFileFromPathAsync(file);
        using var stream = await storage.OpenAsync(FileAccessMode.ReadWrite);
        long first = 0, last = 0, lastQueued = 0;
        int submitted = 0, missed = 0, paced = 0, arrived = 0, requested = 0;
        Exception? failure = null;
        string? changedSize = null;
        var spacing = TimeSpan.FromSeconds(1.0 / fps);
        long tolerance = TimeSpan.FromMilliseconds(1).Ticks;
        var captureGate = new object();
        bool stopping = false;

        void Stop(Exception? error = null)
        {
            lock (captureGate)
            {
                failure ??= error;
                stopping = true;
                channel.Writer.TryComplete();
            }
        }

        void OnFrame(Direct3D11CaptureFramePool sender, object args)
        {
            lock (captureGate)
            {
                if (stopping)
                    return;
                try
                {
                    using var frame = sender.TryGetNextFrame();
                    if (frame is null)
                        return;
                    arrived++;
                    if (frame.ContentSize.Width != size.Width || frame.ContentSize.Height != size.Height)
                    {
                        changedSize = $"{frame.ContentSize.Width}x{frame.ContentSize.Height}";
                        if (lastQueued != 0)
                            Stop();
                        return;
                    }
                    long ticks = frame.SystemRelativeTime.Ticks;
                    if (lastQueued != 0 && ticks - lastQueued + tolerance < spacing.Ticks)
                    {
                        paced++;
                        return;
                    }
                    if (!free.TryDequeue(out var slot))
                    {
                        missed++;
                        return;
                    }
                    using var original = GraphicsInterop.GetTexture(frame.Surface);
                    context.CopyResource(slot.Texture, original);
                    if (channel.Writer.TryWrite(new Frame(slot, frame.SystemRelativeTime)))
                        lastQueued = ticks;
                    else
                    {
                        free.Enqueue(slot);
                        missed++;
                    }
                }
                catch (Exception error)
                {
                    Stop(error);
                }
            }
        }

        async void OnSample(MediaStreamSource sender, MediaStreamSourceSampleRequestedEventArgs args)
        {
            Interlocked.Increment(ref requested);
            var request = args.Request;
            var deferral = request.GetDeferral();
            try
            {
                if (!await channel.Reader.WaitToReadAsync() || !channel.Reader.TryRead(out var frame))
                {
                    request.Sample = null;
                    return;
                }
                first = first == 0 ? frame.Timestamp.Ticks : first;
                last = frame.Timestamp.Ticks;
                var sample = MediaStreamSample.CreateFromDirect3D11Surface(frame.Slot.Surface,
                    TimeSpan.FromTicks(last - first));
                sample.Duration = spacing;
                sample.Processed += (_, _) => free.Enqueue(frame.Slot);
                request.Sample = sample;
                submitted++;
            }
            catch (Exception error)
            {
                Stop(error);
                request.Sample = null;
            }
            finally
            {
                deferral.Complete();
            }
        }

        void OnClosed(GraphicsCaptureItem sender, object args) => Stop();
        void OnStarting(MediaStreamSource sender, MediaStreamSourceStartingEventArgs args) =>
            args.Request.SetActualStartPosition(TimeSpan.Zero);

        try
        {
            for (int i = 0; i < 6; i++)
            {
                var texture = device.CreateTexture2D(desc);
                try
                {
                    var slot = new Slot(texture, GraphicsInterop.WrapSurface(texture));
                    slots.Add(slot);
                    free.Enqueue(slot);
                }
                catch
                {
                    texture.Dispose();
                    throw;
                }
            }
            source.Starting += OnStarting;
            source.SampleRequested += OnSample;
            item.Closed += OnClosed;
            pool.FrameArrived += OnFrame;
            var prepared = await encoder.PrepareMediaStreamSourceTranscodeAsync(source, stream, profile);
            if (!prepared.CanTranscode)
                throw new InvalidOperationException($"H.264 encoder unavailable: {prepared.FailureReason}");
            session.StartCapture();
            using var timeout = new CancellationTokenSource(length);
            using var finish = timeout.Token.Register(() => Stop());
            var operation = prepared.TranscodeAsync();
            try
            {
                await operation.AsTask().WaitAsync(length + TimeSpan.FromSeconds(8));
            }
            catch (TimeoutException)
            {
                operation.Cancel();
                throw;
            }
            catch (Exception error)
            {
                throw new InvalidOperationException(
                    $"Capture {size.Width}x{size.Height}, changed size {changedSize ?? "none"}, " +
                    $"{arrived} acquired, {requested} requested, {submitted} submitted on {adapterName}.",
                    failure ?? error);
            }
            if (failure is not null)
                throw new InvalidOperationException("Screen capture failed.", failure);
            if (submitted == 0)
                throw new InvalidOperationException("Windows delivered no frames. Confirm the target window is visible.");
            long qpc = (long)((Int128)first * Stopwatch.Frequency / TimeSpan.TicksPerSecond);
            return new((int)width, (int)height, fps, submitted, missed, paced, qpc, Stopwatch.Frequency,
                (last - first) / (double)TimeSpan.TicksPerSecond, adapterName, true, checked((int)stream.Size));
        }
        finally
        {
            Stop();
            pool.FrameArrived -= OnFrame;
            item.Closed -= OnClosed;
            source.Starting -= OnStarting;
            source.SampleRequested -= OnSample;
            foreach (var slot in slots)
                slot.Dispose();
        }
    }

    private static async Task<Windows.Graphics.SizeInt32> MeasureSizeAsync(IDirect3DDevice device,
        GraphicsCaptureItem item, DirectXPixelFormat format)
    {
        using var pool = Direct3D11CaptureFramePool.CreateFreeThreaded(device, format, 2, item.Size);
        using var session = pool.CreateCaptureSession(item);
        var dimensions = new TaskCompletionSource<Windows.Graphics.SizeInt32>(TaskCreationOptions.RunContinuationsAsynchronously);
        pool.FrameArrived += OnFrame;
        try
        {
            session.StartCapture();
            return await dimensions.Task.WaitAsync(TimeSpan.FromSeconds(5));
        }
        finally
        {
            pool.FrameArrived -= OnFrame;
        }

        void OnFrame(Direct3D11CaptureFramePool sender, object args)
        {
            try
            {
                Windows.Graphics.SizeInt32 content;
                using (var frame = sender.TryGetNextFrame())
                {
                    if (frame is null)
                        return;
                    content = frame.ContentSize;
                }
                if (content.Width >= 320 && content.Height >= 180)
                    dimensions.TrySetResult(content);
            }
            catch (Exception error)
            {
                dimensions.TrySetException(error);
            }
        }
    }
}
