#!/usr/bin/env bash
# One-time GCP CI/CD setup for Storm Desk (Service Account, IAM roles, Secret Manager).
# Run manually from your local machine after verifying `.env` has your API keys.
set -euo pipefail

PROJECT_ID="${PROJECT_ID:-storm-desk-261218}"
REGION="${REGION:-us-central1}"
SA_NAME="storm-desk-deployer"
SA_EMAIL="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"

echo "==> Creating service account ${SA_EMAIL} (if missing)..."
gcloud iam service-accounts describe "${SA_EMAIL}" --project="${PROJECT_ID}" >/dev/null 2>&1 || \
  gcloud iam service-accounts create "${SA_NAME}" \
    --display-name="Storm Desk CI/CD & Cloud Run SA" \
    --project="${PROJECT_ID}"

echo "==> Granting least-privilege roles for Cloud Build, Artifact Registry, Cloud Run & Secrets..."
for ROLE in \
  roles/run.admin \
  roles/cloudbuild.builds.builder \
  roles/cloudbuild.builds.editor \
  roles/logging.viewer \
  roles/logging.logWriter \
  roles/artifactregistry.repoAdmin \
  roles/storage.admin \
  roles/secretmanager.secretAccessor \
  roles/iam.serviceAccountUser; do
  gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
    --member="serviceAccount:${SA_EMAIL}" \
    --role="${ROLE}" \
    --quiet >/dev/null
done

echo "==> Ensuring Secret Manager entries exist (GEMINI_API_KEY, GROQ_API_KEY)..."
for SECRET_NAME in GEMINI_API_KEY GROQ_API_KEY; do
  gcloud secrets describe "${SECRET_NAME}" --project="${PROJECT_ID}" >/dev/null 2>&1 || \
    gcloud secrets create "${SECRET_NAME}" --replication-policy="automatic" --project="${PROJECT_ID}"
done

echo ""
echo "Next manual steps:"
echo "  1. Push your local API keys into Secret Manager (never commit them):"
echo "       source .env"
echo "       printf '%s' \"\$GEMINI_API_KEY\" | gcloud secrets versions add GEMINI_API_KEY --data-file=- --project=${PROJECT_ID}"
echo "       printf '%s' \"\$GROQ_API_KEY\"   | gcloud secrets versions add GROQ_API_KEY --data-file=- --project=${PROJECT_ID}"
echo "  2. Create a temporary SA key (outside the repo, e.g. /tmp/sa.json) and add GitHub Actions secrets:"
echo "       gcloud iam service-accounts keys create /tmp/storm-desk-sa.json --iam-account=${SA_EMAIL}"
echo "       gh secret set GCP_SA_CREDENTIALS < /tmp/storm-desk-sa.json"
echo "       gh secret set GCP_SA_CLIENT_EMAIL --body \"${SA_EMAIL}\""
echo "       rm -f /tmp/storm-desk-sa.json"
