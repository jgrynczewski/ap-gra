# Stages: base (deps with Piper + code), audio (voice model, narrator recordings
# of the built-in games), test (runs the tests, with Piper), app (the game
# server; Piper and the model stay in it - the game creator records new games
# while running, docs/kreator-gier.md).
#   docker build --target test .     -> tests; the build fails if a test fails
#   docker compose up -d --build     -> app (records only new / changed texts)
# Needs BuildKit (Docker 23+ default): the recordings and the voice model are
# kept in a build cache between builds.

# The base image is pinned by digest: with a bare tag, a refreshed python:3.12-slim
# on Docker Hub invalidates every layer (pip install too) and the update at the
# start of the AP computer runs out of time. Digest of the last good build on the
# AP computer (2026-12-20). To bump it on purpose: take the new digest
# (docker buildx imagetools inspect python:3.12-slim), rebuild on the AP computer
# over SSH before merging (README, "Aktualizacja"), then change it here.
FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14 AS base
WORKDIR /app
# All the packages before the code: a change in the code must not download them
# again (about 80 MB) - on a slow connection the update at the start of the AP
# computer ran out of its time. The pip cache also helps when python:3.12-slim changes.
COPY requirements.txt requirements-audio.txt ./
RUN --mount=type=cache,target=/root/.cache/pip pip install -r requirements.txt
RUN --mount=type=cache,target=/root/.cache/pip pip install -r requirements-audio.txt
COPY requirements-kompan.txt ./
RUN --mount=type=cache,target=/root/.cache/pip pip install -r requirements-kompan.txt
COPY engine engine
COPY api api
COPY kreator kreator
COPY kompan kompan
COPY rysownik rysownik
COPY scenariusz scenariusz

FROM base AS audio
COPY tools tools
# A scenario with errors (e.g. a scene text too long for the screen) stops the build
RUN python -m engine.check scenariusz/*.md
# The model goes into the image too (/app/models) - recording works offline
RUN --mount=type=cache,target=/cache \
    python -m tools.nagraj --models /cache/models --cache /cache/wav --out /app/audio scenariusz/*.md \
    && mkdir -p /app/models && cp /cache/models/*.onnx /cache/models/*.onnx.json /app/models/
ENV AP_GRA_MODELS=/app/models

FROM audio AS test
COPY requirements-dev.txt .
RUN pip install --no-cache-dir -r requirements-dev.txt
COPY tests tests
COPY play.py Dockerfile ./
RUN python -m unittest discover -s tests -v

FROM audio AS app
ARG AP_GRA_COMMIT=""
ENV AP_GRA_COMMIT=$AP_GRA_COMMIT
# Port next to the IoT hub (8765) on the AP computer
EXPOSE 8766
CMD ["uvicorn", "api.app:app", "--host", "0.0.0.0", "--port", "8766"]
