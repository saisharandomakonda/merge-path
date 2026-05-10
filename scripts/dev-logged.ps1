# Run the full dev stack (api + worker + web) and tee everything to dev.log.
# Used so Claude (or you) can read live logs from a known file while still
# seeing colored output in the terminal.

$ErrorActionPreference = "Continue"

$root = Resolve-Path (Join-Path $PSScriptRoot "..")
$log = Join-Path $root "dev.log"

"--- $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') dev start ---" | Out-File -FilePath $log -Append -Encoding utf8

Push-Location $root
try {
    npm run dev 2>&1 | Tee-Object -FilePath $log -Append
}
finally {
    Pop-Location
    "--- $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') dev stop ---" | Out-File -FilePath $log -Append -Encoding utf8
}
