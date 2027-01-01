$ErrorActionPreference = "Stop"

$project = $PSScriptRoot
$bat = Join-Path $project "launch_duplicate_checker.bat"
$desktop = [Environment]::GetFolderPath("Desktop")
$startMenu = Join-Path ([Environment]::GetFolderPath("StartMenu")) "Programs"

$shell = New-Object -ComObject WScript.Shell
foreach ($linkPath in @((Join-Path $desktop "Duplicate Checker.lnk"), (Join-Path $startMenu "Duplicate Checker.lnk"))) {
    $shortcut = $shell.CreateShortcut($linkPath)
    $shortcut.TargetPath = $bat
    $shortcut.WorkingDirectory = $project
    $shortcut.Description = "Find and move exact duplicate files and folders"
    $shortcut.Save()
}

Write-Host "Installed Desktop and Start menu shortcuts."
