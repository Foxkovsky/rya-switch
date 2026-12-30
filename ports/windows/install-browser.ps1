# Run from the extracted Windows build. No elevation, browser launch or autostart.
# Remove the registrations with .\install-browser.ps1 -Uninstall before moving it.
[CmdletBinding()]
param([switch]$Uninstall)

$ErrorActionPreference = 'Stop'
$name = 'org.ryaswitch.browser'
$exe = Join-Path $PSScriptRoot 'rya-browser.exe'
$manifest = Join-Path $PSScriptRoot "$name.json"
$origin = 'chrome-extension://omjgelfcnoikbjkkcgmpkphfhaglkmmi/'
$paths = @(
    "Software\Google\Chrome\NativeMessagingHosts\$name"
    "Software\Microsoft\Edge\NativeMessagingHosts\$name"
    "Software\Chromium\NativeMessagingHosts\$name"
)
$user = [Microsoft.Win32.Registry]::CurrentUser

# Recognize manifests from this build directory, including earlier installations.
# Never replace an unrelated file or follow a reparse point during removal.
function Test-RyaManifest {
    if (!(Test-Path -LiteralPath $manifest)) { return $false }
    $item = Get-Item -LiteralPath $manifest -Force
    if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Unexpected host manifest path: $manifest"
    }
    $raw = [IO.File]::ReadAllText($manifest)
    if (!$raw.TrimStart().StartsWith('{')) { throw "Invalid host manifest: $manifest" }
    $data = $raw | ConvertFrom-Json
    if ($data.name -isnot [string] -or $data.name -cne $name -or
        $data.type -isnot [string] -or $data.type -cne 'stdio' -or
        $data.path -isnot [string] -or $data.path -ine $exe -or
        $data.allowed_origins -isnot [array] -or $data.allowed_origins.Count -ne 1 -or
        $data.allowed_origins[0] -isnot [string] -or
        $data.allowed_origins[0] -cne $origin) {
        throw "The host manifest does not belong to this copy: $manifest"
    }
    return $true
}

function Get-RyaRegistration([Microsoft.Win32.RegistryKey]$Key) {
    if ($Key.GetValueNames() -notcontains '') { return 'Absent' }
    if ($Key.GetValueKind('') -eq [Microsoft.Win32.RegistryValueKind]::String -and
        $Key.GetValue('') -ieq $manifest) { return 'Ours' }
    return 'Other'
}

function Remove-RyaRegistration([string]$Path, [bool]$RemoveEmptyKey) {
    $key = $user.OpenSubKey($Path, $true)
    if ($null -eq $key) { return }
    try {
        $owner = Get-RyaRegistration $key
        if ($owner -eq 'Other') { return }
        if ($owner -eq 'Ours') { $key.DeleteValue('') }
        $empty = ($key.ValueCount -eq 0 -and $key.SubKeyCount -eq 0)
    } finally {
        $key.Dispose()
    }
    if ($RemoveEmptyKey -and $empty) { $user.DeleteSubKey($Path, $false) }
}

$hasManifest = Test-RyaManifest
if ($Uninstall) {
    foreach ($path in $paths) {
        $key = $user.OpenSubKey($path)
        if ($null -eq $key) { continue }
        try { $ours = (Get-RyaRegistration $key) -eq 'Ours' }
        finally { $key.Dispose() }
        if ($ours) { Remove-RyaRegistration $path $true }
    }
    if ($hasManifest -and (Test-RyaManifest)) {
        Remove-Item -LiteralPath $manifest
    }
    Write-Output 'Native host unregistered. Remove the extension in your browser too.'
    return
}

if (!(Test-Path -LiteralPath $exe -PathType Leaf) -or
    !(Test-Path -LiteralPath (Join-Path $PSScriptRoot 'browser\manifest.json') -PathType Leaf)) {
    throw 'Extract the complete Windows build first.'
}
$missing = @()
foreach ($path in $paths) {
    $key = $user.OpenSubKey($path)
    if ($null -eq $key) {
        $missing += $path
        continue
    }
    try {
        $owner = Get-RyaRegistration $key
        if ($owner -eq 'Other') {
            throw 'A different copy is registered. Uninstall that copy first.'
        }
        if ($owner -eq 'Absent') { $missing += $path }
    } finally {
        $key.Dispose()
    }
}
$json = [ordered]@{
    name = $name
    description = 'RYA Switch browser bridge'
    path = $exe
    type = 'stdio'
    allowed_origins = @($origin)
} | ConvertTo-Json
$createdFile = $false
$written = $false
$changed = @{}
try {
    if (!$hasManifest) {
        $bytes = [Text.Encoding]::UTF8.GetBytes($json)
        $file = [IO.File]::Open($manifest, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
        $createdFile = $true
        try { $file.Write($bytes, 0, $bytes.Length) }
        finally { $file.Dispose() }
        $written = $true
    }
    foreach ($path in $missing) {
        $key = $user.OpenSubKey($path, $true)
        $created = $null -eq $key
        if ($created) { $key = $user.CreateSubKey($path) }
        try {
            $owner = Get-RyaRegistration $key
            if ($owner -eq 'Ours') { continue }
            if ($owner -eq 'Other') { throw "Registration changed during installation: $path" }
            $changed[$path] = $created
            $key.SetValue('', $manifest, [Microsoft.Win32.RegistryValueKind]::String)
        } finally {
            $key.Dispose()
        }
    }
} catch {
    $failure = $_
    $rolledBack = $true
    foreach ($path in $changed.Keys) {
        try { Remove-RyaRegistration $path ($changed[$path]) }
        catch {
            $rolledBack = $false
            Write-Warning "Could not roll back HKCU\$path. Run -Uninstall after checking permissions."
        }
    }
    if ($createdFile -and $rolledBack -and [IO.File]::Exists($manifest) -and
        (!$written -or [IO.File]::ReadAllText($manifest) -ceq $json)) {
        Remove-Item -LiteralPath $manifest
    }
    throw $failure
}
Write-Output 'Native host registered for this user. Load the unpacked browser folder manually.'
