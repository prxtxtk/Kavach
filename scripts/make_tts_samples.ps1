# Generates SYNTHETIC test speech with the Windows built-in TTS voices (David, Zira).
# These are used ONLY to exercise the voice pipeline (same vs different "speaker", silence, noise).
# They are not real people and do not demonstrate robustness against voice cloning.
$out = Join-Path $PSScriptRoot "..\data\tests\voice_samples"
New-Item -ItemType Directory -Force $out | Out-Null
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
$lines = @(
 "Hello, this is me. I am calling to check how everyone at home is doing today.",
 "The weather has been changing a lot, so please carry an umbrella when you go out.",
 "I will reach the station around seven thirty and then take an auto to the house.",
 "Please remember to take your medicines after dinner and drink enough water.",
 "Listen, I am in trouble and I need you to send money right now, do not tell anyone."
)
foreach ($v in @("Microsoft David Desktop","Microsoft Zira Desktop")) {
  $s.SelectVoice($v); $tag = $v.Split(" ")[1].ToLower()
  for ($i=0; $i -lt $lines.Count; $i++) {
    $s.SetOutputToWaveFile((Join-Path $out "$tag`_$i.wav"), $fmt); $s.Speak($lines[$i])
  }
}
$s.SetOutputToNull()
Get-ChildItem $out | Select-Object Name,Length
