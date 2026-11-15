param([string]$InputPath, [string]$OutputPath, [switch]$Markup)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\temp')).Path.TrimEnd('\') + '\'
$inputFile = [IO.Path]::GetFullPath($InputPath)
$outputFile = [IO.Path]::GetFullPath($OutputPath)
if (-not $inputFile.StartsWith($root, [StringComparison]::OrdinalIgnoreCase) -or
    -not $outputFile.StartsWith($root, [StringComparison]::OrdinalIgnoreCase)) { throw 'Only isolated QA files under backend/temp are allowed.' }
$word = $null
$document = $null
try {
    $word = New-Object -ComObject Word.Application
    $word.Visible = $false
    $word.DisplayAlerts = 0
    $word.AutomationSecurity = 3
    $document = $word.Documents.Open($inputFile, $false, $true, $false)
    Write-Output 'Opened read-only QA document.'
    if ($Markup) {
        $document.ExportAsFixedFormat($outputFile, 17, $false, 0, 0, 1, 1, 7)
    } else {
        $document.ExportAsFixedFormat($outputFile, 17)
    }
    Write-Output 'Rendered QA document.'
} finally {
    if ($null -ne $document) { $document.Close(0); [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($document) }
    if ($null -ne $word) { $word.Quit(); [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($word) }
}
