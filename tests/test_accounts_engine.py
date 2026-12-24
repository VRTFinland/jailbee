"""Engine tests driven by a fake adapter.

The fake is the point: every behaviour asserted here has to hold for an agent
that is not Claude, which is what makes the engine generic rather than Claude
with the names changed.
"""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from jailbee.accounts import models
from jailbee.accounts.adapters import base


class FakeAdapter:
    """A minimal agent: one credential file, identity inside it, no locks."""

    name = "fake"
    credential_file = "cred.json"
    refresh_token_key = "refresh"
    live_switch = True

    def __init__(self, home: Path, holder: Path | None = None) -> None:
        self._home = home
        self._holder = holder

    def config_home(self, cfg: Any) -> Path:
        return self._home

    def holder_override(self, cfg: Any) -> Path | None:
        return self._holder

    def grant_block(self, raw: str | None) -> dict[str, Any] | None:
        if raw is None:
            return None
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return None
        block = data.get("login")
        return block if isinstance(block, dict) else None

    def compose(self, target_raw: str, live_raw: str | None) -> str:
        return target_raw

    def locks(self, holder: Path) -> Any:
        return nullcontext()

    def account_at(
        self, holder: Path, found: Any, *, prefer: str, authoritative: Any
    ) -> models.LiveAccount | None:
        raw = holder / self.credential_file
        if not raw.exists():
            return None
        block = self.grant_block(raw.read_text(encoding="utf-8"))
        if block is None or not isinstance(block.get("email"), str):
            return None
        record = {"emailAddress": block["email"]}
        return models.LiveAccount(identity=models.Identity(email=block["email"]), record=record)

    def record_for(self, slot: models.Slot, raw: str) -> dict[str, Any] | None:
        return None

    def on_park(self, cfg: Any, holder: Path, parked: Path, account: Any) -> None:
        return None

    def on_activate(self, holder: Path, record: Any, credential_raw: str) -> None:
        return None

    def on_switch(
        self, found: Any, unreachable: Any, record: Any, authoritative: Any
    ) -> tuple[list[str], list[str]]:
        return [], list(unreachable)

    def sessions(self, found: Any) -> list[str]:
        return []

    def read_sessions(self, home: Path) -> list[models.AgentSession]:
        return []

    def locate_activity(
        self, config_home: Path, session: models.AgentSession
    ) -> models.ActivityPaths | None:
        return None

    def read_activity(
        self, paths: models.ActivityPaths, *, now: float
    ) -> models.AgentActivity | None:
        return None

    def latest_compaction(
        self, cfg: Any, session: models.AgentSession, *, now: float
    ) -> models.Compaction | None:
        return None

    def submitted_compaction(
        self, cfg: Any, session_id: str, command: str, *, at: Any, now: float, sends: int = 1
    ) -> models.SubmittedCompaction:
        return models.SubmittedCompaction("pending")

    def compact_prompt(
        self, cfg: Any, session: models.AgentSession, *, shells: Any
    ) -> models.CompactPrompt | None:
        return None

    def input_blocker(self, screen: models.Screen) -> str | None:
        return "unknown"

    def offered_turn(
        self, cfg: Any, session_id: str, request: str, *, accepted_at: Any, now: float
    ) -> models.OfferedTurn:
        return models.OfferedTurn("unproven")

    def compacted_since(
        self, cfg: Any, session_id: str, since: Any, *, now: float
    ) -> datetime | None:
        return None

    def session_home(self, cfg: Any, container: str) -> Path:
        return Path("/nonexistent") / container

    def resume_args(self, session_id: str) -> str | None:
        return None

    def session_exists(self, cfg: Any, container: str, session_id: str) -> bool:
        return False

    def resume_directory_error(self, paths: models.ActivityPaths, repo_dir: str) -> str | None:
        return None

    def blockers(self, cfg: Any, incus: Any, containers: Any) -> list[str]:
        return []

    def wiring(self, cfg: Any, group_dir: Path | None) -> base.Wiring:
        return base.Wiring(devices={}, env={})

    def prepare_config_home(self, cfg: Any, home: Path) -> None:
        return None

    def profile_has_group(self, cfg: Any) -> bool:
        return False

    def set_container_group(
        self, cfg: Any, incus: Any, container: str, group_dir: Path | None
    ) -> None:
        return None

    def clear_container_group(self, cfg: Any, incus: Any, container: str) -> None:
        return None


