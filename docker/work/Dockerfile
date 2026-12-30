# Debian trixie-slim (tag trixie-20261218-slim), digest read on 2026-12-30.
# Not FROM claudebot-base: that name could be fetched from Docker Hub.
FROM debian:trixie-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979
LABEL claudebot.image=1
RUN apt-get update \
 && apt-get install --yes --no-install-recommends \
      build-essential ca-certificates curl ffmpeg file git jq less nodejs npm openssh-client \
      pkg-config procps python3 python3-pip python3-venv ripgrep sudo tzdata unzip wget xz-utils zip \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --gid 1001 claudebot \
 && useradd --uid 1001 --gid 1001 --create-home --shell /bin/bash claudebot \
 && echo 'claudebot ALL=(ALL:ALL) NOPASSWD: ALL' > /etc/sudoers.d/claudebot \
 && chmod 0440 /etc/sudoers.d/claudebot \
 && visudo -cf /etc/sudoers.d/claudebot
USER 1001:1001
WORKDIR /home/claudebot
