# No-Python bootstrap for Windows: PowerShell, curl.exe, and tar.exe only (all ship with Windows 10+).
# Phase 1 (this script): fetch, verify, join, and extract the runtime.
# Phase 2: the extracted portable Python runs runner.py finalize.
param(
  [string]$Bucket,
  [string]$SourceDir,
  [Parameter(Mandatory=$true)][string]$Root,
  [string]$SmokeImport,
  [string]$Platform = "windows-x86_64"
)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
if (-not $Bucket -and -not $SourceDir) { throw "one of -Bucket or -SourceDir is required" }
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path

if ($Bucket) {
  $rest = $Bucket -replace "^hf://buckets/", ""
  $parts = $rest -split "/", 3
  $baseUrl = "https://huggingface.co/buckets/$($parts[0])/$($parts[1])/resolve"
  if ($parts.Count -eq 3) { $baseUrl = "$baseUrl/$($parts[2])" }
}
$headers = @{}
if ($env:HF_TOKEN) { $headers["Authorization"] = "Bearer $env:HF_TOKEN" }

function Fetch([string]$Rel, [string]$Dest) {
  if ($SourceDir) { Copy-Item (Join-Path $SourceDir $Rel) $Dest; return }
  for ($attempt = 1; $attempt -le 3; $attempt++) {
    try {
      Invoke-WebRequest -Uri "$baseUrl/$Rel" -Headers $headers -OutFile $Dest -TimeoutSec 300
      return
    } catch {
      if ($attempt -eq 3) { throw }
      Remove-Item $Dest -Force -ErrorAction SilentlyContinue
      Start-Sleep -Seconds 5
    }
  }
}

$work = Join-Path $Root "_bootstrap"
if (Test-Path $work) { Remove-Item -Recurse -Force $work }
New-Item -ItemType Directory -Force $work | Out-Null

Fetch "current.json" (Join-Path $work "current.json")
$pointer = Get-Content (Join-Path $work "current.json") | ConvertFrom-Json
$snapshotId = $pointer.snapshot_id
$bundleId = $pointer.bundle_id
$manifestRel = $pointer.runtime_manifest
if (-not $snapshotId -or -not $manifestRel) { throw "current.json lacks snapshot_id or runtime_manifest" }

Fetch $manifestRel (Join-Path $work "manifest.json")
$manifest = Get-Content (Join-Path $work "manifest.json") | ConvertFrom-Json
$manifestDir = Split-Path -Parent $manifestRel

$archivePath = Join-Path $work $manifest.archive_name
$out = [System.IO.File]::Create($archivePath)
try {
  foreach ($part in ($manifest.parts | Sort-Object index)) {
    $partPath = Join-Path $work $part.filename
    Fetch "$manifestDir/$($part.filename)" $partPath
    $hash = (Get-FileHash $partPath -Algorithm SHA256).Hash.ToLower()
    if ($hash -ne $part.sha256) { throw "part verification failed: $($part.filename)" }
    $bytes = [System.IO.File]::ReadAllBytes($partPath)
    $out.Write($bytes, 0, $bytes.Length)
    Remove-Item $partPath
  }
} finally { $out.Close() }
$fullHash = (Get-FileHash $archivePath -Algorithm SHA256).Hash.ToLower()
if ($fullHash -ne $manifest.full_sha256) { throw "full archive hash mismatch" }

$staging = Join-Path $Root "instances/$bundleId/$snapshotId.staging"
if (Test-Path $staging) { Remove-Item -Recurse -Force $staging }
$runtimeDir = Join-Path $staging "runtime"
New-Item -ItemType Directory -Force $runtimeDir | Out-Null
tar.exe --strip-components=1 -xzf $archivePath -C $runtimeDir
$py = Get-ChildItem -Path $runtimeDir -Filter python.exe -Recurse | Select-Object -First 1
if (-not $py) { throw "no python.exe in extracted runtime" }

$finalizeArgs = @("finalize", "--root", $Root, "--staging", $staging, "--platform", $Platform)
if ($Bucket) { $finalizeArgs += @("--bucket", $Bucket) } else { $finalizeArgs += @("--source-dir", $SourceDir) }
if ($SmokeImport) { $finalizeArgs += @("--smoke-import", $SmokeImport) }
& $py.FullName (Join-Path $ScriptDir "runner.py") @finalizeArgs
if ($LASTEXITCODE -ne 0) { throw "runner finalize failed with exit code $LASTEXITCODE" }
Remove-Item -Recurse -Force $work
Write-Output "installed: $Root/instances/$bundleId/$snapshotId"
