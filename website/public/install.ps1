# One-step installer for Auto Router (Windows PowerShell).
# Clones or updates the repo into $HOME\.auto-router\app and configures detected AI hosts.
$ErrorActionPreference = "Stop"

$RepoUrl = if ($env:AUTO_ROUTER_REPO_URL) { $env:AUTO_ROUTER_REPO_URL } else { "https://github.com/vishalneelkant/auto-router.git" }
$ZipUrl = if ($env:AUTO_ROUTER_ZIP_URL) { $env:AUTO_ROUTER_ZIP_URL } else { "https://github.com/vishalneelkant/auto-router/archive/refs/heads/main.zip" }
$BaseDir = if ($env:AUTO_ROUTER_HOME) { $env:AUTO_ROUTER_HOME } else { Join-Path $HOME ".auto-router" }
$AppDir = Join-Path $BaseDir "app"

function Find-Python {
  foreach ($cmd in @("python", "python3", "py")) {
    $found = Get-Command $cmd -ErrorAction SilentlyContinue
    if ($null -eq $found) { continue }
    $probeArgs = if ($cmd -eq "py") { @("-3", "-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)") } else { @("-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)") }
    & $found.Source @probeArgs 2>$null
    if ($LASTEXITCODE -eq 0) {
      if ($cmd -eq "py") {
        return (& $found.Source -3 -c "import sys; print(sys.executable)").Trim()
      }
      return $found.Source
    }
  }
  return $null
}

$PythonBin = Find-Python
if (-not $PythonBin) {
  Write-Error "Python 3.10 or later is required."
  exit 1
}

New-Item -ItemType Directory -Force -Path $BaseDir | Out-Null
$GitCmd = Get-Command git -ErrorAction SilentlyContinue
if ((Test-Path (Join-Path $AppDir ".git")) -and $GitCmd) {
  Write-Host "==> Updating Auto Router in $AppDir"
  & $GitCmd.Source -C $AppDir fetch --quiet origin main
  & $GitCmd.Source -C $AppDir reset --hard --quiet origin/main
} elseif ($GitCmd) {
  Write-Host "==> Downloading Auto Router to $AppDir"
  if (Test-Path $AppDir) { Remove-Item -Recurse -Force $AppDir }
  & $GitCmd.Source clone --depth 1 --branch main $RepoUrl $AppDir
} else {
  Write-Host "==> Downloading Auto Router archive to $AppDir"
  $Work = Join-Path ([System.IO.Path]::GetTempPath()) ("auto-router-" + [System.Guid]::NewGuid().ToString("N"))
  New-Item -ItemType Directory -Force -Path $Work | Out-Null
  try {
    $ZipFile = Join-Path $Work "auto-router.zip"
    Invoke-WebRequest -Uri $ZipUrl -OutFile $ZipFile
    Expand-Archive -Path $ZipFile -DestinationPath $Work -Force
    $Extracted = Get-ChildItem -Directory $Work | Select-Object -First 1
    if (Test-Path $AppDir) { Remove-Item -Recurse -Force $AppDir }
    Move-Item -Path $Extracted.FullName -Destination $AppDir
  } finally {
    Remove-Item -Recurse -Force $Work -ErrorAction SilentlyContinue
  }
}

$CliPath = Join-Path $AppDir "router\cli.py"
& $PythonBin $CliPath install --source-dir $AppDir @args
exit $LASTEXITCODE
