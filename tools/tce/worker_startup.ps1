#requires -Version 5.1
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.

[CmdletBinding()]
param(
    [ValidateSet('Install', 'Status', 'Remove')][string] $Action = 'Status',
    [switch] $Publish
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ($Publish -and $Action -ne 'Install') { throw 'Use -Publish only with -Action Install.' }
$startup = [Environment]::GetFolderPath('Startup')
$local = [Environment]::GetFolderPath('LocalApplicationData')
if (!$startup -or !$local) { throw 'The Windows user folders are unavailable.' }
$directory = Join-Path $local 'TizenTubeCobalt\ReleaseWorker'
$config = Join-Path $directory 'startup.json'
$launcher = Join-Path $directory 'worker_startup.py'
$link = Join-Path $startup 'TizenTube Cobalt Enhanced - Release monitor.lnk'
$files = @('worker_startup.py', 'release_worker.py', 'promote_js.ps1', 'build_both.py',
           'plan_release.py', 'release_history.py', 'prepare_release.py', 'sign_distribution.ps1')
$arguments = '-I -B "' + $launcher + '"'
$shell = New-Object -ComObject WScript.Shell
$registered = Test-Path -LiteralPath $link
if ($registered) {
    $shortcut = $shell.CreateShortcut($link)
    if ($shortcut.Arguments -ne $arguments -or !(Test-Path -LiteralPath $config)) {
        throw 'Another startup entry already uses this name.'
    }
}

if ($Action -eq 'Remove') {
    if ($registered) {
        Remove-Item -LiteralPath $link
        Remove-Item -LiteralPath $config
    }
    Write-Output 'Startup disabled. Logs and release history are retained.'
    return
}

if ($Action -eq 'Install') {
    $python = (Get-Command python.exe -CommandType Application | Select-Object -First 1).Source
    $pythonw = Join-Path (Split-Path -Parent $python) 'pythonw.exe'
    if (!(Test-Path -LiteralPath $pythonw)) { throw 'Install Windows Python including pythonw.exe.' }
    & $python -I -B -c 'import sys; sys.exit(sys.version_info < (3, 11))'
    if ($LASTEXITCODE) { throw 'Python 3.11 or later is required.' }
    $project = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
    if (!(Test-Path -LiteralPath (Join-Path $project 'cobalt\android\BUILD.gn'))) {
        throw 'Install from the APK project.'
    }
    if ((Test-Path -LiteralPath $directory) -and
        ((Get-Item -LiteralPath $directory).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'The monitor folder must be a regular directory.'
    }
    [void][IO.Directory]::CreateDirectory($directory)
    foreach ($name in $files) {
        Copy-Item -LiteralPath (Join-Path $PSScriptRoot $name) -Destination $directory
    }
    $settings = @{ project = $project; publish = $Publish.IsPresent; installation = [guid]::NewGuid().ToString() }
    [IO.File]::WriteAllText($config, ($settings | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
    $shortcut = $shell.CreateShortcut($link)
    $shortcut.TargetPath = $pythonw
    $shortcut.Arguments = $arguments
    $shortcut.WorkingDirectory = $directory
    $shortcut.Description = 'Monitor verified TizenTube Cobalt Enhanced release requests at sign-in'
    $shortcut.Save()
    $registered = Test-Path -LiteralPath $link
    if (!$registered) { throw 'Failed to register the sign-in shortcut.' }
}

if (!$registered) { Write-Output 'Startup not registered.'; return }
$shortcut = $shell.CreateShortcut($link)
$settings = Get-Content -Raw -Encoding UTF8 -LiteralPath $config | ConvertFrom-Json
$changed = foreach ($name in $files) {
    $installed = Join-Path $directory $name
    if (!(Test-Path -LiteralPath $installed -PathType Leaf) -or
        (Get-FileHash -LiteralPath $installed).Hash -ne
        (Get-FileHash -LiteralPath (Join-Path $PSScriptRoot $name)).Hash) { $name }
}
[pscustomobject]@{
    Registered = $registered
    Publish = $settings.publish
    ValidShortcut = (Test-Path -LiteralPath $shortcut.TargetPath) -and
        $shortcut.Arguments -eq $arguments -and $shortcut.WorkingDirectory -eq $directory
    ChangedSinceInstall = @($changed).Count
    Log = Join-Path $directory 'monitor.log'
}
