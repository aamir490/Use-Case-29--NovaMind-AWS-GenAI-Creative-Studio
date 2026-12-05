param(
  [Parameter(Mandatory = $true)]
  [string]$CloudflareSecretFile
)

$ErrorActionPreference = "Stop"
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "../..")).Path
$infraDir = Join-Path $projectRoot "infra"
$frontendDir = Join-Path $projectRoot "frontend"
if (-not (Test-Path -LiteralPath $CloudflareSecretFile -PathType Leaf)) { throw "Provide a protected JSON file with account_id and api_token." }
$secretShape = Get-Content -Raw -LiteralPath $CloudflareSecretFile | ConvertFrom-Json
if ([string]::IsNullOrWhiteSpace($secretShape.account_id) -or [string]::IsNullOrWhiteSpace($secretShape.api_token)) { throw "Cloudflare secret JSON must include non-empty account_id and api_token fields." }

Push-Location $frontendDir
try { npm ci --legacy-peer-deps; if ($LASTEXITCODE -ne 0) { throw "Frontend dependency install failed." }; npm run build; if ($LASTEXITCODE -ne 0) { throw "Frontend build failed." }; python (Join-Path $infraDir "scripts/render-runtime-config.py") --profile novamind --region us-east-1 --stack NovaMindImageDev --output (Join-Path $frontendDir "dist/runtime-config.js"); if ($LASTEXITCODE -ne 0) { throw "Runtime configuration rendering failed." } }
finally { Pop-Location }
Push-Location $infraDir
try {
  npm ci; if ($LASTEXITCODE -ne 0) { throw "Infrastructure dependency install failed." }
  npm run build; if ($LASTEXITCODE -ne 0) { throw "Infrastructure TypeScript build failed." }
  npm run synth; if ($LASTEXITCODE -ne 0) { throw "Offline CDK synthesis failed." }
  npx cdk deploy NovaMindImageDev --app cdk.out-p4 --profile novamind --require-approval any-change
  if ($LASTEXITCODE -ne 0) { throw "CDK deployment failed." }
}
finally { Pop-Location }

$stack = aws cloudformation describe-stacks --stack-name NovaMindImageDev --profile novamind --region us-east-1 --output json | ConvertFrom-Json
if ($LASTEXITCODE -ne 0) { throw "Could not read deployed stack outputs." }
$outputs = @{}
foreach ($entry in $stack.Stacks[0].Outputs) { $outputs[$entry.OutputKey] = $entry.OutputValue }
$secretPath = (Resolve-Path -LiteralPath $CloudflareSecretFile).Path
aws secretsmanager put-secret-value --secret-id $outputs.CloudflareSecretArn --secret-string "file://$secretPath" --profile novamind --region us-east-1 | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Could not update the Cloudflare secret." }

$runtime = @{
  apiBaseUrl = $outputs.ApiUrl.TrimEnd("/")
  environment = "dev"
  cognitoRegion = "us-east-1"
  cognitoUserPoolId = $outputs.UserPoolId
  cognitoClientId = $outputs.UserPoolClientId
  premiumBedrockEnabled = $false
} | ConvertTo-Json -Compress
$runtimeConfig = Join-Path $frontendDir "dist/runtime-config.js"
[System.IO.File]::WriteAllText($runtimeConfig, "window.NOVAMIND_CONFIG = $runtime;", [System.Text.UTF8Encoding]::new($false))
aws s3 cp $runtimeConfig "s3://$($outputs.WebBucketName)/runtime-config.js" --content-type "application/javascript" --cache-control "no-store" --profile novamind --region us-east-1 | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Could not publish public runtime configuration." }
aws cloudfront create-invalidation --distribution-id $outputs.DistributionId --paths "/runtime-config.js" --profile novamind --region us-east-1 | Out-Null
if ($LASTEXITCODE -ne 0) { throw "Could not invalidate runtime configuration cache." }
Write-Host "Deployment completed. Cognito identifiers and API URL are public; provider credentials were read from the protected file and sent directly to Secrets Manager."