class NoLiveSwitchAdapter(FakeAdapter):
    """An agent whose running session cannot survive a switch.

    Phase 3's Codex adapter is the real one: its credential is a symlinked
    `auth.json` a running process holds open. Nothing in the tree sets
    `live_switch = False` yet, so without this fake the engine's only new
    logic — the `blockers` refusal in `park` and `switch` — never executes.
    """

    live_switch = False

    def __init__(
        self, home: Path, holder: Path | None = None, *, blocking: Sequence[str] = ("repo-x",)
    ) -> None:
        super().__init__(home, holder)
        self._blocking = list(blocking)
        self.asked: list[tuple[Any, tuple[str, ...]]] = []

    def blockers(self, cfg: Any, incus: Any, containers: Any) -> list[str]:
        self.asked.append((incus, tuple(containers)))
        return list(self._blocking)


def test_the_fake_adapter_satisfies_the_protocol(tmp_path: Path) -> None:
    adapter: base.AccountAdapter = FakeAdapter(tmp_path)
    assert isinstance(adapter, base.AccountAdapter)
    assert adapter.name == "fake"


def test_the_no_live_switch_adapter_satisfies_the_protocol(tmp_path: Path) -> None:
    adapter: base.AccountAdapter = NoLiveSwitchAdapter(tmp_path)
    assert isinstance(adapter, base.AccountAdapter)
    assert adapter.live_switch is False


def test_registry_returns_a_registered_adapter(tmp_path: Path) -> None:
    adapter = FakeAdapter(tmp_path)
    base.register(adapter)
    try:
        assert base.get_adapter("fake") is adapter
    finally:
        base.ADAPTERS.pop("fake", None)


def test_registry_raises_for_an_unknown_agent() -> None:
    with pytest.raises(KeyError):
        base.get_adapter("nosuchagent")


def test_group_members_include_repos_grouped_by_their_local_file(mocker, tmp_path, monkeypatch):
    from jailbee.accounts import engine
    from jailbee.config.local_layer import local_config_path
    from jailbee.global_config import GlobalConfig

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    mocker.patch.object(engine, "registered_repos", return_value=[("a", None), ("b", None)])
    path = local_config_path("b")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("credentials:\n  group: team\n")

    assert engine.group_member_prefixes(GlobalConfig(), "team") == ["b"]


def _write(path: Path, email: str, refresh: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"login": {"email": email, "refresh": refresh}}), encoding="utf-8")


@pytest.fixture
def fake_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An XDG data home the engine's store lands in."""
    monkeypatch.setattr("jailbee.paths.xdg_data_home", lambda: tmp_path / "xdg")
    return tmp_path


@pytest.fixture
def fake_adapter(tmp_path: Path) -> FakeAdapter:
    """A bare `FakeAdapter`, for tests that only need `adapter.name`."""
    return FakeAdapter(tmp_path / "home")


def test_park_moves_the_live_credential_into_the_store(fake_env: Path, mocker) -> None:
    from jailbee.accounts import engine

    home = fake_env / "home"
    adapter = FakeAdapter(home)
    _write(home / adapter.credential_file, "me@example.com", "r1")
    cfg = mocker.MagicMock(container_prefix="repo")
    gcfg = mocker.MagicMock()
    mocker.patch.object(engine, "members", return_value=([], []))

    change = engine.park(adapter, cfg, gcfg, authoritative={"repo"})

    assert change.parked_as == "me@example.com"
    assert not (home / adapter.credential_file).exists()
    assert (engine.store_dir(adapter) / "me@example.com.json").exists(), (
        "the login must be in the store, not deleted"
    )


