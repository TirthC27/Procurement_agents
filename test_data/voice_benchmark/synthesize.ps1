# Synthesizes the controlled voice dataset with the Windows OneCore voices (en-IN Heera/Ravi, hi-IN Hemant/Kalpana).
# Usage (Windows PowerShell 5.1): powershell -ExecutionPolicy Bypass -File synthesize.ps1 -Manifest clips.json -Out audio
param([string]$Manifest = "clips.json", [string]$Out = "audio")
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.SpeechSynthesis.SpeechSynthesizer, Windows.Media.SpeechSynthesis, ContentType = WindowsRuntime]
$null = [Windows.Storage.Streams.DataReader, Windows.Storage.Streams, ContentType = WindowsRuntime]
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($operation, [Type]$type) {
    $task = $asTask.MakeGenericMethod($type).Invoke($null, @($operation))
    $task.Wait() | Out-Null
    return $task.Result
}
$voices = [Windows.Media.SpeechSynthesis.SpeechSynthesizer]::AllVoices
New-Item -ItemType Directory -Force -Path $Out | Out-Null
$clips = Get-Content $Manifest -Raw -Encoding UTF8 | ConvertFrom-Json
foreach ($clip in $clips) {
    $target = Join-Path $Out ($clip.id + ".wav")
    if (Test-Path $target) { continue }
    $synth = New-Object Windows.Media.SpeechSynthesis.SpeechSynthesizer
    $synth.Voice = ($voices | Where-Object { $_.DisplayName -like ("*" + $clip.voice + "*") })[0]
    if ($clip.rate) { $synth.Options.SpeakingRate = [double]$clip.rate }
    $stream = Await ($synth.SynthesizeTextToStreamAsync($clip.text)) ([Windows.Media.SpeechSynthesis.SpeechSynthesisStream])
    $reader = New-Object Windows.Storage.Streams.DataReader($stream.GetInputStreamAt(0))
    $size = [uint32]$stream.Size
    $null = Await ($reader.LoadAsync($size)) ([uint32])
    $bytes = New-Object byte[] $size
    $reader.ReadBytes($bytes)
    [System.IO.File]::WriteAllBytes((Resolve-Path $Out).Path + "\" + $clip.id + ".wav", $bytes)
    Write-Output ("{0} {1} bytes ({2})" -f $clip.id, $size, $synth.Voice.DisplayName)
}
