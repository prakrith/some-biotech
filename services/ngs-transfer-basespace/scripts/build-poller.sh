#!/usr/bin/env bash
# Build the poller Lambda package: dist/poller.zip (Python 3.13, arm64).
# Contents: this service's code, requests + pyyaml (versions from uv.lock) and lims/fixtures.
# boto3 comes from the Lambda runtime. The poller doesn't import awscrt-dependent modules.
set -euo pipefail
cd "$(dirname "$0")/.."

rm -rf build/poller dist/poller.zip
mkdir -p build/poller dist

uv export --frozen --no-dev --no-hashes --no-emit-project --format requirements-txt \
  | grep -E '^(requests|pyyaml|urllib3|idna|certifi|charset-normalizer)==' \
  > build/poller-requirements.txt

uv pip install --quiet --target build/poller \
  --python-version 3.13 --python-platform aarch64-manylinux2014 --only-binary :all: \
  -r build/poller-requirements.txt

cp -R src/ngs_transfer_basespace build/poller/
mkdir -p build/poller/fixtures
cp ../../lims/fixtures/*.yaml build/poller/fixtures/
find build/poller -name __pycache__ -type d -prune -exec rm -rf {} +

# Fixed timestamps so unchanged code gives an identical zip (and no Lambda update).
find build/poller -exec touch -t 202601010000 {} +
(cd build/poller && find . -type f | LC_ALL=C sort | zip -q -X -9 ../../dist/poller.zip -@)
echo "dist/poller.zip ($(du -h dist/poller.zip | cut -f1))"