def test_switch_never_leaves_one_grant_in_two_files(fake_env: Path, mocker) -> None:
    from jailbee.accounts import engine

    home = fake_env / "home"
    adapter = FakeAdapter(home)
    _write(home / adapter.credential_file, "live@example.com", "r-live")
    store = engine.store_dir(adapter)
    _write(store / "parked@example.com.json", "parked@example.com", "r-parked")
    cfg = mocker.MagicMock(container_prefix="repo")
    gcfg = mocker.MagicMock()
    mocker.patch.object(engine, "members", return_value=([], []))

    change = engine.switch(adapter, cfg, gcfg, "parked@example.com", authoritative={"repo"})

    assert change.activated == "parked@example.com"
    assert change.parked_as == "live@example.com"
    live = json.loads((home / adapter.credential_file).read_text(encoding="utf-8"))
    assert live["login"]["email"] == "parked@example.com"
    assert not (store / "parked@example.com.json").exists()
    assert (store / "live@example.com.json").exists()
    assert not list(store.glob("*.activating")), "no staging file may survive"


def test_switch_refuses_to_activate_the_live_slot(fake_env: Path, mocker) -> None:
    from jailbee.accounts import engine

    home = fake_env / "home"
    adapter = FakeAdapter(home)
    _write(home / adapter.credential_file, "me@example.com", "r1")
    cfg = mocker.MagicMock(container_prefix="repo")
    gcfg = mocker.MagicMock()
    mocker.patch.object(engine, "members", return_value=([], []))

    with pytest.raises(models.PoolError, match="already the live account"):
        engine.switch(adapter, cfg, gcfg, "me@example.com", authoritative={"repo"})


def test_park_refuses_before_writing_when_the_agent_is_running(fake_env: Path, mocker) -> None:
    """The refusal's contract is *before any write*, not merely "raises".

    Reordering the guard below `_park_locked` would still raise, and the
    login would already be in the store with the holder emptied — the exact
    state the refusal exists to prevent. So the assertions that matter are
    the ones about the filesystem.
    """
    from jailbee.accounts import engine

    home = fake_env / "home"
    adapter = NoLiveSwitchAdapter(home)
    live = home / adapter.credential_file
    _write(live, "me@example.com", "r1")
    before = live.read_text(encoding="utf-8")
    cfg = mocker.MagicMock(container_prefix="repo")
    gcfg = mocker.MagicMock()
    incus = mocker.MagicMock()
    mocker.patch.object(engine, "members", return_value=([], []))

    with pytest.raises(models.PoolError, match="fake is running in: repo-x"):
        engine.park(
            adapter,
            cfg,
            gcfg,
            authoritative={"repo"},
            incus=incus,
            holder_users=["repo-x", "repo-y"],
        )

    assert live.read_text(encoding="utf-8") == before, "the live credential must not move"
    assert not engine.store_dir(adapter).exists(), "nothing may reach the store"
    assert adapter.asked == [(incus, ("repo-x", "repo-y"))], (
        "the adapter is asked once, about the holder's containers"
    )


def test_switch_refuses_before_writing_when_the_agent_is_running(fake_env: Path, mocker) -> None:
    """As in `park`: the store and the live credential must be untouched."""
    from jailbee.accounts import engine

    home = fake_env / "home"
    adapter = NoLiveSwitchAdapter(home)
    live = home / adapter.credential_file
    _write(live, "live@example.com", "r-live")
    store = engine.store_dir(adapter)
    parked = store / "parked@example.com.json"
    _write(parked, "parked@example.com", "r-parked")
    live_before = live.read_text(encoding="utf-8")
    parked_before = parked.read_text(encoding="utf-8")
    cfg = mocker.MagicMock(container_prefix="repo")
    gcfg = mocker.MagicMock()
    incus = mocker.MagicMock()
    mocker.patch.object(engine, "members", return_value=([], []))

    with pytest.raises(models.PoolError, match="fake is running in: repo-x"):
        engine.switch(
            adapter,
            cfg,
            gcfg,
            "parked@example.com",
            authoritative={"repo"},
            incus=incus,
            holder_users=["repo-x"],
        )

    assert live.read_text(encoding="utf-8") == live_before, "the live credential must not move"
    assert parked.read_text(encoding="utf-8") == parked_before, "the target must not move"
    assert [p.name for p in store.iterdir()] == ["parked@example.com.json"], (
        "nothing staged, nothing parked"
    )


