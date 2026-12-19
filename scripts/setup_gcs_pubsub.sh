#!/usr/bin/env bash
# Idempotent setup for the GCS + Pub/Sub event-driven ingestion branch:
#   gs://storm-desk-data-261218/raw/*.csv
#     -> GCS OBJECT_FINALIZE notification (prefix: raw/)
#     -> Pub/Sub topic: storm-desk-csv-uploads
#     -> Pub/Sub push (OIDC auth) -> storm-desk-web-gcs /internal/pubsub-ingest
#     -> Cloud Run Job: storm-desk-extract-gcs (writes immutable shard to out/)
#     -> POST /internal/sync -> zero-redeploy incremental SQLite refresh
set -euo pipefail

PROJECT_ID="${PROJECT_ID:-storm-desk-261218}"
REGION="${REGION:-us-central1}"
BUCKET="${GCS_BUCKET:-storm-desk-data-261218}"
TOPIC="${PUBSUB_TOPIC:-storm-desk-csv-uploads}"
SUBSCRIPTION="${PUBSUB_SUBSCRIPTION:-storm-desk-csv-uploads-sub}"
WEB_SERVICE="${WEB_SERVICE:-storm-desk-web-gcs}"
SA_EMAIL="storm-desk-deployer@${PROJECT_ID}.iam.gserviceaccount.com"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

echo "==> Enabling Cloud Storage, Pub/Sub & Resource Manager APIs in ${PROJECT_ID}..."
gcloud services enable storage.googleapis.com pubsub.googleapis.com cloudresourcemanager.googleapis.com --project="${PROJECT_ID}"

echo "==> Ensuring GCS bucket gs://${BUCKET} (${REGION}, Standard Always Free)..."
if ! gcloud storage buckets describe "gs://${BUCKET}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud storage buckets create "gs://${BUCKET}" \
    --project="${PROJECT_ID}" \
    --location="${REGION}" \
    --default-storage-class=STANDARD \
    --uniform-bucket-level-access \
    --public-access-prevention
fi

echo "==> Granting ${SA_EMAIL} GCS objectAdmin & Cloud Run developer roles..."
gcloud storage buckets add-iam-policy-binding "gs://${BUCKET}" \
  --member="serviceAccount:${SA_EMAIL}" \
  --role="roles/storage.objectAdmin" \
  --quiet >/dev/null

gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
  --member="serviceAccount:${SA_EMAIL}" \
  --role="roles/run.developer" \
  --quiet >/dev/null

echo "==> Ensuring Secret Manager secret INTERNAL_SYNC_TOKEN..."
if ! gcloud secrets describe INTERNAL_SYNC_TOKEN --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud secrets create INTERNAL_SYNC_TOKEN --replication-policy="automatic" --project="${PROJECT_ID}"
  python3 -c "import secrets; print(secrets.token_hex(32), end='')" \
    | gcloud secrets versions add INTERNAL_SYNC_TOKEN --data-file=- --project="${PROJECT_ID}" >/dev/null
  echo "    Created INTERNAL_SYNC_TOKEN secret."
else
  echo "    INTERNAL_SYNC_TOKEN already exists."
fi

gcloud secrets add-iam-policy-binding INTERNAL_SYNC_TOKEN \
  --project="${PROJECT_ID}" \
  --member="serviceAccount:${SA_EMAIL}" \
  --role="roles/secretmanager.secretAccessor" \
  --quiet >/dev/null

if gcloud secrets describe SLACK_WEBHOOK_URL --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud secrets add-iam-policy-binding SLACK_WEBHOOK_URL \
    --project="${PROJECT_ID}" \
    --member="serviceAccount:${SA_EMAIL}" \
    --role="roles/secretmanager.secretAccessor" \
    --quiet >/dev/null
fi

