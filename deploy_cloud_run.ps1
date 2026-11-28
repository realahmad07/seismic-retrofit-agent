# Deploy SeismicGuard to Google Cloud Run (asia-south1)
# Prerequisites:
#   1. Authenticate gcloud: `gcloud auth login` and `gcloud config set project <YOUR_PROJECT_ID>`
#   2. Supply GOOGLE_API_KEY via environment variable or Secret Manager (recommended for production):
#      Option A (env var): set $env:GOOGLE_API_KEY before running, or pass --set-env-vars
#      Option B (Secret Manager):
#        gcloud secrets create gemini-api-key --data-file=- <<< "$env:GOOGLE_API_KEY"
#        Then append: --set-secrets "GOOGLE_API_KEY=gemini-api-key:latest"

$ErrorActionPreference = "Stop"

$ServiceName = "seismicguard"
$Region = "asia-south1"

$EnvVars = "GEMINI_MODEL=gemini-3.8-flash"
if ($env:GOOGLE_API_KEY) {
    $EnvVars = "$EnvVars,GOOGLE_API_KEY=$($env:GOOGLE_API_KEY)"
} else {
    Write-Warning "GOOGLE_API_KEY is not set in local shell. Set it in Cloud Run Console or Secret Manager after deploy."
}

gcloud run deploy $ServiceName `
    --source . `
    --region $Region `
    --memory 2Gi `
    --cpu 2 `
    --timeout 300 `
    --max-instances 3 `
    --allow-unauthenticated `
    --set-env-vars $EnvVars
