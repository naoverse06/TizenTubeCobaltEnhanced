#requires -Version 5.1
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

[CmdletBinding()]
param(
    [Parameter(Mandatory)][string] $Apk,
    [Parameter(Mandatory)][string] $Destination,
    [switch] $UseDistributionKey
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if (!$UseDistributionKey -or !(Test-Path -LiteralPath $Apk -PathType Leaf) -or
    (Test-Path -LiteralPath $Destination)) { throw 'Invalid distribution signing request.' }

$release = Join-Path $env:LOCALAPPDATA 'TizenTubeCobalt\Release'
$signer = Join-Path $env:LOCALAPPDATA 'Android\Sdk\build-tools\36.0.0\lib\apksigner.jar'
$store = Join-Path $release 'tce-release.p12'
$settings = Get-Content -LiteralPath (Join-Path $release 'release.json') -Raw | ConvertFrom-Json
if ($settings.applicationId -cne 'app.tizentube.cobalt.enhanced' -or
    $settings.keyAlias -cne 'tce-release' -or !$settings.idConfirmed) { throw 'Unexpected distribution identity.' }
& (Join-Path $release 'TCE-Key.ps1') -Action Check
if (!$?) { throw 'Distribution certificate check failed.' }

Add-Type -AssemblyName System.Security
$protected = [IO.File]::ReadAllBytes((Join-Path $release 'tce-release.dpapi'))
$bytes = [Security.Cryptography.ProtectedData]::Unprotect(
    $protected, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser)
try {
    # The signer reads its password from stdin. Never place it in the command or build logs.
    [Text.Encoding]::ASCII.GetString($bytes) | & java.exe -jar $signer sign --ks $store --ks-pass stdin --ks-key-alias tce-release --v4-signing-enabled false --out $Destination $Apk
    if ($LASTEXITCODE -ne 0) { throw 'Signing failed.' }
} finally {
    [Array]::Clear($bytes, 0, $bytes.Length)
}