def test_switch_proceeds_when_nothing_is_running(fake_env: Path, mocker) -> None:
    """`live_switch = False` refuses only while `blockers` names something.

    Without this the refusal could be an unconditional one and both tests
    above would still pass.
    """
    from jailbee.accounts import engine

    home = fake_env / "home"
    adapter = NoLiveSwitchAdapter(home, blocking=())
    _write(home / adapter.credential_file, "live@example.com", "r-live")
    store = engine.store_dir(adapter)
    _write(store / "parked@example.com.json", "parked@example.com", "r-parked")
    cfg = mocker.MagicMock(container_prefix="repo")
    gcfg = mocker.MagicMock()
    mocker.patch.object(engine, "members", return_value=([], []))

    change = engine.switch(
        adapter,
        cfg,
        gcfg,
        "parked@example.com",
        authoritative={"repo"},
        incus=mocker.MagicMock(),
    )

    assert change.activated == "parked@example.com"
    assert change.parked_as == "live@example.com"


@pytest.mark.parametrize("command", ["park", "switch"])
def test_the_running_agent_check_cannot_be_skipped_without_an_incus(
    fake_env: Path, mocker, command: str
) -> None:
    """A missing `incus` raises, and keeps raising under `python -O`.

    The guard used to be a bare `assert`, which `-O` strips — leaving
    `adapter.blockers(cfg, None, ...)` called on the one adapter kind the
    guard exists for. `TypeError` is a real exception and cannot be
    optimised away; it is not `PoolError` because no user action causes it.
    """
    from jailbee.accounts import engine

    home = fake_env / "home"
    adapter = NoLiveSwitchAdapter(home)
    _write(home / adapter.credential_file, "live@example.com", "r-live")
    _write(engine.store_dir(adapter) / "parked@example.com.json", "parked@example.com", "r-parked")
    cfg = mocker.MagicMock(container_prefix="repo")
    gcfg = mocker.MagicMock()
    mocker.patch.object(engine, "members", return_value=([], []))

    with pytest.raises(TypeError, match="live_switch=False"):
        if command == "park":
            engine.park(adapter, cfg, gcfg, authoritative={"repo"})
        else:
            engine.switch(adapter, cfg, gcfg, "parked@example.com", authoritative={"repo"})

    assert adapter.asked == [], "the adapter must not be asked with a None incus"


def test_the_store_is_named_after_the_agent(fake_env: Path) -> None:
    from jailbee.accounts import engine

    adapter = FakeAdapter(fake_env / "home")
    assert engine.store_dir(adapter).parent.name == "fake-credentials"
    assert engine.store_dir(adapter).name == "_parked"


def test_account_store_is_inside_the_test_data_home(
    fake_adapter, isolated_xdg_data_home: Path
) -> None:
    from jailbee.accounts import engine

    assert Path(os.environ["XDG_DATA_HOME"]) == isolated_xdg_data_home
    assert engine.store_dir(fake_adapter).is_relative_to(isolated_xdg_data_home)


class CfgHomeAdapter(FakeAdapter):
    """A fake whose config home follows the config it is asked about.

    `FakeAdapter` answers one fixed home, which is all the store tests need.
    `engine.members` asks about *every* member config, so the group-resolution
    tests below need an adapter whose `config_home` is a function of the
    `Config` it is given.
    """

    def __init__(self, holder: Path | None = None) -> None:
        super().__init__(Path(), holder)

    def config_home(self, cfg: Any) -> Path:
        assert cfg.shared_dir is not None  # set by make_cfg
        return cfg.shared_dir


