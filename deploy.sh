#!/bin/bash

# Berlin Trail Runners Event Creator - Cloud Run Deployment Script
# This script automates the deployment process to Google Cloud Run

set -e  # Exit on error

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

echo -e "${GREEN}Berlin Trail Runners - Event Creator Deployment${NC}"
echo "================================================"
echo ""

# Check if gcloud is installed
if ! command -v gcloud &> /dev/null; then
    echo -e "${RED}Error: gcloud CLI is not installed${NC}"
    echo "Install from: https://cloud.google.com/sdk/docs/install"
    exit 1
fi

# Settings come from .env (see .env.example). Values with spaces must be in single quotes there.
if [ ! -f .env ]; then
    echo -e "${RED}Error: no .env file. Copy .env.example to .env and fill it in.${NC}"
    exit 1
fi
source .env

# SECRET_KEY is not read from .env: the script makes one itself and keeps it (step 2).
for var in PROJECT_ID GCLOUD_ACCOUNT GITHUB_TOKEN GITHUB_REPO PASSPHRASE CONFIG_SHEET_ID SMTP_USER SMTP_PASSWORD; do
    if [ -z "${!var}" ]; then
        echo -e "${RED}Error: $var is not set in .env${NC}"
        exit 1
    fi
done

# The deployment target comes from .env, never from `gcloud config`, so an unrelated
# active project/account (e.g. another org you also work in) can never receive this deployment.
# Every gcloud call below is explicitly scoped to that project and account.
GC=(gcloud --project "$PROJECT_ID" --account "$GCLOUD_ACCOUNT")

# Fail early with a clear message if the account is not authenticated locally.
if ! gcloud auth list --filter="account=$GCLOUD_ACCOUNT" --format="value(account)" 2>/dev/null | grep -q .; then
    echo -e "${RED}Error: $GCLOUD_ACCOUNT is not authenticated${NC}"
    echo "Run: gcloud auth login $GCLOUD_ACCOUNT"
    exit 1
fi

# Confirm the account can actually see the target project.
if ! "${GC[@]}" projects describe "$PROJECT_ID" --quiet &>/dev/null; then
    echo -e "${RED}Error: cannot access project $PROJECT_ID as $GCLOUD_ACCOUNT${NC}"
    exit 1
fi

echo -e "${GREEN}Using GCP Project: ${PROJECT_ID}${NC}"
echo -e "${GREEN}Using Account:     ${GCLOUD_ACCOUNT}${NC}"
echo ""

# Set defaults
GITHUB_BRANCH=${GITHUB_BRANCH:-main}
REGION=${REGION:-europe-west1}
SERVICE_NAME=${SERVICE_NAME:-event-creator}
RUNTIME_SA=${RUNTIME_SA:-${SERVICE_NAME}-sa}
RUNTIME_SA_EMAIL="${RUNTIME_SA}@${PROJECT_ID}.iam.gserviceaccount.com"

echo ""
echo "Configuration:"
echo "  Project ID:    $PROJECT_ID"
echo "  Account:       $GCLOUD_ACCOUNT"
echo "  Service Name:  $SERVICE_NAME"
echo "  Region:        $REGION"
echo "  GitHub Repo:   $GITHUB_REPO"
echo "  GitHub Branch: $GITHUB_BRANCH"
echo "  Config sheet:  $CONFIG_SHEET_ID"
echo "  Mail account:  $SMTP_USER"
echo "  Secrets:       $SERVICE_NAME-{github-token,passphrase,smtp-password,secret-key} (Secret Manager)"
echo "  Runtime SA:    $RUNTIME_SA_EMAIL"
echo ""

read -p "Continue with deployment? (y/n) " -n 1 -r
echo
if [[ ! $REPLY =~ ^[Yy]$ ]]; then
    echo "Deployment cancelled."
    exit 0
fi

# Enable required APIs
echo ""
echo -e "${GREEN}Step 1: Enabling required APIs...${NC}"
"${GC[@]}" services enable cloudbuild.googleapis.com --quiet
"${GC[@]}" services enable run.googleapis.com --quiet
"${GC[@]}" services enable secretmanager.googleapis.com --quiet
"${GC[@]}" services enable iam.googleapis.com --quiet
"${GC[@]}" services enable sheets.googleapis.com --quiet
"${GC[@]}" services enable drive.googleapis.com --quiet
echo "✓ APIs enabled"

# Provision runtime service account and store the secrets in Secret Manager
echo ""
echo -e "${GREEN}Step 2: Configuring Secret Manager...${NC}"

if ! "${GC[@]}" iam service-accounts describe "$RUNTIME_SA_EMAIL" --quiet &>/dev/null; then
    "${GC[@]}" iam service-accounts create "$RUNTIME_SA" \
      --display-name "$SERVICE_NAME Cloud Run runtime" --quiet
    echo "✓ Created service account $RUNTIME_SA_EMAIL"
else
    echo "✓ Service account already exists"
fi

