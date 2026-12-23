#!/usr/bin/env bash
# Exit on error
set -o errexit

pip install --no-cache-dir torch torchvision --index-url https://download.pytorch.org/whl/cpu
pip install --no-cache-dir -r requirements.txt
