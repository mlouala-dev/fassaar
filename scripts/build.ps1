[CmdletBinding()]
param([string]$Python = 'python', [ValidatePattern('^[a-zA-Z0-9_-]+$')][string]$OutputName = 'output')

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$configuration = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'build.json') | ConvertFrom-Json
$lexicon = Join-Path $root 'fassaar_engine/rsc/lexicon.sqlite'
if (-not (Test-Path -LiteralPath $lexicon -PathType Leaf) -or (Get-Item -LiteralPath $lexicon).Length -lt 4096) {
    throw 'The SQLite lexicon is missing. Run git lfs pull --include="fassaar_engine/rsc/lexicon.sqlite".'
}

$output = Join-Path $root $OutputName
$target = Join-Path $output 'Fassaar'
$build = Join-Path $output '_build'
$work = Join-Path $build 'work'
$spec = Join-Path $build 'spec'
$cache = Join-Path $build 'cache'
foreach ($directory in @($output, $target, $build, $work, $spec, $cache)) {
    if (Test-Path -LiteralPath $directory) {
        $existing = Get-Item -LiteralPath $directory -Force
        if (-not $existing.PSIsContainer -or ($existing.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "Build directories must be ordinary directories. Check $directory."
        }
    }
}

$arguments = @('--name', 'Fassaar', '--distpath', $output, '--workpath', $work, '--specpath', $spec)
foreach ($option in $configuration.pyinstallerOptions) {
    $value = $option.value
    switch ($option.optionDest) {
        'filenames' { $entry = (Resolve-Path -LiteralPath (Join-Path $root $value)).Path }
        'icon_file' { $arguments += @('--icon', (Resolve-Path -LiteralPath (Join-Path $root $value)).Path) }
        'onefile' { $arguments += $(if ($value) { '--onefile' } else { '--onedir' }) }
        'console' { $arguments += $(if ($value) { '--console' } else { '--windowed' }) }
        'clean_build' { if ($value) { $arguments += '--clean' } }
        'excludes' { $arguments += @('--exclude-module', $value) }
        'datas' {
            $source, $destination = $value -split ';', 2
            $absoluteSource = (Resolve-Path -LiteralPath (Join-Path $root $source)).Path
            $arguments += @('--add-data', "$absoluteSource;$destination")
        }
        default {
            $flag = '--' + $option.optionDest.Replace('_', '-')
            if ($value -is [bool]) {
                if ($value) { $arguments += $flag }
            }
            else {
                $arguments += @($flag, $value)
            }
        }
    }
}

$previousCache = $env:PYINSTALLER_CONFIG_DIR
try {
    $env:PYINSTALLER_CONFIG_DIR = $cache
    & $Python -B -m PyInstaller @arguments $entry
    if ($LASTEXITCODE) { throw "PyInstaller exited with code $LASTEXITCODE." }
    Get-Item -LiteralPath (Join-Path $target 'Fassaar.exe')
}
finally {
    $env:PYINSTALLER_CONFIG_DIR = $previousCache
}
