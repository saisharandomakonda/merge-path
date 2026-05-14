# Run the full dev stack (api + worker + web) and tee everything to dev.log.
# Used so Claude (or you) can read live logs from a known file while still
# seeing colored output in the terminal.

$ErrorActionPreference = "Continue"

$root = Resolve-Path (Join-Path $PSScriptRoot "..")
$log = Join-Path $root "dev.log"

"--- $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') dev start ---" | Out-File -FilePath $log -Append -Encoding utf8

Push-Location $root
# Tee-Object on Windows PowerShell 5.1 writes UTF-16; force UTF-8 (no BOM) so the
# log is grep-friendly. Flush after every line so Claude can read fresh tail.
$writer = [System.IO.StreamWriter]::new($log, $true, [System.Text.UTF8Encoding]::new($false))
try {
    npm run dev 2>&1 | ForEach-Object {
        $line = "$_"
        Write-Host $line
        $writer.WriteLine($line)
        $writer.Flush()
    }
}
finally {
    $writer.Dispose()
    Pop-Location
    "--- $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') dev stop ---" | Out-File -FilePath $log -Append -Encoding utf8
}
