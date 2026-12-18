"""The schema introspection the editor generates its forms from."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import pytest
from pydantic import BaseModel, SecretStr

from jailbee.config import ClaudeAgentConfig, Config, HostMount
from jailbee.config_edit.schema import (
    Classified,
    FieldKind,
    FieldSpec,
    build_specs,
    classify,
    is_drilldown,
    rebase,
)
from jailbee.global_config import GlobalConfig
from tests.test_config_schema_closure import walk_models


class _Item(BaseModel):
    x: int = 0


def _spec(kind, *, secret=False):
    """A minimal `FieldSpec` of one `kind`, for `is_drilldown`'s own tests.

    Only `kind` and `secret` matter to `is_drilldown`; everything else is
    filled with a value that satisfies the dataclass but is never inspected.
    """
    return FieldSpec(
        path=("x",),
        label="x",
        kind=kind,
        description="d",
        default=None,
        secret=secret,
    )


@pytest.mark.parametrize(
    ("annotation", "expected"),
    [
        (bool, Classified(FieldKind.BOOL)),
        (str, Classified(FieldKind.STR)),
        (int, Classified(FieldKind.INT)),
        (float, Classified(FieldKind.FLOAT)),
        (Path, Classified(FieldKind.PATH)),
        (str | None, Classified(FieldKind.STR, optional=True)),
        (Path | None, Classified(FieldKind.PATH, optional=True)),
        (list[str], Classified(FieldKind.STR_LIST)),
        (list[str] | None, Classified(FieldKind.STR_LIST, optional=True)),
        (dict[str, str], Classified(FieldKind.STR_MAP)),
        (dict[str, str | None], Classified(FieldKind.STR_MAP)),
        (dict[str, bool], Classified(FieldKind.BOOL_MAP)),
        (dict[str, object], Classified(FieldKind.OPAQUE)),
        (list[_Item], Classified(FieldKind.MODEL_LIST, item_model=_Item)),
        (dict[str, _Item], Classified(FieldKind.MODEL_MAP, item_model=_Item)),
        (_Item, Classified(FieldKind.SUBMODEL, item_model=_Item)),
        (_Item | None, Classified(FieldKind.SUBMODEL, item_model=_Item, optional=True)),
        (
            Literal["strict", "loose"],
            Classified(FieldKind.CHOICE, choices=("strict", "loose")),
        ),
        (
            Literal["strict", "loose"] | None,
            Classified(FieldKind.CHOICE, choices=("strict", "loose"), optional=True),
        ),
    ],
)
def test_classify_maps_each_annotation_shape(annotation, expected):
    assert classify(annotation) == expected


def test_secret_map_is_flagged():
    """`github.api_tokens` must never be rendered like an ordinary string map."""
    result = classify(dict[str, SecretStr])
    assert result.kind is FieldKind.STR_MAP
    assert result.secret is True


def test_is_drilldown_covers_collections_and_a_secret_map():
    """Two families end up on a screen of their own, for two different
    reasons — see `is_drilldown`'s own docstring — and everything else edits
    in place."""
    assert is_drilldown(_spec(FieldKind.MODEL_LIST))
    assert is_drilldown(_spec(FieldKind.MODEL_MAP))
    assert is_drilldown(_spec(FieldKind.STR_MAP, secret=True))
    assert not is_drilldown(_spec(FieldKind.STR_MAP))
    assert not is_drilldown(_spec(FieldKind.STR))


@pytest.mark.parametrize(
    ("annotation", "choices"),
    [
        (bool | Literal["auto"], (True, False, "auto")),
        (Literal["auto", True, False], ("auto", True, False)),
        (bool | str, (True, False)),
        (str | int, ()),
    ],
)
def test_scalar_unions_carry_their_literal_choices_as_hints(annotation, choices):
    """A scalar union offers its literal arms, but free text must stay legal.

    `Stacks.java` is `bool | str`: `true` and a version string like "21"
    are both valid, so the two booleans are a suggestion list, not a
    closed set. `LooseAutoRevert.after` is `str | int` with no literal
    arm at all and offers nothing.
    """
    result = classify(annotation)
    assert result.kind is FieldKind.SCALAR_UNION
    assert result.choices == choices


def test_every_config_field_classifies():
    """The closure that makes "schema-driven" true rather than aspirational.

    A field the editor cannot classify would silently not appear in it.
    """
    unclassifiable = []
    for model in walk_models(Config, GlobalConfig, ClaudeAgentConfig):
        for name, info in model.model_fields.items():
            try:
                classify(info.annotation)
            except TypeError:
                unclassifiable.append(f"{model.__name__}.{name}")
    assert unclassifiable == []


def test_opaque_is_only_ever_the_intentionally_untyped_overlays():
    """OPAQUE means "no form can be generated" — a new one needs a decision.

    `scratch.config` is a free-form config overlay; `litellm.routes.*.params`
    passes raw LiteLLM parameters through. Neither has a schema to render.
    If another field lands here, either it needs a real
    `FieldKind` or the editor is about to hide it.
    """
    opaque = [
        f"{model.__name__}.{name}"
        for model in walk_models(Config, GlobalConfig, ClaudeAgentConfig)
        for name, info in model.model_fields.items()
        if classify(info.annotation).kind is FieldKind.OPAQUE
    ]
    assert sorted(opaque) == ["LiteLLMRoute.params", "ScratchConfig.config"]


def test_container_prefix_is_editable_and_documented():
    """A real YAML key, not a computed attribute.

    `_build_config_from_dict` tells users to "Set `container_prefix:` ...
    explicitly", so the editor must be able to. Only the *fallback* is
    computed.
    """
    from jailbee.config_edit.schema import COMPUTED_FIELDS

    assert ("Config", "container_prefix") not in COMPUTED_FIELDS
    info = Config.model_fields["container_prefix"]
    assert (info.description or "").strip()


def test_computed_fields_are_the_four_that_have_no_yaml_key():
    from jailbee.config_edit.schema import COMPUTED_FIELDS

    assert COMPUTED_FIELDS == frozenset(
        {
            ("Config", "repo_root"),
            ("Config", "default_branch"),
            ("Config", "upstream_remote"),
            ("Config", "credential_group"),
        }
    )


def _by_path(specs, dotted):
    wanted = tuple(dotted.split("."))
    matches = [s for s in specs if s.path == wanted]
    assert matches, f"no spec for {dotted}"
    return matches[0]


def test_build_specs_returns_leaves_with_dotted_paths():
    from jailbee.config_edit.schema import build_specs

    specs = build_specs(Config)
    paths = {s.path for s in specs}
    assert ("gpg", "enabled") in paths
    assert ("gpg",) not in paths, "a SUBMODEL is recursed into, not emitted"
    assert ("terminal", "kitty", "enabled") in paths, "recursion is not depth-limited"


def test_build_specs_carries_label_description_and_default():
    from jailbee.config_edit.schema import build_specs

    spec = _by_path(build_specs(Config), "jetbrains.ide")
    assert spec.label == "ide"
    assert spec.kind is FieldKind.CHOICE
    assert "idea" in spec.choices
    assert spec.default == "idea"
    assert spec.description.strip()


def test_build_specs_omits_computed_fields():
    from jailbee.config_edit.schema import build_specs

    paths = {s.path for s in build_specs(Config)}
    for computed in (
        "repo_root",
        "default_branch",
        "upstream_remote",
        "credential_group",
    ):
        assert (computed,) not in paths
    assert ("container_prefix",) in paths


def test_collections_of_models_stay_leaves():
    """`host_mounts` is one row list, not six flattened HostMount fields.

    Flattening would produce `host_mounts.host` — a path that means
    nothing, because there are N mounts. The drill-down screen renders
    `item_model` instead.
    """
    from jailbee.config.models_host import HostMount
    from jailbee.config_edit.schema import build_specs

    spec = _by_path(build_specs(Config), "host_mounts")
    assert spec.kind is FieldKind.MODEL_LIST
    assert spec.item_model is HostMount
    assert not any(s.path[:1] == ("host_mounts",) and len(s.path) > 1 for s in build_specs(Config))


def test_build_specs_covers_every_config_leaf():
    """95 leaves under Config, 39 under GlobalConfig, as measured.

    A count, not a list: it fails loudly when a field is added or a
    recursion rule changes, and the reviewer then decides which.

    The plan's task-3 brief said 76 for `Config`. That count predates a
    later task that removed `container_prefix` from `COMPUTED_FIELDS` —
    turning it from an excluded computed attribute into an editable leaf
    and adding exactly one to the count: 76 + 1 = 77. The gui-apps plan's
    Task 2 then added a `source` field to the (Chrome-turned-)Browser
    config model, adding one more: 77 + 1 = 78. Task 4 then replaced the
    `chrome: BrowserConfig` field (a SUBMODEL recursed into 6 leaves) with
    `browsers: BrowsersConfig` (`default` + `chrome` + `firefox`, each of
    the latter two a 6-leaf `BrowserConfig`, so 1 + 6 + 6 = 13 leaves) and
    added `apps: dict[str, AppEntry]`, a MODEL_MAP that stays a single
    leaf rather than being recursed into: 78 - 6 + 13 + 1 = 86. The shared
    `browsers.url` then added one more: 86 + 1 = 87 — and that increment is
    the proof the field is editable at all, since nothing was added to the
    curated list or to `schema.py` for it. The git-bridge-tags plan Task 1
    then added `pull.tags`, `pull.ff`, `push.tags`, `push.ff`, four fields
    to support tag and fast-forward policies: 87 + 4 = 91. `container.path`
    (repo-configurable PATH additions) then added one: 91 + 1 = 92 — and that
    increment is the whole `config edit` story for it, since nothing was added
    to `schema.py` or the curated `BASIC_FIELDS` list. `gui.dbus` and
    `gui.audio` (the opt-in host desktop sockets) then added two: 92 + 2 = 94.
    `GlobalConfig`'s pre-LiteLLM 28 includes the `config_edit.write_policy` added in
    Task 1, the `update_check` bool, and the `install_host_skills` bool:
    plain scalar fields on `GlobalConfig`, so `jailbee config edit` offers
    them without anything being added to `schema.py` for them. The remote
    fields come from `remote.ssh`, a `RemoteSSHConfig` recursed into `listen`,
    `port`, `dashboard`, `shell`, `exec`, `default_entrypoint`,
    `restrict_host`, `gui`, `files`, `network`, `excluded_repos`, and its nested `commands` policy's
    `mode` and `allow`.
    `dashboard.auto_hide.hide_first` adds one editable global leaf (deprecated
    and inert, but still editable like `dashboard.fields`/`hide`).
    The five `litellm` leaves (`enabled`, `version`, `default_profile`,
    `routes`, `profiles`) add 5 to GlobalConfig: 28 + 5 = 33.
    Phase 2 of LiteLLM adds `accounts`, `egress` and `extra`: 33 + 3 = 36.
    Phase 3 of LiteLLM adds `autostart`: 36 + 1 = 37. The host-level
    `agent_instructions` field makes 38, `remote.ssh.gui` made 39 (its split
    into `rdp`/`waypipe` makes 52), and `remote.ssh.files` 40.
    The `pr` block (`agent`, `ai_description`, `ai_branch`, `prompt`, `model`,
    `timeout`) adds six repo-level leaves: 95 + 6 = 101. The Claude agent's
    old `ai_pr_*` fields were not counted, since `agents` is a map the editor
    does not recurse into.
    The `egress_proxy_always` bool (always-on egress proxy control) adds one:
    101 + 1 = 102. `gui.wayland` (on-demand or always socket attach) adds one: 102 + 1 = 103.
    `dashboard.refresh` (`interval`, `git_interval`, `git`) adds three: 40 + 3 = 43.
    `remote.ssh.network` makes 44. `default_command` makes 45.
    `dashboard.refresh.agent_activity` makes 46. `dashboard.mouse` makes 47.
    The two `mount_auto_revert` policy leaves (`enabled`, `after`) bring both
    models to 105 repo and 49 global leaves.
    `remote.ssh.mount_roots` and `remote.ssh.mounts` make 51.
    The `git` block (`identity`, `user.name`, `user.email`) adds three repo
    leaves: 105 + 3 = 108. `defaults.cpu_share` (host CPU weight for containers)
    adds one more: 108 + 1 = 109. `container.tmpfs` (`enabled`, `size`) adds two:
    109 + 2 = 111. The host-level `orchestration` block (`profiles`,
    `default_profile`) brings the global model to 54 leaves.
    `remote.ssh.orchestration` makes 55. `agents.default_runner` is editable
    as its `agent`, `profile` and `model` leaves at each layer, with save-time
    validation enforcing Runner's cross-field constraints.
    """
    from jailbee.config_edit.schema import build_specs

    # Services add a model-map leaf; fork.warm_paths adds a string-list leaf;
    # golden.docker_seed contributes its four editable submodel leaves.
    # github.project and the host-local github.projects add two editable leaves.
    # Retiring `github.api_tokens` in 2.0 removes one leaf: 125 - 1 = 124.
    # The retired `dashboard:` block and `golden.python` remove three more: 121.
    assert len(build_specs(Config)) == 121
    # remote.ssh.gpg adds one opt-in global boolean.
    # remote.web adds the ten `RemotePolicy` leaves: 59 + 10 = 69.
    # The web server's `listen`, `port` and `auth.enabled` make 72;
    # `auth.allow_unauthenticated_remote` makes 73.
    # Upload settings add four editable fields. Replacing remote.web.files' bool
    # with four file-reader settings adds three leaves: 79 + 3 = 82.
    # `dashboard.notifications` adds enabled, method, osc9 and types: 86.
    # Removing the host `orchestration.default_runner` drops its three leaves: 83.
    # The retired `dashboard.fields`, `.hide` and `.auto_hide` drop three more: 80.
    specs = build_specs(GlobalConfig)
    # `credentials.repos` retired in 2.0: 80 - 1 = 79.
    # `dashboard.prompt_cache_ttl` (a model-list leaf) makes 80.
    # The SSH and web credential_groups and repo_remove unlocks add four booleans.
    # The independent remote terminal notification switch adds one boolean.
    # Archive expiry adds one editable scalar union.
    # `context_levels` adds a host-only model-list leaf.
    # The SSH upload cap adds one editable integer in bytes.
    assert len(specs) == 88
    max_file_size = _by_path(specs, "remote.ssh.max_file_size")
    assert max_file_size.kind == FieldKind.INT
    assert max_file_size.default == 68_719_476_736
    assert _by_path(specs, "context_levels").kind == FieldKind.MODEL_LIST
    archive_expiry = _by_path(specs, "dashboard.notifications.archive_expiry")
    assert archive_expiry.kind == FieldKind.SCALAR_UNION
    assert archive_expiry.default == "1h"
    remote_notifications = _by_path(specs, "dashboard.notifications.remote.enabled")
    assert remote_notifications.kind == FieldKind.BOOL
    assert remote_notifications.default is False
    for transport in ("ssh", "web"):
        spec = _by_path(specs, f"remote.{transport}.repo_remove")
        assert spec.kind == FieldKind.BOOL
        assert spec.default is False
    assert {s.path for s in specs if s.path[:3] == ("remote", "web", "files")} == {
        ("remote", "web", "files", "enabled"),
        ("remote", "web", "files", "max_view_mib"),
        ("remote", "web", "files", "max_download_mib"),
        ("remote", "web", "files", "max_dir_entries"),
    }


def test_a_default_factory_field_reports_its_real_default():
    """`shared_caches` and `pooled_caches` use default_factory.

    Read as `FieldInfo.default` those are `PydanticUndefined`, which the
    help pane would render as the literal string "PydanticUndefined". The
    factory has to be called.
    """
    from jailbee.config_edit.schema import build_specs

    specs = build_specs(Config)
    caches = _by_path(specs, "shared_caches").default
    assert isinstance(caches, list) and caches, "the default set of shared caches"
    assert _by_path(specs, "pooled_caches").default == {}
    assert _by_path(specs, "egress_allow").default == []


def test_shared_caches_default_is_plain_data_not_model_instances():
    """`_default_shared_caches()` returns real `SharedCache` instances, not
    raw dicts — the only `default_factory` in the schema that does.

    Every consumer of `FieldSpec.default` assumes the shape a raw YAML load
    produces: `state._dig`'s `isinstance(node, dict)` checks, and ultimately
    `config_writer.patch_yaml`, which cannot represent a pydantic model at
    all. A model instance surviving into `.default` reaches the YAML writer
    the moment a structural edit (`add_entry`, i.e. `n`) folds an unset
    collection's default into what gets staged and saved — see
    `test_adding_a_shared_cache_entry_over_the_default_produces_writable_yaml`
    in `test_config_edit_state.py` for the crash this pins from the other
    end. `_default_of`'s `to_raw` is what normalises it; this asserts its
    output rather than testing `to_raw` in isolation, since `.default` is
    the one place any caller actually reads it.
    """
    from jailbee.config_edit.schema import build_specs

    caches = _by_path(build_specs(Config), "shared_caches").default
    assert isinstance(caches, list) and caches
    for cache in caches:
        assert isinstance(cache, dict), f"expected plain dict, got {type(cache)!r}"
        assert not any(isinstance(v, BaseModel) for v in cache.values())


def test_global_specs_routes_host_level_keys_to_globalconfig():
    """`docker_registry_mirror` means a different model on each side.

    In `global.yaml` it is the mirror daemon's own settings (port,
    data_dir, image); in a repo config it is
    `DockerRegistryMirrorRepoConfig`, which only has `extra_registries`.
    """
    from jailbee.config_edit.schema import global_specs, repo_specs

    global_paths = {s.path for s in global_specs()}
    repo_paths = {s.path for s in repo_specs()}

    assert ("docker_registry_mirror", "port") in global_paths
    assert ("docker_registry_mirror", "port") not in repo_paths
    assert ("docker_registry_mirror", "extra_registries") in repo_paths
    assert ("docker_registry_mirror", "extra_registries") not in global_paths


def test_global_specs_keeps_the_config_overlay_keys():
    from jailbee.config_edit.schema import global_specs

    paths = {s.path for s in global_specs()}
    assert ("gpg", "enabled") in paths
    assert ("host_mounts",) in paths
    assert ("credentials", "group") in paths, "host-level, from GlobalConfig"
    assert ("credentials", "repos") not in paths, "retired in 2.0"
    # The editor exposes the generic key only: a legacy `claude_credentials`
    # row would offer the user a key the loader folds away on the next load.
    assert not any(path and path[0] == "claude_credentials" for path in paths)


def test_loose_auto_revert_appears_once_on_the_config_side():
    """Declared on both models, but not host-level, so YAML routes it to Config.

    `GlobalConfig.loose_auto_revert` is unreachable from YAML —
    `_load_unsanitized` validates only the host-level subset. Emitting
    both copies would show the user a duplicate section.
    """
    from jailbee.config_edit.schema import global_specs

    enabled = [s for s in global_specs() if s.path == ("loose_auto_revert", "enabled")]
    assert len(enabled) == 1


def test_global_only_keys_is_the_documented_ban_list():
    """Pins the top-level keys wholly refused in a repo config.

    The loader is the source of truth; this only holds `GLOBAL_ONLY_KEYS`
    to the list as documented, so a silent edit to the constant is caught.
    It does not derive the list from the loader, so it cannot notice the
    loader growing a sixth ban.

    The credentials block spellings and computed-field names are pinned.
    GitHub is deliberately absent: the loader permits only
    `github: {enabled: false}` in repo configs.
    """
    from jailbee.config_edit.schema import GLOBAL_ONLY_KEYS

    assert GLOBAL_ONLY_KEYS == frozenset(
        {
            "credentials",
            "claude_credentials",
            "credential_group",
            "claude_credentials_dir",
        }
    )


def test_github_enabled_stays_in_the_repo_tree_as_the_safe_exception():
    """Repo configs may disable GitHub, but may not enable it or store secrets."""
    from jailbee.config_edit.schema import repo_specs

    assert ("github", "enabled") in {s.path for s in repo_specs()}


def test_every_basic_path_exists_in_a_layer_tree():
    """A curated path that had fallen out of one tree would silently curate
    nothing there — checking the **union** of both trees would miss exactly
    that, since the same path can still be found in the other one.

    `_HOST_LEVEL_KEYS` paths are the documented exception (spec 10.2): those
    legitimately live in only one tree (`global_specs()`'s host half has no
    repo counterpart), so they are checked against the union instead.

    Exact-match, unlike `test_default_view_paths_all_resolve` below, which
    also accepts a curated path that is a real leaf's *prefix*, not a leaf
    itself. Keep both: the prefix-tolerant test alone would let a curated
    non-leaf slip through unnoticed.
    """
    from jailbee.config.common import _HOST_LEVEL_KEYS
    from jailbee.config_edit.schema import BASIC_FIELDS, global_specs, repo_specs

    repo_paths = {s.path for s in repo_specs()}
    global_paths = {s.path for s in global_specs()}
    for path in BASIC_FIELDS:
        if path[0] in _HOST_LEVEL_KEYS:
            assert path in repo_paths or path in global_paths, path
            continue
        assert path in repo_paths, f"{path} missing from repo_specs()"
        assert path in global_paths, f"{path} missing from global_specs()"


def test_basic_set_is_a_readable_shortlist():
    """Spec 2.7 sizes it at ~25-30 of 90 leaves; a bloated set is no filter."""
    from jailbee.config_edit.schema import BASIC_FIELDS

    assert 20 <= len(BASIC_FIELDS) <= 35


def test_basic_fields_count_matches_the_docstring():
    """The docstring's "The N paths the default view shows" is a plain
    comment, pinned by nothing — it has already drifted twice (28 was
    already wrong before Task 19's `apps` addition made it 30, which this
    task's `browsers.default` addition then made 31). A comment that has
    been wrong twice will be wrong a third time; this failing loudly, with
    a message naming the fix, is cheaper than a fourth drift going unnoticed.
    """
    from jailbee.config_edit.schema import BASIC_FIELDS

    assert len(BASIC_FIELDS) == 31, (
        "BASIC_FIELDS changed size — update the docstring's "
        '"The N paths the default view shows" to match.'
    )


def test_a_spec_defaults_to_advanced():
    """The safe direction: a field nobody curated must not sneak into the
    short list."""
    from jailbee.config_edit.schema import FieldSpec

    invented = FieldSpec(
        path=("something", "new"),
        label="new",
        kind=FieldKind.BOOL,
        description="x",
        default=False,
    )
    assert invented.advanced is True


def test_the_most_used_keys_are_not_advanced():
    from jailbee.config_edit.schema import repo_specs

    specs = {s.path: s for s in repo_specs()}
    for dotted in (
        "container_prefix",
        "defaults.network",
        "egress_allow",
        "golden.stacks.node",
        "jetbrains.enabled",
    ):
        assert specs[tuple(dotted.split("."))].advanced is False, dotted


def test_default_view_paths_all_resolve():
    """A stale path in `BASIC_FIELDS` is invisible: the editor silently shows
    one fewer field than the curators intended. Every curated path must
    resolve against the generated tree — either as an exact leaf, or (for a
    curated section like `golden`, which is never itself a leaf) as a
    prefix of one.

    Being prefix-tolerant, this test alone would let through a curated
    entry that is a prefix of a real leaf but not itself one (no such
    entry exists in `BASIC_FIELDS` today). The exact-match guard for that
    is `test_every_basic_path_exists_in_a_layer_tree` above — keep both.
    """
    from jailbee.config_edit.schema import BASIC_FIELDS, global_specs, repo_specs

    known = {spec.path for spec in repo_specs()} | {spec.path for spec in global_specs()}
    prefixes = {p[:i] for p in known for i in range(1, len(p) + 1)}
    missing = [p for p in BASIC_FIELDS if p not in prefixes]
    assert missing == []


def test_browser_switches_and_apps_are_curated():
    """Task 4 curated the two browser switches; Task 19 adds `apps` and
    `browsers.default`.

    `browsers.default` earns its place for a concrete reason:
    `jailbee browser` exits 2 and tells the user to set it when two
    browsers are enabled and no default is chosen — leaving the field
    behind "show all" would point the user at a setting the default view
    does not show them.

    A curated path silently dropped (e.g. by a stale rename) would leave
    `advanced` at its safe-default `True` and vanish from the default view.
    """
    from jailbee.config_edit.schema import repo_specs

    specs = {s.path: s for s in repo_specs()}
    for path in (
        ("browsers", "chrome", "enabled"),
        ("browsers", "firefox", "enabled"),
        ("browsers", "default"),
        ("apps",),
    ):
        assert specs[path].advanced is False, path


def test_an_uncurated_key_is_advanced():
    from jailbee.config_edit.schema import repo_specs

    specs = {s.path: s for s in repo_specs()}
    assert specs[("ssh", "seed_from_host")].advanced is True
    assert specs[("jetbrains", "share_idea")].advanced is True


def test_config_edit_is_editable_in_the_global_tree_only():
    """The write policy is a global-layer setting, so only that tree offers it."""
    from jailbee.config_edit.schema import global_specs, repo_specs

    global_paths = {s.path for s in global_specs()}
    repo_paths = {s.path for s in repo_specs()}
    assert ("config_edit", "write_policy") in global_paths
    assert ("config_edit", "write_policy") not in repo_paths


def test_remote_is_editable_in_the_global_tree_only():
    """Remote access is a host policy, so the repo editor must not expose it."""
    from jailbee.config_edit.schema import global_specs, repo_specs

    global_paths = {s.path for s in global_specs()}
    repo_paths = {s.path for s in repo_specs()}

    assert ("remote", "ssh", "listen") in global_paths
    assert ("remote", "ssh", "commands", "mode") in global_paths
    assert not any(path[:1] == ("remote",) for path in repo_paths)


def test_litellm_is_editable_in_the_global_tree_only():
    """Host proxy configuration must not appear in a committed repo config."""
    from jailbee.config_edit.schema import global_specs, repo_specs

    global_paths = {s.path for s in global_specs()}
    repo_paths = {s.path for s in repo_specs()}

    assert ("litellm", "enabled") in global_paths
    assert ("litellm", "routes") in global_paths
    assert ("litellm", "profiles") in global_paths
    assert not any(path[:1] == ("litellm",) for path in repo_paths)


def test_rebase_prefixes_every_path_and_clears_the_advanced_filter():
    """Entry specs are addressed by their full path, and are never 'advanced'.

    `build_specs` marks a field advanced when its path is not in `BASIC_FIELDS`,
    and no entry path ever is — so without this an entry form would render empty
    until the user pressed `a`.
    """
    specs = build_specs(HostMount)

    got = rebase(specs, ("host_mounts", 1))

    assert [s.path for s in got] == [
        ("host_mounts", 1, "host"),
        ("host_mounts", 1, "container"),
        ("host_mounts", 1, "readonly"),
    ]
    assert all(not s.advanced for s in got)
    assert [s.label for s in got] == ["host", "container", "readonly"]


def test_a_union_of_model_lists_is_one_drill_down_collection():
    """`list[A] | list[B]` is one collection in two shapes, not a scalar.

    `autostart.on_create` / `on_start` became
    `list[AutostartStep] | list[AutostartStage]` when stages were added, and
    the union arm of `classify` had nothing for it: both fell through to
    `SCALAR_UNION`. `test_every_config_field_classifies` stayed green — that
    is a known kind — while the editor lost the drill-down entirely, offered
    a one-line text prompt seeded with the `repr` of its own entries, and
    answered "that key is not a collection" to `n`/`x`/`J`/`K`.
    """
    from jailbee.config.models_agents import AutostartStage, AutostartStep

    result = classify(list[AutostartStep] | list[AutostartStage])

    assert result.kind is FieldKind.MODEL_LIST
    assert result.item_model is AutostartStep
    assert result.item_models == (AutostartStep, AutostartStage)


def test_autostart_triggers_are_drill_downs_in_the_repo_tree():
    """The end-to-end shape of the above, as the editor reads it."""
    from jailbee.config_edit.schema import repo_specs

    specs = {s.path: s for s in repo_specs()}

    for path in (("autostart", "on_create"), ("autostart", "on_start")):
        assert specs[path].kind is FieldKind.MODEL_LIST, path
        assert is_drilldown(specs[path]), path


@pytest.mark.parametrize(
    ("annotation"),
    [
        list[_Item] | str,
        list[_Item] | list[str],
        str | int,
    ],
)
def test_a_union_that_is_not_all_model_lists_stays_a_scalar_union(annotation):
    """Only a union of *model* lists is a collection.

    Anything else — a model list beside a scalar, or beside a list of
    strings — has no single form to draw, and guessing an arm would be worse
    than the honest `SCALAR_UNION`.
    """
    assert classify(annotation).kind is FieldKind.SCALAR_UNION


def _autostart_spec():
    from jailbee.config_edit.schema import repo_specs

    return next(s for s in repo_specs() if s.path == ("autostart", "on_start"))


def test_entry_model_reads_an_entry_s_own_keys():
    """A written entry says which shape it is: `run` is a step's, `stage` a
    stage's, and neither model would accept the other's key."""
    from jailbee.config.models_agents import AutostartStage, AutostartStep
    from jailbee.config_edit.schema import entry_model

    spec = _autostart_spec()

    assert entry_model(spec, {"name": "a", "run": "echo", "mounts": ["c"]}) is AutostartStep
    assert entry_model(spec, {"stage": "build", "chains": []}) is AutostartStage


def test_entry_model_takes_a_new_entry_s_shape_from_its_siblings():
    """`add_entry` appends `{}`, which identifies nothing on its own.

    Falling back to the first arm would open a *step* form on a list of
    stages — and the loader rejects a trigger that mixes the two, so the
    user would fill the form in and only learn at save time.
    """
    from jailbee.config.models_agents import AutostartStage, AutostartStep
    from jailbee.config_edit.schema import entry_model

    spec = _autostart_spec()
    stages = [{"stage": "build", "chains": []}, {}]
    steps = [{"name": "a", "run": "echo"}, {}]

    assert entry_model(spec, {}, stages) is AutostartStage
    assert entry_model(spec, {}, steps) is AutostartStep
    assert entry_model(spec, {}, []) is AutostartStep


def test_entry_model_ignores_an_entry_that_fits_both_arms():
    """`network:` is declared on the step *and* on the stage, so an entry
    holding only that is no evidence — the siblings decide instead."""
    from jailbee.config.models_agents import AutostartStage
    from jailbee.config_edit.schema import entry_model

    spec = _autostart_spec()
    ambiguous = {"network": "loose"}

    assert entry_model(spec, ambiguous, [{"stage": "build"}, ambiguous]) is AutostartStage


def test_entry_model_is_the_item_model_for_an_ordinary_collection():
    from jailbee.config_edit.schema import entry_model, repo_specs

    spec = next(s for s in repo_specs() if s.path == ("host_mounts",))

    assert entry_model(spec, {"host": "/x"}) is HostMount


def _mentions_model(annotation) -> bool:
    """Whether a `BaseModel` subclass appears anywhere in this annotation.

    Recursive because the model is rarely the annotation itself: it is the
    item type of a list, the value type of a dict, one arm of a union, or
    one of those inside another.
    """
    from jailbee.config_edit.schema import _is_model, _strip_annotated

    ann = _strip_annotated(annotation)
    if _is_model(ann):
        return True
    from typing import get_args

    return any(_mentions_model(arg) for arg in get_args(ann))


_MODEL_KINDS = {FieldKind.MODEL_LIST, FieldKind.MODEL_MAP, FieldKind.SUBMODEL}


def test_every_model_bearing_field_classifies_to_a_model_kind():
    """The closure `test_every_config_field_classifies` is not.

    That one asserts only that `classify` does not *raise*, so it stayed
    green the day `autostart.on_create` became
    `list[AutostartStep] | list[AutostartStage]` and started classifying as
    `SCALAR_UNION` — a known kind, and a text prompt where a drill-down
    belongs. Degrading into a *wrong* kind is the failure mode that matters,
    and it is invisible to a "does it classify" test.

    A field whose annotation mentions a model has a form to draw, so it must
    land on one of the three kinds that draw one. Nothing else in the schema
    mentions a model: `OPAQUE`'s only instance (`ScratchConfig.config`,
    `dict[str, object]`) mentions none, and neither do the scalar unions
    (`net.after`, `golden.java`, `golden.node`). This is the general form of
    the regression this task found, and it is what stops the next
    model-bearing field from silently becoming a text prompt.
    """
    degraded = []
    for model in walk_models(Config, GlobalConfig, ClaudeAgentConfig):
        for name, info in model.model_fields.items():
            if not _mentions_model(info.annotation):
                continue
            kind = classify(info.annotation).kind
            if kind not in _MODEL_KINDS:
                degraded.append(f"{model.__name__}.{name} -> {kind.value}")
    assert degraded == []


def test_the_model_bearing_closure_actually_has_fields_to_check():
    """A vacuous closure passes forever. This pins that it is not one."""
    checked = [
        f"{model.__name__}.{name}"
        for model in walk_models(Config, GlobalConfig, ClaudeAgentConfig)
        for name, info in model.model_fields.items()
        if _mentions_model(info.annotation)
    ]
    assert len(checked) > 10
    assert "Autostart.on_start" in checked


def test_an_optional_union_of_model_lists_keeps_every_arm():
    """`classify`'s single-arm branch must not drop `item_models`.

    It rebuilds `Classified` field by field, so a field added to that
    dataclass is lost there by construction unless it is passed on. No
    config field has this shape today — `A | B | None` flattens, so a union
    of model lists reaches the multi-arm branch instead — but wrapping the
    union in an `Annotated` (which pydantic does all over) stops the
    flattening and routes it straight through the branch that would drop it.
    Losing `item_models` there would silently take the collection back to a
    single-shape one: `entry_model` would stop discriminating and every
    entry would draw the first arm's form.
    """
    from typing import Annotated

    class _A(BaseModel):
        a: int = 0

    class _B(BaseModel):
        b: int = 0

    result = classify(Annotated[list[_A] | list[_B], "meta"] | None)

    assert result.kind is FieldKind.MODEL_LIST
    assert result.optional is True
    assert result.item_model is _A
    assert result.item_models == (_A, _B)


def test_litellm_autostart_is_a_global_leaf():
    from jailbee.config_edit.schema import global_specs

    assert ("litellm", "autostart") in {s.path for s in global_specs()}


def test_profile_instructions_is_a_multiline_optional_str():
    from jailbee.config.models_litellm import LiteLLMProfile
    from jailbee.config_edit.schema import FieldKind, build_specs

    spec = _by_path(build_specs(LiteLLMProfile), "instructions")
    assert spec.kind is FieldKind.STR
    assert spec.multiline is True and spec.optional is True


def test_no_root_field_is_multiline():
    """`multiline` is opt-in per field; the entry form of a profile is the only user."""
    from jailbee.config import Config
    from jailbee.config_edit.schema import build_specs
    from jailbee.global_config import GlobalConfig

    assert not any(s.multiline for s in (*build_specs(Config), *build_specs(GlobalConfig)))


def test_orchestration_trees_per_layer():
    from jailbee.config_edit.schema import global_specs, local_specs, repo_specs

    repo = {s.path for s in repo_specs()}
    glob = {s.path for s in global_specs()}
    local = {s.path for s in local_specs()}
    assert ("orchestration", "allowed") in repo
    assert not any(p[:2] == ("orchestration", "profiles") for p in repo)
    assert any(p[:2] == ("orchestration", "profiles") for p in glob)
    assert any(p[:2] == ("orchestration", "profiles") for p in local)
    assert ("orchestration", "allowed") not in local


def test_runner_config_is_editable_as_fields_in_each_layer():
    from jailbee.config_edit.schema import FieldKind, global_specs, local_specs, repo_specs

    expected = {
        ("agents", "default_runner", "agent"): FieldKind.CHOICE,
        ("agents", "default_runner", "profile"): FieldKind.STR,
        ("agents", "default_runner", "model"): FieldKind.STR,
    }
    for specs in (repo_specs(), global_specs(), local_specs()):
        by_path = {spec.path: spec for spec in specs}
        for path, kind in expected.items():
            assert by_path[path].kind is kind
            assert by_path[path].optional is (path[-1] != "agent")
