$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$dest = Join-Path (Split-Path $PSScriptRoot) '.local'
$exe = Join-Path $dest 'uv.exe'
$wheel = Join-Path $dest 'uv.whl'
$url = 'https://files.pythonhosted.org/packages/c6/3b/0c1e2fe29bb0d87f6ba80b278c70f1d6b773646b548c56e8c99c5e48ac4c/uv-0.13.15-py3-none-win_amd64.whl'
if (!(Test-Path -LiteralPath $exe)) {
    Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $wheel
    if ((Get-FileHash -LiteralPath $wheel -Algorithm SHA256).Hash -ne '6183584b554ee33119f58fde4fb7b30bbabc31515a8b4f6bcc7933dc9810c97b') {
        throw 'Unexpected uv wheel digest'
    }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [IO.Compression.ZipFile]::OpenRead($wheel)
    try {
        $entry = $zip.GetEntry('uv-0.13.15.data/scripts/uv.exe')
        [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $exe)
    } finally {
        $zip.Dispose()
    }
}
if ((Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash -ne '45c687af6312f73abf226c5ac9f5cb982511106ffd129e1116126db670feb607') {
    throw 'Unexpected uv executable digest'
}
