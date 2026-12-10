[CmdletBinding()]
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$Arguments
)

$ErrorActionPreference = "Stop"
$scriptDirectory = Split-Path -Parent $MyInvocation.MyCommand.Path
$projectRoot = Split-Path -Parent $scriptDirectory
$routerCli = Join-Path $projectRoot "router\cli.py"
$question = $null
$workerBackend = $null
$parentModel = $null
$requestId = $null
$stageOutput = $false
$allowExisting = $false
$repositoryCwd = (Get-Location).Path
$paths = [System.Collections.Generic.List[string]]::new()
$targets = [System.Collections.Generic.List[string]]::new()

for ($index = 0; $index -lt $Arguments.Count; $index++) {
    switch ($Arguments[$index]) {
        "--question" {
            if ($index + 1 -ge $Arguments.Count) {
                throw "--question requires a value"
            }
            $question = $Arguments[++$index]
        }
        "--worker-backend" {
            if ($index + 1 -ge $Arguments.Count) {
                throw "--worker-backend requires a value"
            }
            $workerBackend = $Arguments[++$index]
        }
        "--parent-model" {
            if ($index + 1 -ge $Arguments.Count) { throw "--parent-model requires a value" }
            $parentModel = $Arguments[++$index]
        }
        "--request-id" {
            if ($index + 1 -ge $Arguments.Count) { throw "--request-id requires a value" }
            $requestId = $Arguments[++$index]
        }
        "--stage" { $stageOutput = $true }
        "--allow-existing" { $allowExisting = $true }
        "--cwd" {
            if ($index + 1 -ge $Arguments.Count) { throw "--cwd requires a value" }
            $repositoryCwd = (Resolve-Path -LiteralPath $Arguments[++$index] -ErrorAction Stop).Path
        }
        "--targets" {
            $startCount = $targets.Count
            while ($index + 1 -lt $Arguments.Count -and -not $Arguments[$index + 1].StartsWith("--")) {
                $targets.Add($Arguments[++$index])
            }
            if ($targets.Count -eq $startCount) { throw "--targets requires at least one path" }
        }
        "--paths" {
            while ($index + 1 -lt $Arguments.Count -and -not $Arguments[$index + 1].StartsWith("--")) {
                $paths.Add($Arguments[++$index])
            }
        }
        default {
            throw "Unknown argument: $($Arguments[$index])"
        }
    }
}

if ([string]::IsNullOrWhiteSpace($question)) {
    throw "--question is required"
}

if ($paths.Count -eq 0) {
    throw "--paths is required"
}

if (-not (Test-Path -LiteralPath $routerCli -PathType Leaf)) {
    throw "Router CLI not found: $routerCli"
}

$resolvedPaths = foreach ($path in $paths) {
    $inputPath = $path
    if (-not [System.IO.Path]::IsPathRooted($inputPath)) {
        $inputPath = Join-Path $repositoryCwd $inputPath
    }
    $resolvedPath = Resolve-Path -LiteralPath $inputPath -ErrorAction Stop
    if (-not (Test-Path -LiteralPath $resolvedPath -PathType Leaf)) {
        throw "Not a file: $path"
    }
    $resolvedPath.Path
}

$expectedOutput = "candidate_code"
if ($targets.Count -gt 0) { $expectedOutput = "candidate_batch" }
$routerArguments = @(
    $routerCli,
    "execute",
    "--operation", "generate",
    "--risk", "low",
    "--expected-output", $expectedOutput,
    "--question", $question,
    "--paths"
) + @($resolvedPaths) + @("--references") + @($resolvedPaths)

if (-not [string]::IsNullOrWhiteSpace($workerBackend)) {
    $routerArguments += @("--worker-backend", $workerBackend)
}
if ($targets.Count -gt 0) {
    $routerArguments += @("--targets") + @($targets)
}
if (-not [string]::IsNullOrWhiteSpace($parentModel)) {
    $routerArguments += @("--parent-model", $parentModel, "--parent-model-source", "command_line")
}
if (-not [string]::IsNullOrWhiteSpace($requestId)) {
    $routerArguments += @("--request-id", $requestId)
}
if ($stageOutput) {
    $routerArguments += @("--stage")
}
if ($allowExisting) {
    $routerArguments += @("--allow-existing")
}
$routerArguments += @("--cwd", $repositoryCwd)

& python @routerArguments
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}
