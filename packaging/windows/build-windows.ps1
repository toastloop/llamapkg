param(
    [string]$Version = "",
    [string]$OutDir = "dist-windows",
    [switch]$SkipInstaller
)

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Resolve-Path (Join-Path $ScriptDir "..\..")
Set-Location $RepoRoot

if (-not $Version) {
    $Version = python -c "import tomllib; print(tomllib.load(open('pyproject.toml','rb'))['project']['version'])"
}
$Version = $Version.Trim()

$BuildDir = Join-Path $RepoRoot "build-win"
if (Test-Path $BuildDir) { Remove-Item -Recurse -Force $BuildDir }
New-Item -ItemType Directory -Path $BuildDir | Out-Null

$OutPath = if ([System.IO.Path]::IsPathRooted($OutDir)) { $OutDir } else { Join-Path $RepoRoot $OutDir }
New-Item -ItemType Directory -Force -Path $OutPath | Out-Null

$IconPath = Join-Path $BuildDir "LlamaPkg.ico"
python packaging/pyinstaller/render_icons.py `
    --svg assets/io.github.toastloop.LlamaPkg.svg `
    --ico $IconPath

$UiAssetsSrc = Join-Path $RepoRoot "src\llamapkg\ui\assets"
$AppIconSvg = Join-Path $RepoRoot "assets\io.github.toastloop.LlamaPkg.svg"
$SrcDir = Join-Path $RepoRoot "src"
$EntryScript = Join-Path $RepoRoot "packaging\pyinstaller\llamapkg_entry.py"

Write-Host "Building LlamaPkg v$Version for Windows x64..."
python -m PyInstaller `
    --noconfirm `
    --clean `
    --onedir `
    --windowed `
    --name LlamaPkg `
    --icon $IconPath `
    --paths $SrcDir `
    --add-data "$UiAssetsSrc;llamapkg/ui/assets" `
    --add-data "$AppIconSvg;assets" `
    --hidden-import llamapkg.ui.qt_app `
    --hidden-import PyQt6.QtSvg `
    --exclude-module gi `
    --exclude-module tkinter `
    --distpath (Join-Path $BuildDir "dist") `
    --workpath (Join-Path $BuildDir "work") `
    --specpath $BuildDir `
    $EntryScript
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed with exit code $LASTEXITCODE"
}

$BundleDir = Join-Path $BuildDir "dist\LlamaPkg"
Copy-Item -Path (Join-Path $RepoRoot "LICENSE") -Destination $BundleDir
Copy-Item -Path (Join-Path $RepoRoot "README.md") -Destination $BundleDir

# Portable ZIP archive
$ZipOut = Join-Path $OutPath "LlamaPkg-$Version-windows-x64.zip"
if (Test-Path $ZipOut) { Remove-Item -Force $ZipOut }
Compress-Archive -Path $BundleDir -DestinationPath $ZipOut -CompressionLevel Optimal
Write-Host "Built portable ZIP: $ZipOut"

# Native Inno Setup .exe installer (if iscc is available)
if (-not $SkipInstaller) {
    $Iscc = Get-Command "iscc" -ErrorAction SilentlyContinue
    if (-not $Iscc) {
        $DefaultIscc = "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
        if (Test-Path $DefaultIscc) { $Iscc = $DefaultIscc }
    } else {
        $Iscc = $Iscc.Source
    }

    if ($Iscc) {
        & $Iscc `
            "/DAppVersion=$Version" `
            "/DSourceDir=$BundleDir" `
            "/DOutputDir=$OutPath" `
            "/DIconFile=$IconPath" `
            "packaging/windows/llamapkg.iss"
        if ($LASTEXITCODE -ne 0) {
            throw "Inno Setup (ISCC) failed with exit code $LASTEXITCODE"
        }
        Write-Host "Built Windows installer in $OutPath"
    } else {
        Write-Warning "Inno Setup (ISCC.exe) not found; skipping .exe installer."
    }
}
