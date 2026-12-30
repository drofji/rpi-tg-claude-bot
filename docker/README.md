# Container images

**Not used yet.** Nothing builds or installs these images; the bot still runs
directly on the computer.

- `base/`: for the bot and the knowledge service (`claudebot-base:1`):
  ca-certificates, python3, tzdata; user `nobody` unless the start says otherwise.
- `work/`: for Claude (`claudebot-work:1`): build tools, git, Node, Python, ffmpeg,
  ripgrep and more; user `claudebot` (1001) with `sudo` without password inside the
  container. Claude Code is not in the image, it lives in the home folder.

Requirements: Docker 26 or newer, about 3 GB of free space. There is nothing to
configure.

## New base digest

Both `FROM` lines pin the same index for all architectures. Without Docker:

```sh
T=$(curl -s "https://auth.docker.io/token?service=registry.docker.io&scope=repository:library/debian:pull" | jq -r .token)
curl -s -H "Authorization: Bearer $T" -H "Accept: application/vnd.oci.image.index.v1+json" \
  https://registry-1.docker.io/v2/library/debian/manifests/trixie-slim -o index.json
sha256sum index.json    # this is the digest; compare with the tag page on hub.docker.com
```

Put it into both `FROM` lines and later raise `IMAGE_VERSION` in
`system/claudebot-container`. `jq` may be replaced by `python3`. The digest pins only
the base: the apt packages are those of the day of the build.
