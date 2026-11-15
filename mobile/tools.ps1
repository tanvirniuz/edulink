param([ValidateSet('install','start','test','check','export','login','whoami','register-device','build-ios')][string]$Action = 'start')
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$portableNode = Get-ChildItem -LiteralPath (Join-Path $projectRoot '.build\mobile-tools') -Directory -Filter 'node-*-win-x64' -ErrorAction SilentlyContinue | Sort-Object Name -Descending | Select-Object -First 1
if ($portableNode) {
    $env:PATH = $portableNode.FullName + ';' + $env:PATH
}
$nodeVersion = & node -p 'process.versions.node'
if ($LASTEXITCODE -ne 0 -or [version]$nodeVersion -lt [version]'22.13.0') {
    throw 'Install Node.js LTS 22.13 or newer. The old system Node 12 cannot run Expo.'
}
Push-Location $PSScriptRoot
try {
    switch ($Action) {
        'install' { & npm.cmd ci }
        'start' { & npm.cmd start }
        'test' { & npm.cmd test }
        'check' { & npm.cmd run check }
        'export' { & npm.cmd run export:ios }
        'login' { & npx.cmd eas-cli@latest login }
        'whoami' { & npx.cmd eas-cli@latest whoami }
        'register-device' { & npx.cmd eas-cli@latest device:create }
        'build-ios' { & npx.cmd eas-cli@latest build --platform ios --profile preview }
    }
    if ($LASTEXITCODE -ne 0) { throw "Mobile command failed (exit $LASTEXITCODE)." }
} finally { Pop-Location }
