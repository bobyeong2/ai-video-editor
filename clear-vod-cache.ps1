[CmdletBinding(SupportsShouldProcess)]
param()
$ErrorActionPreference = 'Stop'
$cache = Join-Path $PSScriptRoot 'storage/web-media/vod-cache'
foreach ($folder in (Join-Path $PSScriptRoot 'storage'), $cache) {
    if (-not (Test-Path -LiteralPath $folder)) { return }
    if ((Get-Item -LiteralPath $folder).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "Refusing linked cache directory: $folder"
    }
}
Get-ChildItem -LiteralPath $cache -File | Where-Object {
    $_.Name -match '^chzzk-[0-9]+(?:\.partial)?\.mp4(?:\.lock)?$' -and
    -not ($_.Attributes -band [IO.FileAttributes]::ReparsePoint)
} | ForEach-Object {
    if ($PSCmdlet.ShouldProcess($_.FullName, 'Delete cached VOD file')) {
        Remove-Item -LiteralPath $_.FullName
    }
}
