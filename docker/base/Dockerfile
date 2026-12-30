# Debian trixie-slim (tag trixie-20261218-slim), digest read on 2026-12-30.
FROM debian:trixie-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979
LABEL claudebot.image=1
RUN apt-get update \
 && apt-get install --yes --no-install-recommends ca-certificates python3 tzdata \
 && rm -rf /var/lib/apt/lists/* \
 && mkdir -p /home/claudebot
USER 65534:65534
