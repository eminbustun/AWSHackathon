#!/usr/bin/env bash
# Build the AgentCore direct-code-deploy zip (linux/arm64, Python 3.13) for the sentinel agent.
set -euo pipefail
cd "$(dirname "$0")/.."
OUT=build/sentinel
rm -rf "$OUT" build/sentinel.zip && mkdir -p "$OUT"
uv pip install --quiet --target "$OUT" --python-platform aarch64-manylinux2014 --python-version 3.13 \
  "strands-agents>=1.69" "boto3>=1.35" "pydantic>=2.8" "pyyaml>=6.0" "bedrock-agentcore>=1.0"
cp -R common agents tools safety data "$OUT"/
mkdir -p "$OUT/deploy" && cp deploy/sentinel_app.py "$OUT/deploy/"
find "$OUT" -name "__pycache__" -type d -prune -exec rm -rf {} +
rm -rf "$OUT/data/kb-docs" "$OUT"/*.dist-info/RECORD 2>/dev/null || true
(cd "$OUT" && zip -qr ../sentinel.zip .)
ls -lh build/sentinel.zip