def test_members_resolves_a_shared_group_from_real_configs(
    tmp_path: Path, monkeypatch, mocker
) -> None:
    """The proof phase 1 lacked: real `Config`s, a real group resolution.

    Every earlier engine test patched `members` out, so nothing showed that the
    engine reads the *generic* `credential_group` rather than a Claude-era
    attribute. No `MagicMock` config: `members` must run against the real model.
    """
    from jailbee.accounts import engine
    from jailbee.global_config import GlobalConfig
    from tests.conftest import make_cfg

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    alpha_root = tmp_path / "alpha"
    beta_root = tmp_path / "beta"
    alpha_root.mkdir()
    beta_root.mkdir()
    alpha_home = tmp_path / "alpha-shared"
    beta_home = tmp_path / "beta-shared"
    caller = make_cfg(alpha_root, shared_dir=alpha_home)
    other = make_cfg(beta_root, shared_dir=beta_home)
    object.__setattr__(caller, "credential_group", "work")
    object.__setattr__(other, "credential_group", "work")

    adapter = CfgHomeAdapter()
    gcfg = GlobalConfig.model_validate({"credentials": {"group": "work"}})
    mocker.patch.object(
        engine,
        "registered_repos",
        return_value=[("alpha", alpha_root), ("beta", beta_root)],
    )
    mocker.patch("jailbee.config.load_repo_config", return_value=other)

    found, unreachable = engine.members(adapter, caller, gcfg)

    assert [m.container_prefix for m in found] == ["alpha", "beta"]
    assert [m.config_home for m in found] == [alpha_home, beta_home]
    assert unreachable == []


def test_members_of_an_ungrouped_real_config_skips_the_registry(
    tmp_path: Path, monkeypatch, mocker
) -> None:
    """A repo sharing no group is its own only member, with no registry read."""
    from jailbee.accounts import engine
    from jailbee.global_config import GlobalConfig
    from tests.conftest import make_cfg

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    home = tmp_path / "alpha-shared"
    caller = make_cfg(tmp_path / "alpha", shared_dir=home)
    adapter = CfgHomeAdapter()
    registry = mocker.patch.object(engine, "registered_repos", side_effect=AssertionError)

    found, unreachable = engine.members(adapter, caller, GlobalConfig())

    assert [(m.container_prefix, m.config_home) for m in found] == [("alpha", home)]
    assert unreachable == []
    registry.assert_not_called()


def test_live_account_refusal_names_the_canonical_command(fake_adapter) -> None:
    """The one wording for "that slot is the live login" points at the
    `jailbee account` tree, with the `-a` that names the adapter."""
    from jailbee.accounts import engine

    assert engine.live_account_refusal(fake_adapter, "me@x.com") == (
        "`me@x.com` is the live account — run `jailbee account park -a fake` first."
    )


def test_resolve_interactively_names_the_canonical_park_command(fake_adapter) -> None:
    """The empty-pool direction must not send the user to the deprecated
    `jailbee <agent> park` tree."""
    from jailbee.accounts import engine

    with pytest.raises(models.PoolError) as e:
        engine.resolve_interactively(
            fake_adapter,
            [],
            None,
            purpose="switch to",
            picker=lambda _slots: "never",
            is_interactive=lambda: True,
        )

    assert "jailbee account park -a fake" in str(e.value)


def test_the_duplicate_login_error_names_the_canonical_rm_command(fake_env: Path, mocker) -> None:
    """Parking a grant the store already holds names the escape as
    `jailbee account rm -a fake <slot>`."""
    from jailbee.accounts import engine

    home = fake_env / "home"
    adapter = FakeAdapter(home)
    _write(home / adapter.credential_file, "me@example.com", "r1")
    _write(engine.store_dir(adapter) / "me@example.com.json", "me@example.com", "r1")
    cfg = mocker.MagicMock(container_prefix="repo")
    gcfg = mocker.MagicMock()
    mocker.patch.object(engine, "members", return_value=([], []))

    with pytest.raises(models.PoolError) as e:
        engine.park(adapter, cfg, gcfg, authoritative={"repo"})

    assert "jailbee account rm -a fake me@example.com" in str(e.value)