# Create the secret if needed, add a version only when the value changed (so re-running
# does not pile up identical versions), and let the app read it. The value goes in on
# stdin so it never reaches the process arg list.
store_secret() {
    local name="$1" value="$2"
    if ! "${GC[@]}" secrets describe "$name" --quiet &>/dev/null; then
        "${GC[@]}" secrets create "$name" --replication-policy automatic --quiet
        echo "✓ Created secret $name"
    fi
    if [ "$("${GC[@]}" secrets versions access latest --secret "$name" 2>/dev/null || true)" != "$value" ]; then
        printf '%s' "$value" | "${GC[@]}" secrets versions add "$name" --data-file=- --quiet
        echo "✓ Stored new version of $name"
    else
        echo "✓ $name unchanged"
    fi
    # A service account created seconds ago is not always visible to IAM yet, so retry for
    # half a minute before letting the real error through.
    local grant=("${GC[@]}" secrets add-iam-policy-binding "$name"
      --member "serviceAccount:$RUNTIME_SA_EMAIL"
      --role roles/secretmanager.secretAccessor
      --condition=None --quiet)
    local attempt
    for attempt in 1 2 3 4 5 6; do
        if "${grant[@]}" &>/dev/null; then return 0; fi
        sleep 5
    done
    "${grant[@]}" > /dev/null
}

store_secret "$SERVICE_NAME-github-token" "$GITHUB_TOKEN"
store_secret "$SERVICE_NAME-passphrase" "$PASSPHRASE"
store_secret "$SERVICE_NAME-smtp-password" "$SMTP_PASSWORD"
# The key that signs the login cookie is made once and never replaced: a new one would log
# every lead out. Decided on whether the secret exists, not on reading it, so a failed read
# cannot rotate it.
if "${GC[@]}" secrets describe "$SERVICE_NAME-secret-key" --quiet &>/dev/null; then
    echo "✓ $SERVICE_NAME-secret-key kept"
else
    store_secret "$SERVICE_NAME-secret-key" "$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
fi
echo "✓ Granted secret access to runtime service account"

# Build container
echo ""
echo -e "${GREEN}Step 3: Building container image...${NC}"
"${GC[@]}" builds submit --tag gcr.io/$PROJECT_ID/$SERVICE_NAME --quiet
echo "✓ Container built"

# Deploy to Cloud Run
echo ""
echo -e "${GREEN}Step 4: Deploying to Cloud Run...${NC}"
"${GC[@]}" run deploy $SERVICE_NAME \
  --image gcr.io/$PROJECT_ID/$SERVICE_NAME \
  --platform managed \
  --region $REGION \
  --allow-unauthenticated \
  --service-account "$RUNTIME_SA_EMAIL" \
  --set-env-vars "GITHUB_REPO=$GITHUB_REPO,GITHUB_BRANCH=$GITHUB_BRANCH,ROUTES_FOLDER=$ROUTES_FOLDER,CONFIG_SHEET_ID=$CONFIG_SHEET_ID,SMTP_USER=$SMTP_USER,SMTP_FROM=${SMTP_FROM:-$SMTP_USER}" \
  --set-secrets "GITHUB_TOKEN=$SERVICE_NAME-github-token:latest,PASSPHRASE=$SERVICE_NAME-passphrase:latest,SMTP_PASSWORD=$SERVICE_NAME-smtp-password:latest,SECRET_KEY=$SERVICE_NAME-secret-key:latest" \
  --memory 512Mi \
  --cpu 1 \
  --timeout 60s \
  --max-instances 3 \
  --concurrency 10 \
  --quiet

echo "✓ Service deployed"

# Get service URL
echo ""
echo -e "${GREEN}Step 5: Getting service URL...${NC}"
SERVICE_URL=$("${GC[@]}" run services describe $SERVICE_NAME --region $REGION --format 'value(status.url)')

echo ""
echo -e "${GREEN}========================================${NC}"
echo -e "${GREEN}Deployment Complete!${NC}"
echo -e "${GREEN}========================================${NC}"
echo ""
echo -e "Your app is live at: ${YELLOW}$SERVICE_URL${NC}"
echo ""
echo "Next steps:"
echo "  1. Share the config sheet (Viewer) with $RUNTIME_SA_EMAIL"
echo "     Until then the wizard shows a config error."
echo "     If leads pick photos from a Drive folder, share that folder with it too"
echo "     (Viewer, or Editor on it and the used folder if used photos should be moved)."
echo "  2. Visit the URL and log in with the passphrase"
echo "  3. Set up budget alerts in GCP Console"
echo "  4. Share the URL and the passphrase with the leads"
echo ""
echo "Monitoring:"
echo "  View logs:    gcloud logs read --service $SERVICE_NAME --limit 50"
echo "  View metrics: https://console.cloud.google.com/run/detail/$REGION/$SERVICE_NAME/metrics"
echo "  View costs:   https://console.cloud.google.com/billing"
echo ""
