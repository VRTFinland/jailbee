"""Shared constants with no dependency on `config.py` or `init_command.py`.

A leaf module (imports nothing from `jailbee`) so that other leaf modules —
notably `agent_presets.py` — can import from it without creating an import
cycle back through `config.py`.

`config.py` and `init_command.py` import `SHARED_SUBDIRS` from here, so that
name stays reachable through either of them. The Claude host tuples do not:
`CLAUDE_API_HOSTS` and `CLAUDE_PLUGIN_HOSTS` moved here outright and are no
longer attributes of `jailbee.config` — import them from this module.
"""

from __future__ import annotations

# Hosts Claude Code reaches: api.anthropic.com (chat/completions),
# code.claude.com (in-CLI documentation links / /help), claude.ai (the
# `install.sh` bootstrap entry point — it 302-redirects to
# downloads.claude.ai, so the bare host is needed for the initial GET),
# and downloads.claude.ai (the redirect target: `latest` version pointer,
# `manifest.json` checksums, and the platform binary blob). Both
# `curl https://claude.ai/install.sh | bash` (run by `ensure-claude.sh`
# at `jailbee new` time) and `claude` self-updates use these. Added
# automatically by `Config.effective_egress_allow()` when `claude.enabled`
# so users don't have to know the Anthropic service topology. Note: the
# install now runs inside the (possibly strict-mode) container rather than
# the unrestricted golden-build container, so claude.ai must be on the ACL.
#
# platform.claude.com is the OAuth token endpoint `/login` posts the pasted
# code to (`/v1/oauth/token`), and mcp-proxy.anthropic.com carries the
# claude.ai connectors a signed-in session loads at start. Both share
# api.anthropic.com's anycast IP, so the IP-based ACL let them through
# without being listed; the egress proxy matches on the hostname and refused
# them — `/login` failed with "proxy refused the connection". Checked against
# Claude Code 2.1.289: every hostname it builds a request URL for.
CLAUDE_API_HOSTS: tuple[str, ...] = (
    "api.anthropic.com:443",
    "platform.claude.com:443",
    "mcp-proxy.anthropic.com:443",
    "code.claude.com:443",
    "claude.ai:443",
    "downloads.claude.ai:443",
)

# Hosts Claude Code's plugin/marketplace machinery reaches at session start
# and on `/plugin install` / `/reload-plugins`: GitHub for marketplace clones
# and content fetches.
# Added automatically by `Config.effective_egress_allow()` when both
# `claude.enabled` and `claude.plugins_enabled` are true so that skills,
# SessionStart hooks and plugin updates work in strict-mode containers.
# release-assets.githubusercontent.com is where a GitHub release download now
# redirects; it shares objects.githubusercontent.com's IPs, so only the egress
# proxy, which matches on the hostname, ever needed it listed.
#
# registry.npmjs.org is deliberately absent. A GitHub-sourced plugin of
# skills, hooks and commands never reaches it; only an `npm`-sourced plugin,
# a plugin shipping a package.json + lockfile, or an MCP server started with
# `npx` does. And the egress filter sees only the hostname, so an open npm
# registry is an upload channel (`npm publish` with any account's token). A
# repo whose plugins need it lists it in `egress_allow`. GitHub is the same
# kind of channel, which is why `plugins_enabled: false` exists.
CLAUDE_PLUGIN_HOSTS: tuple[str, ...] = (
    "github.com:443",
    "api.github.com:443",
    "raw.githubusercontent.com:443",
    "objects.githubusercontent.com:443",
    "release-assets.githubusercontent.com:443",
    "codeload.github.com:443",
)

# Pool roots are NOT listed here: which caches are pooled depends on the
# repo's config, so `init`/`apply` derive them from `pool.pools_for(cfg)`.
SHARED_SUBDIRS = (
    "caches/pnpm-store",
    "caches/gradle",
    "caches/npm",
    "caches/m2",
    "docker-registry",
    "ssh",
)


# The release that drops every pre-1.3.0 spelling still accepted today. One
# constant rather than a version literal per notice, so the promises cannot
# drift apart — before this existed, `chrome:` named 1.4.0, `.gie/config.yaml`
# named 2.0.0, and `jailbee chrome-pool` and `jailbee submodule checkout`
# named no version at all.
#
# Grep this name to enumerate what goes away in that release:
#   - `chrome:` config block   -> `browsers.chrome`   (config/loader.py)
#   - `ChromeConfig` alias     -> `BrowserConfig`     (config/models_tools.py)
#   - `.gie/config.yaml`       -> `.jailbee/config.yaml` (paths.py)
#   - `jailbee chrome-pool`    -> `jailbee pool`      (cli.py)
#   - `jailbee submodule checkout` -> `jailbee branch` (cli.py)
#
# Deliberately not covered: `golden.python`, `dashboard:` and
# `global.dashboard`. Those keys are already *ignored* rather than honoured,
# so they cannot break when they stop being read — their notices are cleanup
# advice with no deadline, and giving them a version would imply a behaviour
# change that will never come.
LEGACY_REMOVAL_VERSION = "2.0.0"

# The release that deletes the three `jailbee config migrate` moves that stay in
# 2.0 (`github-api-tokens`, `credentials-repos`, `egress-db-rows`) together
# with the `egress_override` table. Every kept piece names this constant in a
# comment, so `grep CONFIG_MIGRATE_REMOVAL_VERSION` lists what 2.1 deletes.
CONFIG_MIGRATE_REMOVAL_VERSION = "2.1.0"
