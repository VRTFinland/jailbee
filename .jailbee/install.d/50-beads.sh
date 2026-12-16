#!/bin/bash
# 50-beads — beads (`bd`), this repo's local ticket tracker.
# Env: CONTAINER_USER
# Installs: /usr/bin/bd (npm global, system prefix)
#
# Repo-local snippet (dogfood): tickets split from a spec live in the shared
# beads database at .local/beads/ (docs/agents/issue-tracker.md). The npm
# package bundles the Go binary, so no postinstall download is needed. Needs
# Node from `golden.stacks.node` (30-nodejs runs before this snippet).
#
# The version is pinned: an older `bd` refuses a database a newer one has
# migrated ("schema version mismatch ... binary is stale"), so every container
# and the host must run the same release. Bump it here, rebuild with
# `jailbee base build`, and update the host's `bd` at the same time.
set -euo pipefail

BD_VERSION="1.4.0"

echo "==> Installing beads (bd) ${BD_VERSION}"
command -v npm >/dev/null || { echo "50-beads needs npm: enable golden.stacks.node" >&2; exit 1; }
# This script runs as root with umask 027; npm would leave the package
# unreadable to the dev user. root has no ~/.npmrc, so --prefix keeps the
# install out of any per-user npm prefix.
umask 022
npm install -g --prefix /usr "@beads/bd@${BD_VERSION}"

runuser -l "${CONTAINER_USER}" -c 'bd version'
