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
$paths = [System.Collections.Generic.List[string]]::new()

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
    $resolvedPath = Resolve-Path -LiteralPath $path -ErrorAction Stop
    if (-not (Test-Path -LiteralPath $resolvedPath -PathType Leaf)) {
        throw "Not a file: $path"
    }
    $resolvedPath.Path
}

$routerArguments = @(
    $routerCli,
    "execute",
    "--operation", "generate",
    "--risk", "low",
    "--expected-output", "candidate_code",
    "--question", $question,
    "--paths"
) + @($resolvedPaths) + @("--references") + @($resolvedPaths)

if (-not [string]::IsNullOrWhiteSpace($workerBackend)) {
    $routerArguments += @("--worker-backend", $workerBackend)
}

& python @routerArguments
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}