echo "==> Seeding initial dataset into gs://${BUCKET}/{raw,out,metrics}/..."
gcloud storage cp "${ROOT_DIR}/data/source/storm_reports.csv" "gs://${BUCKET}/raw/storm_reports.csv"
gcloud storage cp "${ROOT_DIR}/data/out/records.jsonl" "gs://${BUCKET}/out/records.jsonl"
gcloud storage cp "${ROOT_DIR}/data/metrics/extraction_runs.jsonl" "gs://${BUCKET}/metrics/extraction_runs.jsonl"

echo "==> Ensuring Pub/Sub topic ${TOPIC}..."
if ! gcloud pubsub topics describe "${TOPIC}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud pubsub topics create "${TOPIC}" --project="${PROJECT_ID}"
fi

echo "==> Authorizing GCS service agent to publish to ${TOPIC}..."
GCS_SA="$(gcloud storage service-agent --project="${PROJECT_ID}" | tr -d '[:space:]')"
gcloud pubsub topics add-iam-policy-binding "${TOPIC}" \
  --project="${PROJECT_ID}" \
  --member="serviceAccount:${GCS_SA}" \
  --role="roles/pubsub.publisher" \
  --quiet >/dev/null

echo "==> Ensuring GCS OBJECT_FINALIZE notification on raw/ prefix..."
EXISTING_NOTIF="$(gcloud storage buckets notifications list "gs://${BUCKET}" --project="${PROJECT_ID}" 2>/dev/null | grep -c "${TOPIC}" || true)"
if [[ "${EXISTING_NOTIF}" -eq 0 ]]; then
  gcloud storage buckets notifications create "gs://${BUCKET}" \
    --project="${PROJECT_ID}" \
    --topic="${TOPIC}" \
    --event-types=OBJECT_FINALIZE \
    --object-prefix="raw/" \
    --payload-format=json
else
  echo "    Bucket notification for ${TOPIC} already exists."
fi

echo "==> Authorizing Pub/Sub service agent to mint OIDC tokens as ${SA_EMAIL}..."
gcloud beta services identity create --service=pubsub.googleapis.com --project="${PROJECT_ID}" >/dev/null 2>&1 || true
PROJECT_NUMBER="$(gcloud projects describe "${PROJECT_ID}" --format='value(projectNumber)')"
PUBSUB_SA="service-${PROJECT_NUMBER}@gcp-sa-pubsub.iam.gserviceaccount.com"
gcloud iam service-accounts add-iam-policy-binding "${SA_EMAIL}" \
  --project="${PROJECT_ID}" \
  --member="serviceAccount:${PUBSUB_SA}" \
  --role="roles/iam.serviceAccountTokenCreator" \
  --quiet >/dev/null

WEB_URL="$(gcloud run services describe "${WEB_SERVICE}" --region="${REGION}" --project="${PROJECT_ID}" --format='value(status.url)' 2>/dev/null || true)"
if [[ -n "${WEB_URL}" ]]; then
  PUSH_ENDPOINT="${WEB_URL}/internal/pubsub-ingest"
  echo "==> Configuring Pub/Sub push subscription ${SUBSCRIPTION} -> ${PUSH_ENDPOINT}..."
  if gcloud pubsub subscriptions describe "${SUBSCRIPTION}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
    gcloud pubsub subscriptions modify-push-config "${SUBSCRIPTION}" \
      --project="${PROJECT_ID}" \
      --push-endpoint="${PUSH_ENDPOINT}" \
      --push-auth-service-account="${SA_EMAIL}"
  else
    gcloud pubsub subscriptions create "${SUBSCRIPTION}" \
      --project="${PROJECT_ID}" \
      --topic="${TOPIC}" \
      --push-endpoint="${PUSH_ENDPOINT}" \
      --push-auth-service-account="${SA_EMAIL}" \
      --ack-deadline=60 \
      --min-retry-delay=10s \
      --max-retry-delay=300s
  fi
  echo "==> Done! Drop any CSV into gs://${BUCKET}/raw/ to trigger automated extraction + live SQLite sync."
else
  echo "==> ${WEB_SERVICE} is not deployed yet. Push the branch to deploy it, then re-run this script to wire the Pub/Sub push subscription."
fi