def test_prepare_config_homes_serves_every_pooled_adapter(tmp_path, make_cfg):
    """`prepare_config_homes` had no direct test: its only coverage ran through
    `init_command` with Claude as the single adapter, so a Claude-hardcoded
    implementation would have passed. Each pooled agent must get its own home
    created and its own `prepare_config_home` called with it."""
    from jailbee.accounts.adapters import base
    from tests.conftest import with_agent

    seen: list[tuple[str, Path]] = []

    class _Adapter:
        credential_file = "cred.json"
        refresh_token_key = "refresh"
        live_switch = True

        def __init__(self, name: str) -> None:
            self.name = name

        def config_home(self, cfg):
            return cfg.shared_dir / self.name

        def prepare_config_home(self, cfg, home):
            seen.append((self.name, home))

    base.register(_Adapter("fakea"))
    base.register(_Adapter("fakeb"))
    cfg = make_cfg(tmp_path / "repo", shared_dir=tmp_path / "shared")
    cfg = with_agent(cfg, "fakea", enabled=True, command="fakea")
    cfg = with_agent(cfg, "fakeb", enabled=True, command="fakeb")
    try:
        base.prepare_config_homes(cfg)
    finally:
        base.ADAPTERS.pop("fakea", None)
        base.ADAPTERS.pop("fakeb", None)

    assert seen == [
        ("fakea", tmp_path / "shared" / "fakea"),
        ("fakeb", tmp_path / "shared" / "fakeb"),
    ]
    # Created before the call, not by it: a home an implementation writes into
    # has to exist first.
    assert (tmp_path / "shared" / "fakea").is_dir()
    assert (tmp_path / "shared" / "fakeb").is_dir()


def test_prepare_config_homes_skips_a_disabled_agent(tmp_path, make_cfg):
    from jailbee.accounts.adapters import base
    from tests.conftest import with_agent

    seen: list[str] = []

    class _Adapter:
        name = "fakea"
        credential_file = "cred.json"
        refresh_token_key = "refresh"
        live_switch = True

        def config_home(self, cfg):
            return cfg.shared_dir / self.name

        def prepare_config_home(self, cfg, home):
            seen.append(self.name)

    base.register(_Adapter())
    cfg = make_cfg(tmp_path / "repo", shared_dir=tmp_path / "shared")
    cfg = with_agent(cfg, "fakea", enabled=False, command="fakea")
    try:
        base.prepare_config_homes(cfg)
    finally:
        base.ADAPTERS.pop("fakea", None)

    assert seen == []
    assert not (tmp_path / "shared" / "fakea").exists()


def test_resolve_ref_raises_not_found_for_an_unknown_reference(tmp_path):
    """The type is the contract, not the message: a caller resolving one
    reference across several agents' pools moves on from this one."""
    from jailbee.accounts.engine import resolve_ref
    from jailbee.accounts.models import AccountNotFoundError, Slot

    slots = [Slot("me@x.com", tmp_path / "me.json", live=False)]

    with pytest.raises(AccountNotFoundError):
        resolve_ref("other@x.com", slots)


def test_resolve_ref_raises_ambiguous_for_an_email_with_several_grants(tmp_path):
    """And this one must stop the search: no `-a` picks between two grants of
    one email inside a single adapter, so swallowing it would act on whichever
    login another agent happened to match."""
    from jailbee.accounts.engine import resolve_ref
    from jailbee.accounts.models import AmbiguousAccountError, Slot

    # Two independent grants of one account, both carrying the `~`
    # disambiguator: they report the same email, and neither slot *name* is the
    # bare email, so the exact-name branch cannot resolve it either.
    slots = [
        Slot("me@x.com~a", tmp_path / "a.json", live=False),
        Slot("me@x.com~b", tmp_path / "b.json", live=False),
    ]
    assert [s.email for s in slots] == ["me@x.com", "me@x.com"]

    with pytest.raises(AmbiguousAccountError, match="matches several accounts"):
        resolve_ref("me@x.com", slots)


def test_resolve_ref_raises_ambiguous_when_two_files_carry_one_name(tmp_path):
    from jailbee.accounts.engine import resolve_ref
    from jailbee.accounts.models import AmbiguousAccountError, Slot

    slots = [
        Slot("me@x.com", tmp_path / "a.json", live=False),
        Slot("me@x.com", tmp_path / "b.json", live=False),
    ]

    with pytest.raises(AmbiguousAccountError, match="carried by 2 files"):
        resolve_ref("me@x.com", slots)


def test_both_failures_stay_pool_errors(tmp_path):
    """Every existing `except PoolError` call site has to keep working."""
    from jailbee.accounts.models import AccountNotFoundError, AmbiguousAccountError, PoolError

    assert issubclass(AccountNotFoundError, PoolError)
    assert issubclass(AmbiguousAccountError, PoolError)
