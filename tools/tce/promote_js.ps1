#requires -Version 5.1
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

# Install once with PowerShell 7.2+ using -ClientId and -KeyFile outside the checkout.
# The Windows PowerShell monitor uses -Revision. Use -Check to verify access without a push.
using namespace System.Security.Cryptography

[CmdletBinding(DefaultParameterSetName='Check')]
param(
    [Parameter(Mandatory, ParameterSetName='Install')][string] $ClientId,
    [Parameter(Mandatory, ParameterSetName='Install')][string] $KeyFile,
    [Parameter(Mandatory, ParameterSetName='Check')][switch] $Check,
    [Parameter(Mandatory, ParameterSetName='Update')][ValidatePattern('^[a-f0-9]{40}$')][string] $Revision
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Add-Type -AssemblyName System.Security
$local = [Environment]::GetFolderPath('LocalApplicationData')
$path = Join-Path $local 'TizenTubeCobalt\Release\js-app.json'
$repo = 'naoverse06/TizenTubeEnhanced'
$api = 'https://api.github.com'

if ($PSCmdlet.ParameterSetName -eq 'Install') {
    $rsa = [RSA]::Create()
    try {
        $rsa.ImportFromPem([IO.File]::ReadAllText($KeyFile))
        $protected = [ProtectedData]::Protect($rsa.ExportPkcs8PrivateKey(), $null, 'CurrentUser')
        $config = @{ client = $ClientId; key = [Convert]::ToBase64String($protected) }
        $file = [IO.File]::Open($path, 'CreateNew', 'Write', 'None')
        try {
            $file.Write([Text.Encoding]::UTF8.GetBytes(($config | ConvertTo-Json)))
        } finally { $file.Dispose() }
    } finally { $rsa.Dispose() }
    return
}

function ConvertTo-Base64Url([byte[]]$Bytes) {
    return [Convert]::ToBase64String($Bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')
}

$config = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json
$key = [ProtectedData]::Unprotect([Convert]::FromBase64String($config.key), $null, 'CurrentUser')
$now = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
$claims = @{ iat = $now - 60; exp = $now + 300; iss = $config.client } | ConvertTo-Json -Compress
$header = ConvertTo-Base64Url ([Text.Encoding]::UTF8.GetBytes('{"alg":"RS256","typ":"JWT"}'))
$body = $header + '.' + (ConvertTo-Base64Url ([Text.Encoding]::UTF8.GetBytes($claims)))
$cng = [CngKey]::Import($key, [CngKeyBlobFormat]::Pkcs8PrivateBlob)
$rsa = [RSACng]::new($cng)
try {
    $signature = $rsa.SignData([Text.Encoding]::ASCII.GetBytes($body),
                               [HashAlgorithmName]::SHA256, [RSASignaturePadding]::Pkcs1)
} finally {
    $rsa.Dispose()
    $cng.Dispose()
    [Array]::Clear($key, 0, $key.Length)
}

# Keep both credentials inside this process, including on HTTP failures.
$headers = @{ Authorization = "Bearer $body." + (ConvertTo-Base64Url $signature) }
$options = @{ Headers = $headers; TimeoutSec = 30; MaximumRedirection = 0; ContentType = 'application/json' }
$installation = Invoke-RestMethod @options -Uri "$api/repos/$repo/installation"
if ($installation.account.login -cne 'naoverse06' -or $installation.repository_selection -ne 'selected') {
    throw 'Install the private release App on TizenTubeEnhanced alone.'
}
$scope = @{ repositories = @('TizenTubeEnhanced'); permissions = @{ contents = 'write'; workflows = 'write' } }
$access = Invoke-RestMethod @options -Method Post -Uri "$api/app/installations/$($installation.id)/access_tokens" -Body ($scope | ConvertTo-Json)
$headers.Authorization = 'Bearer ' + $access.token
try {
    $dev = Invoke-RestMethod @options -Uri "$api/repos/$repo/git/ref/heads/dev"
    if ($Check) {
        Write-Output "Verified GitHub App $($installation.app_id) for $repo at $($dev.object.sha)"
        return
    }
    if ($dev.object.sha -cne $Revision) { throw 'JS dev changed after validation.' }
    $change = @{ sha = $Revision; force = $false } | ConvertTo-Json
    $updated = Invoke-RestMethod @options -Method Patch -Uri "$api/repos/$repo/git/refs/heads/main" -Body $change
    Write-Output $updated.object.sha
} finally {
    try { $null = Invoke-RestMethod @options -Method Delete -Uri "$api/installation/token" }
    catch { [Console]::Error.WriteLine('Could not revoke the short-lived release token.') }
}
