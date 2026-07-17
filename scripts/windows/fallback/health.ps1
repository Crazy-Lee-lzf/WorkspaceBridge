# Optional PowerShell fallback. The CMD script remains the primary entry point.
& "$PSScriptRoot\..\health.cmd" @args
exit $LASTEXITCODE
