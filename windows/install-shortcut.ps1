# Sukuria JARVIS nuorodas su ikona: darbalaukyje, Start meniu (Ctrl+Alt+J) ir, jei norite, paleidima kartu su Windows.
# Paleidimas: dukart spustelekite install-shortcut.bat Jarvio aplanke. Kartoti galima kiek norite (nuorodos perrasomos).
param([switch]$Startup, [switch]$NoStartup, [string]$Hotkey = "CTRL+ALT+J")
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$bat = Join-Path $root "jarvis.bat"
$icon = Join-Path $PSScriptRoot "jarvis.ico"
$cmd = Join-Path $env:SystemRoot "System32\cmd.exe"
$shell = New-Object -ComObject WScript.Shell

function New-JarvisShortcut([string]$path, [string]$hotkey = "") {
    $s = $shell.CreateShortcut($path)
    # Per cmd.exe, o ne tiesiai i .bat: tokia nuoroda galima prisegti prie uzduociu juostos.
    $s.TargetPath = $cmd
    $s.Arguments = "/c `"`"$bat`"`""
    $s.WorkingDirectory = $root
    $s.IconLocation = "$icon,0"
    $s.Description = "JARVIS - paleisti arba atidaryti HUD"
    $s.WindowStyle = 7  # konsole sumazinta, matosi tik HUD
    if ($hotkey) { $s.Hotkey = $hotkey }
    $s.Save()
    Write-Host "  + $path"
}

Write-Host ""
Write-Host "  J.A.R.V.I.S. nuorodos" -ForegroundColor Cyan
Write-Host ""

$desktop = [Environment]::GetFolderPath("Desktop")
$programs = [Environment]::GetFolderPath("Programs")
$startupDir = [Environment]::GetFolderPath("Startup")

New-JarvisShortcut (Join-Path $desktop "JARVIS.lnk")
New-JarvisShortcut (Join-Path $programs "JARVIS.lnk") $Hotkey

$startupLnk = Join-Path $startupDir "Jarvis.lnk"
if (-not $Startup -and -not $NoStartup) {
    if (Test-Path $startupLnk) { $Startup = $true }  # jau buvo ijungta: tik atnaujiname ikona
    else {
        $answer = Read-Host "  Paleisti Jarvi kartu su Windows? (T/N)"
        $Startup = $answer -match '^\s*[TtYy]'
    }
}
if ($Startup) { New-JarvisShortcut $startupLnk }
elseif ($NoStartup -and (Test-Path $startupLnk)) { Remove-Item $startupLnk; Write-Host "  - $startupLnk" }

Write-Host ""
Write-Host "  Paruosta! JARVIS paleidziamas:" -ForegroundColor Green
Write-Host "    * darbalaukio ikona JARVIS"
Write-Host "    * Start meniu: parasykite 'jarvis' (ten desiniu peles mygtuku -> Prisegti prie uzduociu juostos)"
Write-Host "    * klavisais $($Hotkey.Replace('CTRL','Ctrl').Replace('ALT','Alt'))"
Write-Host "  Jei Jarvis jau veikia, ta pati nuoroda tiesiog atidaro HUD langa."
Write-Host ""
