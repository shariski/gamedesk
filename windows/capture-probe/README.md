# GameDesk capture probe

This development tool records a short, video-only MP4 from an eFootball window or an animated test pattern. It uses Windows Graphics Capture and GPU textures. Windows Media Transcoder is configured to request hardware acceleration. Confirm the encoder on the target machine with GPU Video Encode counters.

Build the probe with the x64 .NET 10 SDK.

```powershell
dotnet publish .\GameDesk.CaptureProbe.csproj -c Release -r win-x64 --self-contained false
```

Run the executable from the signed-in desktop. Set the last two arguments to the target frame rate (30 or 60) and duration in seconds (1 to 120). Use a new output path for each run.

```powershell
$probe = '.\bin\Release\net10.0-windows10.0.19041.0\win-x64\publish\GameDesk.CaptureProbe.exe'
Start-Process $probe -Wait -ArgumentList '--self-test pattern.mp4 pattern.json 60 10'
Start-Process $probe -Wait -ArgumentList '--efootball match.mp4 match.json 30 30'
```

The JSON report includes submitted frames, buffer drops, the D3D11 adapter name, and the QPC value of the first video frame. The recorder fits the source inside 1280×720 and retains the aspect ratio. A resize ends the capture after any queued frames are drained. The probe leaves audio, game frame-time measurement, and synchronized review for the integrated recorder.

## Hardware-only encode experiment

`record-window-hardware.ps1` captures the eFootball window with FFmpeg's `gfxcapture` filter and requires Media Foundation hardware H.264 encoding. The filter resizes the game on the GPU and caps the frame rate before downloading frames for NV12 conversion. The result is a video-only MP4. The standalone experiment uses FFmpeg 9.1 on Lenovo.

```powershell
.\record-window-hardware.ps1 -FFmpeg 'C:\Tools\ffmpeg\bin\ffmpeg.exe' -Output '.\capture.mp4' -Seconds 15
```

Run the command from the signed-in desktop with eFootball open. To reproduce the animated-window test, start the capture probe with `--pattern pattern.json 30`, read the `window` handle from that file, and pass it as `-WindowHandle`. Use PresentMon for an eFootball-only baseline and capture comparison in the same scene.
