[CmdletBinding()]
param(
    [string] $Destination = [Environment]::GetFolderPath('DesktopDirectory'),
    [switch] $ControlPanel
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$icon = Join-Path $root 'building-workbench-next\static\brand\zhuhou.ico'
$entry = if ($ControlPanel) { 'Workbench Control Panel.cmd' } else { 'Start Workbench.cmd' }
$label = if ($ControlPanel) { '筑候 控制面板' } else { '筑候' }
$target = Join-Path $root $entry
if ([string]::IsNullOrWhiteSpace($Destination) -or -not (Test-Path -LiteralPath $Destination -PathType Container)) {
    throw '找不到目标文件夹。可以从安装目录直接启动工作台。'
}
foreach ($file in @($icon, $target)) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "缺少文件 $file" }
}
$link = Join-Path (Get-Item -LiteralPath $Destination).FullName ($label + '.lnk')
if (Test-Path -LiteralPath $link) { throw "已保留同名快捷方式 $link" }
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($link)
$shortcut.TargetPath = $target
$shortcut.WorkingDirectory = $root
$shortcut.IconLocation = $icon + ',0'
$shortcut.Description = $label + ' · Building Thermal Environment Workbench'
$shortcut.Save()
$check = $shell.CreateShortcut($link)
if ($check.TargetPath -ne $target -or $check.IconLocation -ne ($icon + ',0')) { throw '快捷方式的路径或图标需要核对。' }
Write-Output "已创建 $link"
