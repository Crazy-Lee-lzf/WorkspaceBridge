# Optional PowerShell fallback. The CMD script remains the primary entry point.
& "$PSScriptRoot\..\uninstall.cmd" @args
exit $LASTEXITCODE
