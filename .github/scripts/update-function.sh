#!/usr/bin/env bash
# Point a Lambda function at an image and wait until it serves it.
# Usage: update-function.sh FUNCTION_NAME IMAGE_URI
set -euo pipefail

function_name=$1
image=$2

aws lambda update-function-code --function-name "$function_name" --image-uri "$image" \
  --query LastUpdateStatus --output text
# Until the update finishes, invocations still run the previous image.
aws lambda wait function-updated-v2 --function-name "$function_name"

deployed=$(aws lambda get-function --function-name "$function_name" \
  --query Code.ImageUri --output text)
if [ "$deployed" != "$image" ]; then
  echo "$function_name runs $deployed, not $image" >&2
  exit 1
fi
echo "$function_name runs $image"
