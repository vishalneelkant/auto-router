[CmdletBinding()]
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$Arguments
)

$ErrorActionPreference = "Stop"
$scriptDirectory = Split-Path -Parent $MyInvocation.MyCommand.Path
$projectRoot = Split-Path -Parent $scriptDirectory
$resolver = Join-Path $projectRoot "workers\resolver.py"
$question = $null
$paths = [System.Collections.Generic.List[string]]::new()

for ($index = 0; $index -lt $Arguments.Count; $index++) {
    switch ($Arguments[$index]) {
        "--question" {
            if ($index + 1 -ge $Arguments.Count) {
                throw "--question requires a value"
            }
            $question = $Arguments[++$index]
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

if (-not (Test-Path -LiteralPath $resolver -PathType Leaf)) {
    throw "Resolver not found: $resolver"
}

$resolvedPaths = foreach ($path in $paths) {
    $resolvedPath = Resolve-Path -LiteralPath $path -ErrorAction Stop
    if (-not (Test-Path -LiteralPath $resolvedPath -PathType Leaf)) {
        throw "Not a file: $path"
    }
    $resolvedPath.Path
}

$tempFile = [System.IO.Path]::GetTempFileName()
try {
    $content = foreach ($sourceFilePath in $resolvedPaths) {
        Write-Output "<file>"
        Get-Content -LiteralPath $sourceFilePath -Raw
        "</file>"
        ""
    }
    $content += "Question: $question"
    [System.IO.File]::WriteAllText($tempFile, ($content -join [Environment]::NewLine), [System.Text.UTF8Encoding]::new($false))

    & python $resolver --profile "bulk-writer" --input-file $tempFile
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
}
finally {
    Remove-Item -LiteralPath $tempFile -Force -ErrorAction SilentlyContinue
}
