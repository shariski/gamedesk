[CmdletBinding(DefaultParameterSetName = 'Game')]
param(
    [Parameter(Mandatory)] [string]$FFmpeg,
    [Parameter(Mandatory)] [string]$Output,
    [Parameter(Mandatory, ParameterSetName = 'Window')] [ValidateRange(1, [long]::MaxValue)] [long]$WindowHandle,
    [ValidateSet(30, 60)] [int]$FrameRate = 30,
    [ValidateRange(1, 120)] [int]$Seconds = 15
)

$ErrorActionPreference = 'Stop'
$ffmpegPath = (Resolve-Path -LiteralPath $FFmpeg).ProviderPath
$outputPath = [IO.Path]::GetFullPath($Output)
if ([IO.Path]::GetExtension($outputPath) -ne '.mp4') {
    throw 'Use an .mp4 output path.'
}
if (Test-Path -LiteralPath $outputPath) {
    throw "The output already exists: $outputPath"
}

$desktop = (Get-Process -Id $PID).SessionId
if ($desktop -eq 0) {
    throw 'Start the recorder from the signed-in Windows desktop.'
}
if ($PSCmdlet.ParameterSetName -eq 'Game') {
    $game = Get-Process eFootball -ErrorAction SilentlyContinue | Where-Object {
        $_.SessionId -eq $desktop -and $_.MainWindowHandle -ne [IntPtr]::Zero
    } | Select-Object -First 1
    if (!$game) {
        throw 'Open the eFootball window on this desktop before recording.'
    }
    $WindowHandle = $game.MainWindowHandle.ToInt64()
}

$capture = "gfxcapture=hwnd=${WindowHandle}:capture_cursor=0:max_framerate=${FrameRate}:width=1280:height=720:resize_mode=scale_aspect"
# Windows 10 can deliver frames faster than the capture session's requested rate.
$capture += ",fps=${FrameRate},hwdownload,format=bgra,format=nv12"
$keyInterval = 2 * $FrameRate
$partial = $outputPath + '.partial.mp4'
$arguments = @(
    '-hide_banner', '-loglevel', 'warning', '-nostdin', '-y',
    '-init_hw_device', 'd3d11va=capture', '-filter_hw_device', 'capture',
    '-filter_complex_threads', '1', '-filter_complex', $capture, '-an',
    '-c:v', 'h264_mf', '-hw_encoding', '1', '-scenario', 'display_remoting', '-rate_control', 'cbr',
    '-b:v', '5M', '-maxrate', '5M', '-bufsize', '5M', '-g', $keyInterval, '-bf', '0',
    '-fps_mode', 'passthrough', '-enc_time_base', 'filter', '-t', $Seconds,
    '-progress', 'pipe:1', '-nostats', $partial
)

# Reserve the partial path before the encoder opens it. A second invocation
# targeting the same output will fail here without touching this recording.
$reservation = [IO.File]::Open($partial, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
$reservation.Dispose()
try {
    $previousPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        & $ffmpegPath @arguments
        $encoderExit = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previousPreference
    }
    if ($encoderExit -ne 0) {
        throw "Hardware recording failed with FFmpeg exit code $encoderExit."
    }
    if ((Get-Item -LiteralPath $partial).Length -le 1024) {
        throw 'The recorder produced no usable video data.'
    }
    Move-Item -LiteralPath $partial -Destination $outputPath -ErrorAction Stop
} finally {
    if (Test-Path -LiteralPath $partial) {
        Remove-Item -LiteralPath $partial
    }
}
