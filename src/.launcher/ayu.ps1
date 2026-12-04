[CmdletBinding()]
param(
    [string]$ProjectRoot,
    [string]$TargetBatch,
    [string]$RequirementsFile,
    [string]$VenvDirectory = '.venv',
    [string]$BannerDirectory,

    # Used when creating a new virtual environment.
    [string]$PythonCommand,

    [ValidateSet('Auto', 'Cyber', 'Matrix', 'Amber', 'Light')]
    [string]$Theme = 'Auto',

    [ValidateSet('Cycle', 'Random', 'First')]
    [string]$BannerMode = 'Cycle',

    [switch]$Ascii,
    [switch]$NoColor,
    [switch]$NoClear,
    [switch]$NoWt,
    [switch]$InWt,
    [switch]$Tabs,
    [switch]$SeparateWindows,
    [switch]$NoTabs,

    # Safeswitch flags: controls automatic zombie cleanup before launching daemons
    [switch]$NoClean,
    [switch]$NoCleanZombies,
    [switch]$KeepZombies,
    [switch]$CleanZombies,

    # Skips installation; pip check still runs.
    [switch]$SkipDependencies,

    # Skips local AI model verification/download during boot.
    [switch]$SkipModels,

    # Prepares and validates the environment without launching the batch.
    [switch]$SetupOnly,

    # Remaining CLI arguments forwarded to AYU Orchestrator (doctor, status, start, etc.)
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$RemainingArgs
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

# Native exit codes are checked explicitly.
$PSNativeCommandUseErrorActionPreference = $false

$script:Utf8 = [System.Text.UTF8Encoding]::new($false)
$script:StateWriteFailed = $false
$script:BootLogFile = $null

$redirected = $false
try {
    $redirected = [Console]::IsOutputRedirected
} catch {}

$script:UseColor = -not (
    $NoColor -or
    $redirected -or
    -not [string]::IsNullOrEmpty($env:NO_COLOR) -or
    $env:TERM -eq 'dumb'
)

$script:UseAscii = (
    $Ascii -or
    $redirected -or
    $env:TERM -eq 'dumb'
)

# ---------------------------------------------------------------------------
# IDE detection and font state
# ---------------------------------------------------------------------------
# IDE terminals (xterm.js / Chromium canvas) ignore Win32 console font APIs.
# We detect them to route typography: MonospaceCaps glyphs inside IDEs,
# Orbitron TTF in standalone conhost.exe windows.
$script:IsInsideIde = (
    -not [string]::IsNullOrEmpty($env:VSCODE_PID) -or
    -not [string]::IsNullOrEmpty($env:TERM_PROGRAM) -or
    -not [string]::IsNullOrEmpty($env:ANTIGRAVITY_PID) -or
    -not [string]::IsNullOrEmpty($env:CURSOR_PID) -or
    -not [string]::IsNullOrEmpty($env:WINDSURF_PID) -or
    -not [string]::IsNullOrEmpty($env:IDEA_INITIAL_DIRECTORY) -or
    -not [string]::IsNullOrEmpty($env:PYCHARM_VM_OPTIONS) -or
    $env:TERMINAL_EMULATOR -eq 'JetBrains-JediTerm'
)

$script:OrbitronLoaded = $false
$script:OriginalFontName = $null
$script:OriginalFontSize = [int16]0
$script:FontFilePath = $null

if ($Theme -eq 'Auto') {
    $Theme = 'Cyber'

    try {
        $background = [string]$Host.UI.RawUI.BackgroundColor

        if ($background -in @('White', 'Gray', 'Yellow')) {
            $Theme = 'Light'
        }
    } catch {}
}

$palettes = @{
    Cyber = @{
        Accent = 'Cyan';    Info  = 'Magenta'; Text  = 'White'
        Muted  = 'Gray';    Good  = 'Green';   Warn  = 'Yellow'
        Error  = 'Red'
    }

    Matrix = @{
        Accent = 'Green';   Info  = 'Cyan';    Text  = 'White'
        Muted  = 'Gray';    Good  = 'Green';   Warn  = 'Yellow'
        Error  = 'Red'
    }

    Amber = @{
        Accent = 'Yellow';  Info  = 'White';   Text  = 'Gray'
        Muted  = 'Gray';    Good  = 'Green';   Warn  = 'Yellow'
        Error  = 'Red'
    }

    Light = @{
        Accent = 'DarkBlue'; Info = 'DarkCyan'; Text = 'Black'
        Muted  = 'DarkGray'; Good = 'DarkGreen'
        Warn   = 'DarkMagenta'; Error = 'DarkRed'
    }
}

$script:Palette = $palettes[$Theme]

# All styles use the same letter definitions, so every banner reads AYU.
$script:BuiltinStyles = @(
    @{
        Type     = 'Builtin'
        Name     = 'NEURAL GRID'
        Ink      = [string][char]0x2588
        AsciiInk = '#'
    },
    @{
        Type     = 'Builtin'
        Name     = 'QUANTUM CORE'
        Ink      = [string][char]0x2593
        AsciiInk = '@'
    },
    @{
        Type     = 'Builtin'
        Name     = 'SYNTHETIC WAVE'
        Ink      = [string][char]0x2592
        AsciiInk = '*'
    },
    @{
        Type     = 'Builtin'
        Name     = 'STEALTH TERMINAL'
        Ink      = '#'
        AsciiInk = '#'
    },
    @{
        Type     = 'Builtin'
        Name     = 'VECTOR ARRAY'
        Ink      = '+'
        AsciiInk = '+'
    }
)

$script:BannerStyles = @()

function Write-Ui {
    param(
        [AllowEmptyString()]
        [string]$Text = '',

        [string]$Role = 'Text'
    )

    if ($script:UseColor) {
        Write-Host $Text -ForegroundColor $script:Palette[$Role]
    } else {
        Write-Host $Text
    }

    if ($script:BootLogFile) {
        try {
            $plain = $Text -replace '\x1b\[[0-9;]*[a-zA-Z]', ''
            [System.IO.File]::AppendAllText($script:BootLogFile, "$plain`r`n", $script:Utf8)
        } catch {}
    }
}

function ConvertTo-MonospaceCaps {
    param([string]$Text)

    if ([string]::IsNullOrEmpty($Text) -or $Ascii) {
        return $Text
    }

    $chars = foreach ($ch in $Text.ToCharArray()) {
        $code = [int][char]$ch
        if ($code -ge 65 -and $code -le 90) { # A-Z
            [char]::ConvertFromUtf32(0x1D670 + ($code - 65))
        } elseif ($code -ge 97 -and $code -le 122) { # a-z -> Monospace Caps
            [char]::ConvertFromUtf32(0x1D670 + ($code - 97))
        } elseif ($code -ge 48 -and $code -le 57) { # 0-9
            [char]::ConvertFromUtf32(0x1D7F6 + ($code - 48))
        } else {
            $ch
        }
    }

    return -join $chars
}

function Initialize-ConsoleTypography {
    param([string]$ResolvedRoot)

    if ($script:IsInsideIde -or $redirected) {
        return
    }

    try {
        if (-not ('AyuConsoleFont' -as [type])) {
            $pinvoke = @"
using System;
using System.Runtime.InteropServices;

public class AyuConsoleFont {
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct CONSOLE_FONT_INFO_EX {
        public uint cbSize;
        public uint nFont;
        public short dwFontSizeX;
        public short dwFontSizeY;
        public int FontFamily;
        public int FontWeight;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)]
        public string FaceName;
    }

    [DllImport("gdi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    public static extern int AddFontResourceEx(string lpszFilename, uint fl, IntPtr pdv);

    [DllImport("gdi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    public static extern bool RemoveFontResourceEx(string lpszFilename, uint fl, IntPtr pdv);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool GetCurrentConsoleFontEx(IntPtr hConsoleOutput, bool bMaximumWindow, ref CONSOLE_FONT_INFO_EX lpConsoleCurrentFontEx);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool SetCurrentConsoleFontEx(IntPtr hConsoleOutput, bool bMaximumWindow, ref CONSOLE_FONT_INFO_EX lpConsoleCurrentFontEx);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern IntPtr GetStdHandle(int nStdHandle);
}
"@
            Add-Type -TypeDefinition $pinvoke -ErrorAction Stop
        }

        $candidates = @(
            (Join-Path $ResolvedRoot 'assets\fonts\Orbitron-Bold.ttf'),
            (Join-Path $ResolvedRoot 'assets\fonts\Orbitron.ttf')
        )
        if (-not [string]::IsNullOrWhiteSpace($PSScriptRoot)) {
            $candidates += (Join-Path $PSScriptRoot 'assets\fonts\Orbitron-Bold.ttf')
        }

        $target = $null
        foreach ($c in $candidates) {
            if (Test-Path -LiteralPath $c -PathType Leaf) {
                $target = (Resolve-Path -LiteralPath $c).Path
                break
            }
        }

        if ($null -ne $target) {
            # 0x10 = FR_PRIVATE (process-scoped in-memory font load, no admin elevation required)
            $added = [AyuConsoleFont]::AddFontResourceEx($target, 0x10, [IntPtr]::Zero)
            if ($added -gt 0) {
                $script:OrbitronLoaded = $true
                $script:FontFilePath = $target

                $hOut = [AyuConsoleFont]::GetStdHandle(-11) # STD_OUTPUT_HANDLE
                if ($hOut -ne [IntPtr]::Zero -and $hOut.ToInt64() -ne -1) {
                    $current = New-Object AyuConsoleFont+CONSOLE_FONT_INFO_EX
                    $current.cbSize = [System.Runtime.InteropServices.Marshal]::SizeOf($current)

                    if ([AyuConsoleFont]::GetCurrentConsoleFontEx($hOut, $false, [ref]$current)) {
                        $script:OriginalFontName = $current.FaceName
                        $script:OriginalFontSize = $current.dwFontSizeY

                        $newFont = New-Object AyuConsoleFont+CONSOLE_FONT_INFO_EX
                        $newFont.cbSize = [System.Runtime.InteropServices.Marshal]::SizeOf($newFont)
                        $newFont.FaceName = 'Orbitron'
                        $newFont.FontWeight = 700
                        $newFont.dwFontSizeY = if ($current.dwFontSizeY -gt 0) { $current.dwFontSizeY } else { [int16]16 }
                        $newFont.dwFontSizeX = [int16]0

                        [AyuConsoleFont]::SetCurrentConsoleFontEx($hOut, $false, [ref]$newFont) | Out-Null
                    }
                }
            }
        }
    } catch {
        # Safe fallback: do not disrupt launcher execution if console font cannot be altered
    }
}

function Restore-ConsoleTypography {
    try {
        if (-not [string]::IsNullOrEmpty($script:OriginalFontName) -and ('AyuConsoleFont' -as [type])) {
            $hOut = [AyuConsoleFont]::GetStdHandle(-11)
            if ($hOut -ne [IntPtr]::Zero -and $hOut.ToInt64() -ne -1) {
                $restore = New-Object AyuConsoleFont+CONSOLE_FONT_INFO_EX
                $restore.cbSize = [System.Runtime.InteropServices.Marshal]::SizeOf($restore)
                $restore.FaceName = $script:OriginalFontName
                $restore.dwFontSizeY = $script:OriginalFontSize
                $restore.dwFontSizeX = [int16]0
                [AyuConsoleFont]::SetCurrentConsoleFontEx($hOut, $false, [ref]$restore) | Out-Null
            }
        }
    } catch {}

    try {
        if ($script:OrbitronLoaded -and $null -ne $script:FontFilePath -and ('AyuConsoleFont' -as [type])) {
            [AyuConsoleFont]::RemoveFontResourceEx($script:FontFilePath, 0x10, [IntPtr]::Zero) | Out-Null
        }
    } catch {}
}

function Write-Status {
    param(
        [string]$Message,

        [ValidateSet('Info', 'Good', 'Warn', 'Error', 'Muted')]
        [string]$Level = 'Info'
    )

    $labels = @{
        Info  = 'INFO'
        Good  = ' OK '
        Warn  = 'WARN'
        Error = 'FAIL'
        Muted = ' -- '
    }

    $timeStr = Get-Date -Format 'HH:mm:ss'
    $levelTag = $labels[$Level]

    if (-not $Ascii) {
        $timeStr = ConvertTo-MonospaceCaps $timeStr
        $levelTag = ConvertTo-MonospaceCaps $levelTag
    }

    $line = '[{0}] [{1}] {2}' -f $timeStr, $levelTag, $Message

    Write-Ui $line $Level
}

function Initialize-BannerCatalog {
    param(
        [string]$ResolvedRoot,
        [string]$ExplicitBannerDir
    )

    $catalog = [System.Collections.Generic.List[hashtable]]::new()
    $loadedPaths = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)

    # 1. Add default built-in banners
    foreach ($style in $script:BuiltinStyles) {
        $catalog.Add($style)
    }

    # 2. Check candidate directories
    $searchDirectories = @()

    if (-not [string]::IsNullOrWhiteSpace($ExplicitBannerDir)) {
        $searchDirectories += (Resolve-ProjectPath $ExplicitBannerDir $ResolvedRoot)
    }

    $candidatePaths = @(
        'assets\banners',
        'assets\banner',
        'banners',
        'banner'
    )

    foreach ($rel in $candidatePaths) {
        $searchDirectories += (Join-Path $ResolvedRoot $rel)
        if (-not [string]::IsNullOrWhiteSpace($PSScriptRoot)) {
            $searchDirectories += (Join-Path $PSScriptRoot $rel)
        }
    }

    $foundDirectories = @($searchDirectories | Where-Object { Test-Path -LiteralPath $_ -PathType Container } | Select-Object -Unique)

    # 3. Discover and load all .ban files safely
    foreach ($dir in $foundDirectories) {
        $banFiles = Get-ChildItem -LiteralPath $dir -Filter '*.ban' -File -Recurse | Sort-Object Name

        foreach ($file in $banFiles) {
            if ($loadedPaths.Contains($file.FullName)) {
                continue
            }

            try {
                $rawContent = [System.IO.File]::ReadAllText($file.FullName, [System.Text.Encoding]::UTF8)
                $cleanLines = @($rawContent -split "`r?\n")

                while ($cleanLines.Count -gt 0 -and [string]::IsNullOrWhiteSpace($cleanLines[0])) {
                    $cleanLines = $cleanLines[1..($cleanLines.Count - 1)]
                }
                while ($cleanLines.Count -gt 0 -and [string]::IsNullOrWhiteSpace($cleanLines[-1])) {
                    $cleanLines = $cleanLines[0..($cleanLines.Count - 2)]
                }

                if ($cleanLines.Count -gt 0) {
                    $loadedPaths.Add($file.FullName) | Out-Null
                    $catalog.Add(@{
                        Type  = 'RawFile'
                        Name  = $file.BaseName.ToUpperInvariant()
                        Lines = $cleanLines
                        Path  = $file.FullName
                    })
                }
            } catch {}
        }
    }

    $script:BannerStyles = $catalog.ToArray()
}

function Show-Banner {
    param([int]$Index)

    if (-not $NoClear -and -not $redirected) {
        try {
            Clear-Host -ErrorAction Stop
        } catch {}
    }

    $width = 80

    try {
        $measuredWidth = [int]$Host.UI.RawUI.WindowSize.Width
        if ($measuredWidth -gt 0) {
            $width = $measuredWidth
        }
    } catch {}

    $ruleWidth = [math]::Max(1, [math]::Min(76, $width - 1))
    $style = $script:BannerStyles[$Index]

    $ruleCharacter = [string][char]0x2500
    if ($script:UseAscii) {
        $ruleCharacter = '-'
    }

    Write-Ui ''

    if ($style.Type -eq 'RawFile') {
        $lines = $style.Lines
        $maxLen = 0
        foreach ($line in $lines) {
            if ($line.Length -gt $maxLen) { $maxLen = $line.Length }
        }

        $padding = [int][math]::Floor([math]::Max(0, ($ruleWidth - $maxLen) / 2))
        $padSpace = ' ' * $padding
        $roles = @('Accent', 'Info', 'Text')

        for ($i = 0; $i -lt $lines.Count; $i++) {
            $renderedLine = if ($padding -gt 0) { $padSpace + $lines[$i] } else { $lines[$i] }
            Write-Ui $renderedLine $roles[$i % $roles.Count]
        }
    } else {
        $glyphs = @{
            A = @(
                '01110', '11011', '11011', '11111',
                '11011', '11011', '11011'
            )

            Y = @(
                '11011', '11011', '11011', '01110',
                '00100', '00100', '00100'
            )

            U = @(
                '11011', '11011', '11011', '11011',
                '11011', '11011', '01110'
            )
        }

        $ink = $style.Ink
        if ($script:UseAscii) {
            $ink = $style.AsciiInk
        }

        if ($ruleWidth -lt 19) {
            Write-Ui 'AYU' 'Accent'
        } else {
            $scale = 1
            if ($ruleWidth -ge 38) {
                $scale = 2
            }

            $roles = @('Accent', 'Info', 'Text')

            for ($row = 0; $row -lt $glyphs.A.Count; $row++) {
                $parts = foreach ($letter in @('A', 'Y', 'U')) {
                    $glyphs[$letter][$row].
                        Replace('1', ($ink * $scale)).
                        Replace('0', (' ' * $scale))
                }

                $line = $parts -join (' ' * (2 * $scale))
                $padding = [int][math]::Floor(
                    [math]::Max(0, ($ruleWidth - $line.Length) / 2)
                )

                Write-Ui (
                    (' ' * $padding) + $line
                ) $roles[$row % $roles.Count]
            }
        }
    }

    Write-Ui ''
    Write-Ui ($ruleCharacter * $ruleWidth) 'Muted'

    $bannerTitle = 'A.Y.U | {0}' -f $style.Name
    if (-not $Ascii) {
        $bannerTitle = ConvertTo-MonospaceCaps $bannerTitle
    }
    Write-Ui ('  ' + $bannerTitle) 'Accent'

    $metaInfo = 'Theme: {0} | PowerShell: {1} | {2}' -f $Theme, $PSVersionTable.PSVersion, (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')
    if (-not $Ascii) {
        $metaInfo = ConvertTo-MonospaceCaps $metaInfo
    }
    Write-Ui ('  ' + $metaInfo) 'Muted'

    Write-Ui ($ruleCharacter * $ruleWidth) 'Muted'
    Write-Ui ''
}

function Get-ProjectRoot {
    param([string]$StartDirectory)

    $directory = Get-Item -LiteralPath $StartDirectory

    while ($null -ne $directory) {
        foreach ($marker in @(
            'requirements.txt',
            'pyproject.toml',
            '.git',
            '.venv',
            'assets'
        )) {
            $candidate = Join-Path $directory.FullName $marker

            if (Test-Path -LiteralPath $candidate) {
                return $directory.FullName
            }
        }

        $directory = $directory.Parent
    }

    return $StartDirectory
}

function Resolve-ProjectPath {
    param(
        [string]$Path,
        [string]$Root
    )

    if ([string]::IsNullOrWhiteSpace($Path)) {
        throw 'An empty path was supplied.'
    }

    if ([System.IO.Path]::IsPathRooted($Path)) {
        return [System.IO.Path]::GetFullPath($Path)
    }

    return [System.IO.Path]::GetFullPath(
        (Join-Path -Path $Root -ChildPath $Path)
    )
}

function Invoke-Probe {
    param(
        [string]$Executable,
        [string[]]$Arguments
    )

    $ErrorActionPreference = 'Continue'
    $PSNativeCommandUseErrorActionPreference = $false

    try {
        $output = @(
            & $Executable @Arguments 2>&1 |
                ForEach-Object { [string]$_ }
        )

        $code = $LASTEXITCODE

        return [pscustomobject]@{
            ExitCode = $code
            Output   = $output -join "`n"
        }
    } catch {
        return [pscustomobject]@{
            ExitCode = -1
            Output   = $_.Exception.Message
        }
    }
}

function Invoke-Checked {
    param(
        [string]$Executable,
        [string[]]$Arguments,
        [string]$Description
    )

    & $Executable @Arguments | ForEach-Object {
        Write-Host $_
        if ($script:BootLogFile) {
            try {
                [System.IO.File]::AppendAllText($script:BootLogFile, "$_`r`n", $script:Utf8)
            } catch {}
        }
    }
    $code = $LASTEXITCODE

    if ($code -ne 0) {
        throw "$Description failed with exit code $code."
    }
}

function Get-PythonInfo {
    param(
        [string]$Executable,
        [string[]]$PrefixArguments = @()
    )

    $code = "import json,sys; print(json.dumps({'version':sys.version.split()[0],'major':sys.version_info[0],'prefix':sys.prefix,'base_prefix':getattr(sys,'base_prefix',sys.prefix),'executable':sys.executable}))"

    $arguments = @($PrefixArguments) + @('-c', $code)
    $result = Invoke-Probe $Executable $arguments

    if ($result.ExitCode -ne 0) {
        return $null
    }

    try {
        return ($result.Output | ConvertFrom-Json -ErrorAction Stop)
    } catch {
        return $null
    }
}

function Find-Python {
    param([string]$RequestedCommand)

    $candidates = @('py', 'python', 'python3')

    if (-not [string]::IsNullOrWhiteSpace($RequestedCommand)) {
        $candidates = @($RequestedCommand)
    }

    foreach ($candidate in $candidates) {
        $command = Get-Command -Name $candidate `
            -CommandType Application `
            -ErrorAction SilentlyContinue |
            Select-Object -First 1

        if ($null -eq $command) {
            continue
        }

        $prefixArguments = @()

        if (
            [System.IO.Path]::GetFileNameWithoutExtension(
                $command.Source
            ) -eq 'py'
        ) {
            $prefixArguments = @('-3')
        }

        $info = Get-PythonInfo $command.Source $prefixArguments

        if ($null -ne $info -and $info.major -eq 3) {
            return [string]$info.executable
        }
    }

    throw 'No working Python 3 interpreter was found. Specify -PythonCommand with a python.exe path.'
}

function Find-Uv {
    param([switch]$AutoInstall)

    $cmd = Get-Command -Name 'uv' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($null -ne $cmd) {
        return [string]$cmd.Source
    }

    $candidates = @(
        (Join-Path $env:USERPROFILE '.local\bin\uv.exe'),
        (Join-Path $env:LOCALAPPDATA 'uv\uv.exe'),
        (Join-Path $env:USERPROFILE '.cargo\bin\uv.exe')
    )
    foreach ($cand in $candidates) {
        if (-not [string]::IsNullOrWhiteSpace($cand) -and (Test-Path -LiteralPath $cand -PathType Leaf)) {
            $dir = Split-Path -Parent $cand
            $env:PATH = "$dir;$env:PATH"
            return $cand
        }
    }

    if ($AutoInstall) {
        Write-Status 'uv not found; installing uv automatically...' 'Warn'
        try {
            $ErrorActionPreference = 'Continue'
            Invoke-RestMethod 'https://astral.sh/uv/install.ps1' | Invoke-Expression
        } catch {
            Write-Status ("uv auto-install failed ({0}); falling back to venv/pip." -f $_.Exception.Message) 'Warn'
            return $null
        }
        foreach ($cand in $candidates) {
            if (-not [string]::IsNullOrWhiteSpace($cand) -and (Test-Path -LiteralPath $cand -PathType Leaf)) {
                $dir = Split-Path -Parent $cand
                $env:PATH = "$dir;$env:PATH"
                Write-Status "Installed uv: $cand" 'Good'
                return $cand
            }
        }
        $cmdAfter = Get-Command -Name 'uv' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($null -ne $cmdAfter) {
            return [string]$cmdAfter.Source
        }
    }

    return $null
}

function Get-FilesCombinedHash {
    param([string[]]$Paths)

    $parts = @()
    foreach ($p in $Paths) {
        if (-not [string]::IsNullOrWhiteSpace($p) -and (Test-Path -LiteralPath $p -PathType Leaf)) {
            $parts += (Get-FileHash -LiteralPath $p -Algorithm SHA256).Hash
        }
    }
    if ($parts.Count -eq 0) {
        return $null
    }
    $bytes = [System.Text.Encoding]::UTF8.GetBytes(($parts -join ':'))
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        return ([System.BitConverter]::ToString($sha.ComputeHash($bytes))).Replace('-', '')
    } finally {
        $sha.Dispose()
    }
}

function Save-State {
    param(
        [string]$Path,
        [hashtable]$Data
    )

    if ($script:StateWriteFailed) {
        return
    }

    $temporaryFile = '{0}.{1}.tmp' -f (
        $Path,
        [guid]::NewGuid().ToString('N')
    )

    try {
        $json = $Data | ConvertTo-Json -Depth 4

        [System.IO.File]::WriteAllText(
            $temporaryFile,
            $json,
            $script:Utf8
        )

        Move-Item -LiteralPath $temporaryFile `
            -Destination $Path -Force
    } catch {
        $script:StateWriteFailed = $true
        Write-Status (
            'Could not save launcher state: {0}' -f
            $_.Exception.Message
        ) 'Warn'
    } finally {
        Remove-Item -LiteralPath $temporaryFile `
            -Force -ErrorAction SilentlyContinue
    }
}

$exitCode = 1
$state = $null
$stateFile = $null
$reportPath = $null
$locationPushed = $false
$oldConsoleEncoding = $null
$oldOutputEncoding = $OutputEncoding
$timer = [System.Diagnostics.Stopwatch]::StartNew()

$savedEnvironment = @{}

foreach ($name in @(
    'PATH',
    'VIRTUAL_ENV',
    'PYTHONHOME',
    'PYTHONPATH',
    'PYTHONIOENCODING',
    'PIP_DISABLE_PIP_VERSION_CHECK',
    'NO_COLOR',
    'AYU_LAUNCH_TARGET'
)) {
    $savedEnvironment[$name] = (
        [Environment]::GetEnvironmentVariable($name, 'Process')
    )
}

try {
    if (
        [Environment]::OSVersion.Platform -ne
        [System.PlatformID]::Win32NT
    ) {
        throw 'This launcher requires Windows because its payload is a batch file.'
    }

    try {
        $oldConsoleEncoding = [Console]::OutputEncoding
        [Console]::OutputEncoding = $script:Utf8
        $OutputEncoding = $script:Utf8
    } catch {
        $script:UseAscii = $true
    }

    $env:PYTHONHOME = $null
    $env:PYTHONPATH = $null
    $env:PYTHONIOENCODING = 'utf-8'
    $env:PIP_DISABLE_PIP_VERSION_CHECK = '1'

    if (-not $script:UseColor) {
        $env:NO_COLOR = '1'
    }

    $scriptDirectory = $PSScriptRoot

    if ([string]::IsNullOrWhiteSpace($scriptDirectory)) {
        $scriptDirectory = (Get-Location).ProviderPath
    }

    if (-not [string]::IsNullOrWhiteSpace($ProjectRoot) -and -not (Test-Path -LiteralPath $ProjectRoot -PathType Container -ErrorAction SilentlyContinue)) {
        $RemainingArgs = @($ProjectRoot) + $RemainingArgs
        $ProjectRoot = $null
    }

    if ([string]::IsNullOrWhiteSpace($ProjectRoot)) {
        $ProjectRoot = Get-ProjectRoot $scriptDirectory
    }

    $rootItem = Get-Item -LiteralPath $ProjectRoot

    if (
        -not $rootItem.PSIsContainer -or
        $rootItem.PSProvider.Name -ne 'FileSystem'
    ) {
        throw "ProjectRoot must be a filesystem directory: $ProjectRoot"
    }

    $ProjectRoot = $rootItem.FullName

    # --- Windows Terminal Direct Dispatch ---
    # When launching the central process manager or TUI without WT, dispatch directly to Windows Terminal
    # without displaying banners or running pre-flight checks in the caller terminal.
    $hasInWt = $InWt -or ($env:AYU_IN_WT -eq '1') -or ($RemainingArgs -and ($RemainingArgs -contains '-InWt' -or $RemainingArgs -contains '--in-wt' -or $RemainingArgs -contains '-inwt'))
    if ($hasInWt) {
        $env:AYU_IN_WT = '1'
    }

    $hasNoWt = $NoWt -or ($RemainingArgs -and ($RemainingArgs -contains '--no-wt' -or $RemainingArgs -contains '-nowt'))
    $isTuiTarget = ($null -eq $RemainingArgs -or $RemainingArgs.Count -eq 0 -or $RemainingArgs[0] -in @('tui', 'dashboard'))

    $shouldClean = -not (
        $NoClean -or
        $NoCleanZombies -or
        $KeepZombies -or
        ($env:AYU_NO_CLEAN -eq '1') -or
        ($RemainingArgs -and ($RemainingArgs -contains '--no-clean' -or $RemainingArgs -contains '-no-clean' -or $RemainingArgs -contains '--keep-zombies' -or $RemainingArgs -contains '-keep-zombies'))
    )
    if ($CleanZombies -or ($RemainingArgs -and ($RemainingArgs -contains '--clean-zombies' -or $RemainingArgs -contains '--clean' -or $RemainingArgs -contains '-c'))) {
        $shouldClean = $true
    }

    if ($RemainingArgs) {
        $RemainingArgs = @($RemainingArgs | Where-Object { $_ -notmatch '^-{1,2}(no-?wt|in-?wt)$' })
    }

    $logDir = Join-Path $ProjectRoot '.logs\.ayu\logs'
    if (-not (Test-Path -LiteralPath $logDir -PathType Container)) {
        New-Item -ItemType Directory -Path $logDir -Force | Out-Null
    }
    $script:BootLogFile = Join-Path $logDir 'ayu-boot.log'
    $bootHeader = "=== AYU Pre-Flight Boot Log [$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] ==="
    [System.IO.File]::WriteAllText($script:BootLogFile, "$bootHeader`r`n", $script:Utf8)

    Initialize-BannerCatalog -ResolvedRoot $ProjectRoot -ExplicitBannerDir $BannerDirectory
    Initialize-ConsoleTypography -ResolvedRoot $ProjectRoot

    $stateFile = Join-Path $ProjectRoot '.ayu_state.json'
    $lastBanner = -1
    $lastBuiltin = -1
    $stateWarning = $null

    if (Test-Path -LiteralPath $stateFile -PathType Leaf) {
        try {
            $previous = Get-Content -LiteralPath $stateFile -Raw -Encoding UTF8 | ConvertFrom-Json
            $parsedIndex = -1
            if (
                [int]::TryParse([string]$previous.last_banner, [ref]$parsedIndex) -and
                $parsedIndex -ge 0 -and
                $parsedIndex -lt $script:BannerStyles.Count
            ) {
                $lastBanner = $parsedIndex
            }

            $parsedBuiltin = -1
            if (
                $null -ne $previous.PSObject.Properties['last_builtin'] -and
                [int]::TryParse([string]$previous.last_builtin, [ref]$parsedBuiltin) -and
                $parsedBuiltin -ge 0 -and
                $parsedBuiltin -lt $script:BuiltinStyles.Count
            ) {
                $lastBuiltin = $parsedBuiltin
            }
        } catch {
            $stateWarning = 'Invalid banner state detected; rotation was reset.'
        }
    }

    $numBuiltins = $script:BuiltinStyles.Count
    $totalStyles = $script:BannerStyles.Count
    $numCustom = $totalStyles - $numBuiltins

    $bannerIndex = 0

    if ($BannerMode -eq 'First') {
        $bannerIndex = 0
    } elseif ($BannerMode -eq 'Random') {
        $bannerIndex = Get-Random -Minimum 0 -Maximum $totalStyles
    } else {
        if ($numCustom -eq 0) {
            $bannerIndex = ($lastBanner + 1) % $numBuiltins
        } elseif ($lastBanner -lt 0) {
            $bannerIndex = 0
            $lastBuiltin = 0
        } elseif ($lastBanner -lt $numBuiltins) {
            $lastBuiltin = $lastBanner
            $bannerIndex = $numBuiltins
        } elseif ($lastBanner -lt ($totalStyles - 1)) {
            $bannerIndex = $lastBanner + 1
        } else {
            if ($lastBuiltin -lt 0) { $lastBuiltin = 0 }
            $bannerIndex = ($lastBuiltin + 1) % $numBuiltins
            $lastBuiltin = $bannerIndex
        }
    }

    if ($bannerIndex -lt $numBuiltins) {
        $lastBuiltin = $bannerIndex
    }

    Show-Banner $bannerIndex

    if ($stateWarning) {
        Write-Status $stateWarning 'Warn'
    }

    $state = @{
        schema       = 1
        last_banner  = $bannerIndex
        last_builtin = $lastBuiltin
        started_utc  = [DateTime]::UtcNow.ToString('o')
        status       = 'running'
        exit_code    = $null
    }

    Save-State $stateFile $state

    Write-Status "[1/4] Discovering project configuration..."
    Write-Status "Project: $ProjectRoot" 'Muted'

    $venvPath = Resolve-ProjectPath $VenvDirectory $ProjectRoot
    $venvScripts = Join-Path $venvPath 'Scripts'
    $venvPython = Join-Path $venvScripts 'python.exe'
    $venvConfig = Join-Path $venvPath 'pyvenv.cfg'

    if (-not [string]::IsNullOrWhiteSpace($RequirementsFile)) {
        $requirementsPath = Resolve-ProjectPath $RequirementsFile $ProjectRoot

        if (
            -not $SkipDependencies -and
            -not (Test-Path -LiteralPath $requirementsPath -PathType Leaf)
        ) {
            throw "Requirements file not found: $requirementsPath"
        }
    } else {
        $requirementsPath = Join-Path $ProjectRoot 'requirements.txt'
    }

    $batchPath = $null

    if (-not $SetupOnly) {
        if (-not [string]::IsNullOrWhiteSpace($TargetBatch)) {
            $batchPath = Resolve-ProjectPath $TargetBatch $ProjectRoot
        } else {
            $batchPath = $null
        }

        if (
            [string]::IsNullOrWhiteSpace($batchPath) -or
            -not (Test-Path -LiteralPath $batchPath -PathType Leaf)
        ) {
            # Default to AYU Central Process Orchestrator
            $batchPath = $null
        } else {
            if (
                [System.IO.Path]::GetExtension($batchPath) -notin
                @('.bat', '.cmd')
            ) {
                throw 'TargetBatch must refer to a .bat or .cmd file.'
            }

            # Ensure batch payload has valid Windows CRLF line endings.
            # cmd.exe misparses line byte offsets if Unix LF line endings are used.
            try {
                $rawBytes = [System.IO.File]::ReadAllBytes($batchPath)
                $content = [System.Text.Encoding]::UTF8.GetString($rawBytes)
                if ($content -match "(?<!\r)\n") {
                    $fixed = $content -replace "(?<!\r)\n", "`r`n"
                    [System.IO.File]::WriteAllBytes(
                        $batchPath,
                        [System.Text.Encoding]::UTF8.GetBytes($fixed)
                    )
                }
            } catch {}

            Write-Status "Payload: $batchPath" 'Muted'
        }
    }

    Push-Location -LiteralPath $ProjectRoot
    $locationPushed = $true

    $pyprojectPath = Join-Path $ProjectRoot 'pyproject.toml'
    $uvLockPath = Join-Path $ProjectRoot 'uv.lock'
    $useUv = $false
    $uvExe = $null
    if ((Test-Path -LiteralPath $pyprojectPath -PathType Leaf) -and [string]::IsNullOrWhiteSpace($RequirementsFile)) {
        $uvExe = Find-Uv -AutoInstall:(-not $SkipDependencies)
        if ($null -ne $uvExe) {
            $useUv = $true
        }
    }

    Write-Ui ''
    Write-Status '[2/4] Preparing the Python environment...'

    if ($useUv) {
        Write-Status "Using uv: $uvExe" 'Muted'
    } elseif (-not (Test-Path -LiteralPath $venvPath)) {
        $bootstrapPython = Find-Python $PythonCommand

        Write-Status "Creating environment: $venvPath"
        Write-Status "Using Python: $bootstrapPython" 'Muted'

        Invoke-Checked $bootstrapPython `
            @('-m', 'venv', $venvPath) `
            'Virtual environment creation'
    } elseif (
        -not (Test-Path -LiteralPath $venvPython -PathType Leaf) -or
        -not (Test-Path -LiteralPath $venvConfig -PathType Leaf)
    ) {
        throw "The environment directory is incomplete: $venvPath. Select a new location with -VenvDirectory or repair the existing environment."
    }

    if (-not $useUv) {
        $pythonInfo = Get-PythonInfo $venvPython

        if (
            $null -eq $pythonInfo -or
            $pythonInfo.major -ne 3 -or
            $pythonInfo.prefix -eq $pythonInfo.base_prefix
        ) {
            throw "The virtual environment's Python is not working: $venvPython"
        }

        $actualPrefix = [System.IO.Path]::GetFullPath(
            $pythonInfo.prefix
        ).TrimEnd('\')

        if ($actualPrefix -ne $venvPath.TrimEnd('\')) {
            throw "Python reported an unexpected environment: $actualPrefix"
        }

        Write-Status (
            'Python {0} | {1}' -f $pythonInfo.version, $venvPath
        ) 'Good'

        $env:VIRTUAL_ENV = $venvPath
        $env:PATH = $venvScripts + ';' + $savedEnvironment['PATH']

        $pipProbe = Invoke-Probe $venvPython @('-m', 'pip', '--version')

        if ($pipProbe.ExitCode -ne 0) {
            Write-Status 'pip is unavailable; attempting ensurepip recovery.' 'Warn'

            Invoke-Checked $venvPython `
                @('-m', 'ensurepip', '--upgrade') `
                'pip bootstrap'

            $pipProbe = Invoke-Probe $venvPython @('-m', 'pip', '--version')

            if ($pipProbe.ExitCode -ne 0) {
                throw "pip is still unavailable: $($pipProbe.Output)"
            }
        }

        Write-Status $pipProbe.Output 'Muted'
    }

    Write-Ui ''
    Write-Status '[3/4] Resolving and validating dependencies...'

    if ($useUv) {
        $depsHash = Get-FilesCombinedHash @($pyprojectPath, $uvLockPath)
        $cachedDepsMatch = $false
        if (
            -not $SetupOnly -and
            $depsHash -and
            $stateFile -and
            (Test-Path -LiteralPath $stateFile -PathType Leaf) -and
            (Test-Path -LiteralPath $venvPython -PathType Leaf)
        ) {
            try {
                $prevState = Get-Content -LiteralPath $stateFile -Raw -Encoding UTF8 | ConvertFrom-Json
                if (
                    $prevState.status -eq 'success' -and
                    $prevState.PSObject.Properties['deps_sha256'] -and
                    $prevState.deps_sha256 -eq $depsHash
                ) {
                    $cachedDepsMatch = $true
                }
            } catch {}
        }
        if ($null -ne $state -and $depsHash) {
            $state['deps_sha256'] = $depsHash
        }

        if ($SkipDependencies) {
            Write-Status 'Dependency sync skipped by request (-SkipDependencies).' 'Warn'
        } elseif ($cachedDepsMatch) {
            Write-Status 'Dependencies already verified (pyproject.toml / uv.lock unchanged; skipping uv sync).' 'Good'
        } else {
            Write-Status "Syncing environment with uv ($pyprojectPath)..." 'Muted'
            $uvArgs = if (Test-Path -LiteralPath $uvLockPath -PathType Leaf) {
                @('sync', '--locked', '--inexact')
            } else {
                @('sync', '--inexact')
            }
            $uvSyncProbe = Invoke-Probe $uvExe $uvArgs
            if ($uvSyncProbe.ExitCode -ne 0 -and $uvArgs -contains '--locked') {
                Write-Status 'uv.lock out of sync with pyproject.toml; running uv sync to update...' 'Warn'
                Invoke-Checked $uvExe @('sync', '--inexact') 'uv dependency sync'
            } elseif ($uvSyncProbe.ExitCode -ne 0) {
                Write-Host $uvSyncProbe.Output
                throw "uv dependency sync failed with exit code $($uvSyncProbe.ExitCode)."
            } else {
                if (-not [string]::IsNullOrWhiteSpace($uvSyncProbe.Output)) {
                    Write-Status $uvSyncProbe.Output 'Muted'
                }
                Write-Status 'uv environment sync completed.' 'Good'
            }
        }

        if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
            throw "uv sync did not produce expected Python interpreter at: $venvPython"
        }
        $pythonInfo = Get-PythonInfo $venvPython
        if ($null -eq $pythonInfo -or $pythonInfo.major -ne 3) {
            throw "The virtual environment's Python is not working: $venvPython"
        }
        Write-Status ('Python {0} | {1}' -f $pythonInfo.version, $venvPath) 'Good'
        $env:VIRTUAL_ENV = $venvPath
        $env:PATH = $venvScripts + ';' + $savedEnvironment['PATH']
    } else {
        $reqHash = $null
        $cachedReqMatch = $false
        if (Test-Path -LiteralPath $requirementsPath -PathType Leaf) {
            try {
                $reqHash = (Get-FileHash -LiteralPath $requirementsPath -Algorithm SHA256).Hash
                if (
                    -not $SetupOnly -and
                    $stateFile -and
                    (Test-Path -LiteralPath $stateFile -PathType Leaf)
                ) {
                    $prevState = Get-Content -LiteralPath $stateFile -Raw -Encoding UTF8 | ConvertFrom-Json
                    if (
                        $prevState.status -eq 'success' -and
                        $prevState.PSObject.Properties['requirements_sha256'] -and
                        $prevState.requirements_sha256 -eq $reqHash
                    ) {
                        $cachedReqMatch = $true
                    }
                }
            } catch {}
        }
        if ($null -ne $state -and $reqHash) {
            $state['requirements_sha256'] = $reqHash
        }

        if ($SkipDependencies) {
            Write-Status 'Dependency check skipped by request (-SkipDependencies).' 'Warn'
        } elseif ($cachedReqMatch) {
            Write-Status 'Dependencies already verified (requirements unchanged; skipping pip check).' 'Good'
        } elseif (
            Test-Path -LiteralPath $requirementsPath -PathType Leaf
        ) {
            Write-Status "Requirements: $requirementsPath" 'Muted'

            $installArguments = @(
                '-m', 'pip', 'install',
                '--no-input',
                '--requirement', $requirementsPath
            )

            $pipHelp = Invoke-Probe $venvPython @(
                '-m', 'pip', 'install', '--help'
            )

            if (
                $pipHelp.ExitCode -eq 0 -and
                $pipHelp.Output -match '(?m)^\s*--report\b'
            ) {
                $reportPath = [System.IO.Path]::GetTempFileName()
                $installArguments += @('--report', $reportPath)
            }

            Invoke-Checked $venvPython $installArguments `
                'Dependency installation'

            if ($reportPath) {
                try {
                    $report = Get-Content -LiteralPath $reportPath `
                        -Raw -Encoding UTF8 | ConvertFrom-Json

                    $changes = @($report.install)

                    if ($changes.Count -eq 0) {
                        Write-Status 'Requirements satisfied; no installations needed.' 'Good'
                    } else {
                        Write-Status (
                            'Installed or updated {0} package(s):' -f
                            $changes.Count
                        ) 'Good'

                        foreach ($package in $changes) {
                            Write-Status (
                                '  {0} {1}' -f
                                $package.metadata.name,
                                $package.metadata.version
                            ) 'Good'
                        }
                    }
                } catch {
                    Write-Status 'Installation succeeded, but its report could not be summarized.' 'Warn'
                }
            } else {
                Write-Status 'Requirements installation completed.' 'Good'
            }
        } else {
            Write-Status 'No requirements.txt found; installation skipped.' 'Warn'
        }

        if (-not $SkipDependencies -and -not $cachedReqMatch) {
            Write-Status 'Checking installed dependency compatibility...'

            Invoke-Checked $venvPython @('-m', 'pip', 'check') `
                'Dependency health check'

            Write-Status 'Dependency health check passed.' 'Good'
        }
    }

    Write-Ui ''
    Write-Status '[4/4] Verifying .env configuration & local AI models...'

    $bootstrapScript = Join-Path $PSScriptRoot 'bootstrap.py'
    if (Test-Path -LiteralPath $bootstrapScript -PathType Leaf) {
        $bootArgs = @($bootstrapScript)
        if ($SkipModels) {
            $bootArgs += '--no-models'
        }
        try {
            & $venvPython @bootArgs
            if ($LASTEXITCODE -ne 0) {
                Write-Status ("Preflight notice: Model & environment preflight exited with code {0}." -f $LASTEXITCODE) 'Warn'
            }
        } catch {
            Write-Status ("Preflight notice: {0}" -f $_.Exception.Message) 'Warn'
        }
    }

    Write-Ui ''

    if ($SetupOnly) {
        Write-Status '[4/4] Environment ready; setup-only mode.' 'Good'
    } else {
        if ($null -ne $batchPath) {
            Write-Status '[4/4] Launching the batch payload...'

            $cmdPath = Join-Path $env:SystemRoot 'System32\cmd.exe'
            $env:AYU_LAUNCH_TARGET = $batchPath

            $processOptions = @{
                FilePath         = $cmdPath
                ArgumentList     = '/d /s /v:off /c ""%AYU_LAUNCH_TARGET%""'
                WorkingDirectory = $ProjectRoot
                NoNewWindow      = $true
                Wait             = $true
                PassThru         = $true
            }

            $process = Start-Process @processOptions

            try {
                if ($null -eq $process.ExitCode) {
                    throw 'The batch process finished without an available exit code.'
                }

                $exitCode = [int]$process.ExitCode
            } finally {
                $process.Dispose()
            }

            if ($exitCode -ne 0) {
                throw "The batch payload failed with exit code $exitCode."
            }
        } else {
            Write-Status '[4/4] Dependencies verified! Launching run_dts.py and closing bootstrap terminal...' 'Good'

            Restore-ConsoleTypography

            $runDts = Join-Path $ProjectRoot 'run_dts.py'
            $launchArgs = @($runDts)
            if ($RemainingArgs) {
                $launchArgs += $RemainingArgs
            }
            if ($Tabs -and ($launchArgs -notcontains '--tabs')) {
                $launchArgs += '--tabs'
            }
            if ($NoTabs -and ($launchArgs -notcontains '--no-tabs')) {
                $launchArgs += '--no-tabs'
            }
            if ($InWt -and ($launchArgs -notcontains '--in-wt')) {
                $launchArgs += '--in-wt'
            }
            if ($NoWt -and ($launchArgs -notcontains '--no-wt')) {
                $launchArgs += '--no-wt'
            }
            if ($SeparateWindows -and ($launchArgs -notcontains '--separate-windows')) {
                $launchArgs += '--separate-windows'
            }
            if (($NoClean -or $NoCleanZombies -or $KeepZombies) -and ($launchArgs -notcontains '--no-clean')) {
                $launchArgs += '--no-clean'
            }
            if ($CleanZombies -and ($launchArgs -notcontains '--clean')) {
                $launchArgs += '--clean'
            }

            $wtExe = $null
            if (-not $NoWt) {
                $wtCmd = Get-Command wt.exe -ErrorAction SilentlyContinue | Select-Object -First 1
                if ($wtCmd) { $wtExe = $wtCmd.Source }
            }

            $extraArgsStr = ''
            if ($launchArgs.Count -gt 1) {
                $extraArgsStr = ' ' + (($launchArgs[1..($launchArgs.Count - 1)] | ForEach-Object { if ($_ -match '\s') { '"{0}"' -f $_ } else { $_ } }) -join ' ')
            }

            $qPy = if ($venvPython -match '\s') { '"{0}"' -f $venvPython } else { $venvPython }
            $qDts = if ($runDts -match '\s') { '"{0}"' -f $runDts } else { $runDts }
            $pyCmd = ('{0} {1}{2}' -f $qPy, $qDts, $extraArgsStr)

            if ($wtExe) {
                $wtWinTarget = if ($SeparateWindows) { 'new' } else { 'AYU-DTS' }
                $wtCmdLine = 'start "" "{0}" -w {1} -d "{2}" --title AYU-Holo-Orb --tabColor "#00E5FF" cmd.exe /k {3}' -f $wtExe, $wtWinTarget, $ProjectRoot, $pyCmd
                Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\cmd.exe') -ArgumentList ('/c ' + $wtCmdLine) -WorkingDirectory $ProjectRoot -WindowStyle Hidden | Out-Null
            } else {
                $cmdLine = 'start "AYU-Holo-Orb" /D "{0}" {1}' -f $ProjectRoot, $pyCmd
                Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\cmd.exe') -ArgumentList ('/c ' + $cmdLine) -WorkingDirectory $ProjectRoot -WindowStyle Hidden | Out-Null
            }
            Start-Sleep -Milliseconds 500
            $exitCode = 0
        }
    }

    $exitCode = 0

    Write-Ui ''
    Write-Status (
        'AYU sequence completed successfully in {0:N1}s.' -f
        $timer.Elapsed.TotalSeconds
    ) 'Good'
} catch {
    if ($exitCode -eq 0) {
        $exitCode = 1
    }

    Write-Ui ''
    Write-Status $_.Exception.Message 'Error'

    if ($null -ne $state) {
        $state['error'] = $_.Exception.Message
    }
} finally {
    $timer.Stop()

    if ($script:BootLogFile) {
        try {
            $bootEnd = "=== AYU Pre-Flight Boot Finished [exit: $exitCode, duration: $([math]::Round($timer.Elapsed.TotalSeconds, 2))s] ==="
            [System.IO.File]::AppendAllText($script:BootLogFile, "$bootEnd`r`n", $script:Utf8)
        } catch {}
    }

    if ($null -ne $state -and $stateFile) {
        $state['status'] = if ($exitCode -eq 0) { 'success' } else { 'failed' }
        $state['exit_code'] = $exitCode
        $state['finished_utc'] = [DateTime]::UtcNow.ToString('o')
        $state['duration_seconds'] = [math]::Round(
            $timer.Elapsed.TotalSeconds, 2
        )

        Save-State $stateFile $state
    }

    if ($reportPath) {
        Remove-Item -LiteralPath $reportPath `
            -Force -ErrorAction SilentlyContinue
    }

    if ($locationPushed) {
        Pop-Location -ErrorAction SilentlyContinue
    }

    foreach ($name in $savedEnvironment.Keys) {
        [Environment]::SetEnvironmentVariable(
            $name,
            $savedEnvironment[$name],
            'Process'
        )
    }

    Restore-ConsoleTypography

    $OutputEncoding = $oldOutputEncoding

    if ($null -ne $oldConsoleEncoding) {
        try {
            [Console]::OutputEncoding = $oldConsoleEncoding
        } catch {}
    }
}

exit $exitCode