# Optional PowerShell fallback. The CMD script remains the primary entry point.
& "$PSScriptRoot\..\run.cmd" @args
exit $LASTEXITCODE
