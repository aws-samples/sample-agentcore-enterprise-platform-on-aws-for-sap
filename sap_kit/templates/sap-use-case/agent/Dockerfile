# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0

# The build context is this folder: RuntimeStack zips it and builds the image remotely for
# arm64. kit/ links into sap_kit/, and the asset copies the files the links point to, so a
# fix there reaches this image at the next deploy.
FROM public.ecr.aws/docker/library/python:3.13-slim

WORKDIR /app

ENV DOCKER_CONTAINER=1 \
    OTEL_PYTHON_LOG_CORRELATION=true \
    PYTHONUNBUFFERED=1

COPY requirements.txt requirements.txt
RUN pip install --no-cache-dir -r requirements.txt && \
    pip install --no-cache-dir aws-opentelemetry-distro==0.10.1

RUN useradd -m -u 1000 bedrock_agentcore
USER bedrock_agentcore

EXPOSE 8080

COPY agent.py .
COPY kit/ kit/

# nosemgrep: prefer-json-notation — HEALTHCHECK CMD needs shell form for || exit 1
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8080/ping', timeout=2)" || exit 1

CMD ["opentelemetry-instrument", "python", "-m", "agent"]
