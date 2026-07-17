# Optional PowerShell fallback. The CMD script remains the primary entry point.
& "$PSScriptRoot\..\start.cmd" @args
exit $LASTEXITCODE
