[CmdletBinding()]
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$Arguments
)

$ErrorActionPreference = "Stop"
$scriptDirectory = Split-Path -Parent $MyInvocation.MyCommand.Path
$projectRoot = Split-Path -Parent $scriptDirectory
$routerCli = Join-Path $projectRoot "router\cli.py"

if (-not (Test-Path -LiteralPath $routerCli -PathType Leaf)) {
    throw "Router CLI not found: $routerCli"
}

& python $routerCli report @Arguments
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}
