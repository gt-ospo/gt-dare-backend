#!/usr/bin/env bash
# Keep the upstream Dockerfile and use the GT release base and CPU wheels in CI.
set -euo pipefail
image=${1:?Supply a local image tag}

if [[ $(grep -Ec '^FROM python:3\.13-slim( AS builder)?$' Dockerfile) != 2 ||
      $(grep -c '^RUN pip install ' Dockerfile) != 1 ]]; then
  echo 'Backend build changed. Review the GT Python and CPU pins.' >&2
  exit 1
fi
{
  sed -e 's|^FROM python:3\.13-slim|FROM docker.io/library/python:3.13-slim@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534|' \
      -e 's|^RUN pip install |RUN pip install torch==2.15.0+cpu torchvision==0.29.2+cpu |' Dockerfile
  cat .github/ci/Containerfile.append
} | docker build --file - --tag "$image" .
