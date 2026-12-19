#!/bin/bash
# Runs before every scheduled build (ExecStartPre in tribune-build.service).
# Pulls the latest code from GitHub, so `git push` is all it takes to deploy.
# It never blocks the build: if the pull fails, the build runs with the code already here.
# Untracked files (config.yaml, .env, .token, out/, public/, .venv/) are never touched.
#
# The whole script sits in a function so bash reads it fully before running:
# the pull may replace this very file.
main() {
  set -u
  local app before after
  app="$(cd "$(dirname "$0")/.." && pwd)"
  cd "$app" || exit 0
  echo "[update] $(date '+%Y-%m-%d %H:%M:%S')"
  if [ ! -d .git ]; then
    echo "[update] not a git checkout, skipping"
    return 0
  fi
  before="$(git rev-parse HEAD)"
  if ! git pull --ff-only -q; then
    echo "[update] git pull failed, building with ${before:0:7}"
    return 0
  fi
  after="$(git rev-parse HEAD)"
  if [ "$before" = "$after" ]; then
    echo "[update] already up to date (${after:0:7})"
    return 0
  fi
  echo "[update] ${before:0:7} -> ${after:0:7}"
  git log --oneline "$before..$after" | sed 's/^/[update]   /'
  if git diff --name-only "$before" "$after" | grep -qx 'deploy/requirements.txt'; then
    echo "[update] requirements changed, installing"
    .venv/bin/pip install -r deploy/requirements.txt -q || echo "[update] pip install failed"
  fi
  if git diff --name-only "$before" "$after" | grep -qx 'deploy/vps_setup.sh'; then
    echo "[update] vps_setup.sh changed: re-run it by hand to apply server changes"
  fi
  return 0
}
main "$@"
exit 0
