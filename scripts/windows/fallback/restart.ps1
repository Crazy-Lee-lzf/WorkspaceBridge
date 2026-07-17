# Optional PowerShell fallback. The CMD script remains the primary entry point.
& "$PSScriptRoot\..\restart.cmd" @args
exit $LASTEXITCODE
