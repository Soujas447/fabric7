#!/usr/bin/env bash
# Google Compute Engine startup script for the Fabric7 public demo (Debian 12). It runs on every boot
# and is safe to repeat: install Docker once, fetch or update the repo, then start the stack.
# The hostname is the instance's "domain" metadata if set, else <external-ip>.sslip.io, a free DNS name
# that resolves to the IP inside it, so Caddy can get a real HTTPS certificate without buying a domain.
set -euo pipefail
exec > >(tee -a /var/log/fabric7-startup.log) 2>&1
echo "== $(date -Is) Fabric7 startup"

MD=http://metadata.google.internal/computeMetadata/v1
meta() { curl -fs -H "Metadata-Flavor: Google" "$MD/$1" || true; }

if ! command -v docker >/dev/null; then
  apt-get update -q
  apt-get install -yq ca-certificates curl git
  curl -fsSL https://get.docker.com | sh
fi

REPO=$(meta instance/attributes/repo)
DIR=/opt/fabric7
if [ -d "$DIR/.git" ]; then git -C "$DIR" pull --ff-only; elif [ -n "$REPO" ]; then git clone --depth 1 "$REPO" "$DIR"; fi

DOMAIN=$(meta instance/attributes/domain)
if [ -z "$DOMAIN" ]; then
  IP=$(meta instance/network-interfaces/0/access-configs/0/external-ip)
  DOMAIN="${IP//./-}.sslip.io"
fi
echo "domain: $DOMAIN"

# The model: on only when the instance metadata says llm=true. It then uses this project's Vertex AI (Gemini)
# through the machine's service account (cloud-platform scope, Vertex AI User role); no key is stored.
LLM_ENABLED=$(meta instance/attributes/llm); LLM_ENABLED=${LLM_ENABLED:-false}
VERTEX_PROJECT_ID=""
if [ "$LLM_ENABLED" = "true" ]; then VERTEX_PROJECT_ID=$(meta project/project-id); fi
echo "model: $LLM_ENABLED"

# Optional static blog directory, served by Caddy at blog.$DOMAIN.
BLOG_REPO=$(meta instance/attributes/blog_repo)
BLOG_DIR=/opt/fabric7-blog
if [ -d "$BLOG_DIR/.git" ]; then git -C "$BLOG_DIR" pull --ff-only; elif [ -n "$BLOG_REPO" ]; then git clone --depth 1 "$BLOG_REPO" "$BLOG_DIR"; fi

cd "$DIR"
DOMAIN="$DOMAIN" LLM_ENABLED="$LLM_ENABLED" VERTEX_PROJECT_ID="$VERTEX_PROJECT_ID" BLOG_DIR="$BLOG_DIR" docker compose -f deploy/docker-compose.yml up -d --build
echo "== $(date -Is) Fabric7 is starting at https://$DOMAIN"
