# Optional PowerShell fallback. The CMD script remains the primary entry point.
& "$PSScriptRoot\..\doctor.cmd" @args
exit $LASTEXITCODE
