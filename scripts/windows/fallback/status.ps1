# Optional PowerShell fallback. The CMD script remains the primary entry point.
& "$PSScriptRoot\..\status.cmd" @args
exit $LASTEXITCODE
