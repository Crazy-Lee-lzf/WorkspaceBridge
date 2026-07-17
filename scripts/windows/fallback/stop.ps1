# Optional PowerShell fallback. The CMD script remains the primary entry point.
& "$PSScriptRoot\..\stop.cmd" @args
exit $LASTEXITCODE
