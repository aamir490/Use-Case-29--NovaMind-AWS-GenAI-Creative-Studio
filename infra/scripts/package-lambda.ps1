$ErrorActionPreference = "Stop"
$infraRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$projectRoot = (Resolve-Path (Join-Path $infraRoot "..")).Path
$backendRoot = (Resolve-Path (Join-Path $projectRoot "backend")).Path
$destination = Join-Path $infraRoot "lambda-package"
$buildRoot = Join-Path $infraRoot ("lambda-package.build-" + (Get-Date -Format "yyyyMMdd-HHmmss-fff"))
$expectedBuildRoot = [System.IO.Path]::GetFullPath($buildRoot)
if (-not $expectedBuildRoot.StartsWith($infraRoot + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase)) {
  throw "Refusing to stage Lambda package outside infra."
}
if (Test-Path -LiteralPath $buildRoot) { throw "Unique staging directory already exists: $buildRoot" }
$destination = $buildRoot
$backendDestination = Join-Path $destination "backend"
New-Item -ItemType Directory -Path $backendDestination -Force | Out-Null
$sourceFiles = Get-ChildItem -LiteralPath $backendRoot -Recurse -File -Filter "*.py" | Where-Object {
  $_.FullName -notmatch '[\\/](tests|__pycache__|agent)[\\/]' -and $_.FullName -notmatch '[\\/]providers[\\/]bedrock\.py$'
}
foreach ($source in $sourceFiles) {
  $relative = $source.FullName.Substring($backendRoot.Length).TrimStart([System.IO.Path]::DirectorySeparatorChar, [System.IO.Path]::AltDirectorySeparatorChar)
  $target = Join-Path $backendDestination $relative
  $targetParent = Split-Path -Parent $target
  New-Item -ItemType Directory -Path $targetParent -Force | Out-Null
  Copy-Item -LiteralPath $source.FullName -Destination $target
}
if (-not (Test-Path -LiteralPath (Join-Path $backendDestination "lambda_api.py"))) { throw "API handler source missing from Lambda package." }
$requirements = Join-Path $infraRoot "lambda-requirements.txt"
if (-not (Test-Path -LiteralPath $requirements -PathType Leaf)) { throw "Pinned Lambda requirements file missing." }
$image = "public.ecr.aws/lambda/python:3.12"
& docker run --rm --platform linux/amd64 --entrypoint python -v "${expectedBuildRoot}:/asset" $image -c "import sys; print(sys.version)"
if ($LASTEXITCODE -ne 0) { throw "Unable to run the Python 3.12 Linux x86_64 Lambda image." }
& docker run --rm --platform linux/amd64 --entrypoint python -v "${expectedBuildRoot}:/asset" -v "${requirements}:/requirements.txt:ro" $image -m pip install --disable-pip-version-check --only-binary=:all: --requirement /requirements.txt --target /asset
if ($LASTEXITCODE -ne 0) { throw "Failed to install pinned Lambda dependencies in the Lambda runtime image." }
$probe = @'
import importlib
import sys
sys.path.insert(0, "/asset")
from PIL import Image, ImageOps
assert Image.__file__.startswith("/asset/PIL/")
im = Image.new("RGB", (8, 8), "red")
assert ImageOps.mirror(im).getpixel((0, 0)) == (255, 0, 0)
for module in ("backend.lambda_api", "backend.worker", "backend.reconcile"):
    loaded = importlib.import_module(module)
    assert loaded.__file__.startswith("/asset/backend/")
print("PASS: staged Pillow native image operation and all three staged handlers imported")
'@
$probePath = Join-Path $buildRoot "validate_lambda_package.py"
Set-Content -LiteralPath $probePath -Value $probe -Encoding utf8
& docker run --rm --platform linux/amd64 --entrypoint /bin/sh -v "${expectedBuildRoot}:/asset" $image -c "PYTHONPATH=/asset /var/lang/bin/python /asset/validate_lambda_package.py"
if ($LASTEXITCODE -ne 0) { throw "Lambda package import/image validation failed." }
Remove-Item -LiteralPath $probePath -Force
$manifest = Join-Path $buildRoot "dependency-inventory.txt"
& docker run --rm --platform linux/amd64 --entrypoint /var/lang/bin/python -v "${expectedBuildRoot}:/asset" $image -m pip freeze --path /asset | Set-Content -LiteralPath $manifest -Encoding utf8
if ($LASTEXITCODE -ne 0) { throw "Unable to record installed dependency inventory." }
Write-Host "Staged $($sourceFiles.Count) backend Python files at $buildRoot. Validate before promotion to infra/lambda-package."


