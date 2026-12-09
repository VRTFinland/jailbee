"""Runner selection for restarting a live session."""

from typing import TYPE_CHECKING

import typer

from jailbee import agent_default, prompting
from jailbee.dashboard import agent_choice
from jailbee.orchestration.runner_model import model_tier

if TYPE_CHECKING:
    from jailbee.config import Config
    from jailbee.global_config import GlobalConfig
    from jailbee.incus import Incus


def select_runner(
    cfg: "Config",
    incus: "Incus",
    gcfg: "GlobalConfig",
    agent: str | None,
    profile: str | None,
    model: str | None,
    resume: bool | None,
    *,
    current: tuple[str | None, str | None, str | None] = (None, None, None),
) -> tuple[str, str | None, str | None, bool]:
    current_agent, current_profile, current_model = current
    offered = agent_default.catalog(cfg, incus, gcfg)
    if not cfg.litellm_view().config.enabled:
        offered = {k: v for k, v in offered.items() if k == "claude"}
    if agent is None:
        agent = prompting.choose_one(
            "agent",
            [prompting.Option(a, a, a) for a in agent_choice.runner_agents(len(offered) > 1)],
            question="Agent for this session:",
            default=(
                current_agent
                if current_agent in agent_choice.runner_agents(len(offered) > 1)
                else "claude"
            ),
            always_ask=True,
        )
    if agent not in ("claude", "claude-jb"):
        typer.echo(f"Unknown agent {agent!r}; choose from: claude, claude-jb", err=True)
        raise typer.Exit(2)
    if agent == "claude-jb":
        profiles = {k: v for k, v in offered.items() if k != "claude"}
        if not profiles:
            typer.echo("claude-jb is unavailable: no LiteLLM profiles", err=True)
            raise typer.Exit(5)
        if profile is None:
            default_profile = (
                current_profile if current_profile in profiles else next(iter(profiles))
            )
            profile = prompting.choose_one(
                "agent profile",
                agent_choice.profile_options(profiles, default_profile),
                question="Agent profile for this session:",
                default=default_profile,
                always_ask=True,
            )
    elif profile is not None:
        typer.echo("Plain claude does not accept a profile", err=True)
        raise typer.Exit(2)
    selected = profile or "claude"
    if selected not in offered:
        typer.echo(f"Unknown profile {selected!r}; choose from: {', '.join(offered)}", err=True)
        raise typer.Exit(5)
    if model in ("", "default"):
        model = None
    elif model is None:
        tier = model_tier(current_model) if current_model else None
        default_tier = tier if tier in offered[selected] else agent_choice.DEFAULT_TIER
        model = (
            prompting.choose_one(
                "model tier",
                agent_choice.tier_options(offered[selected], default_tier),
                question=f"Model tier for {selected}:",
                always_ask=True,
                default=default_tier,
            )
            or None
        )
    if model and model_tier(model) not in offered[selected]:
        typer.echo(
            f"Unavailable model tier {model!r}; choose from: {', '.join(offered[selected])}",
            err=True,
        )
        raise typer.Exit(5)
    if resume is None:
        resume = (
            prompting.choose_one(
                "conversation",
                [
                    prompting.Option("resume", "Resume", "resume"),
                    prompting.Option("fresh", "Fresh", "fresh"),
                ],
                question="Resume the conversation or start fresh?",
                default="resume",
                always_ask=True,
            )
            == "resume"
        )
    try:
        runner = agent_default.build_runner(selected, model)
    except agent_default.SelectionError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from exc
    issues = agent_default.problems(cfg, incus, gcfg, runner)
    if issues:
        typer.echo("; ".join(issues), err=True)
        raise typer.Exit(5)
    return agent, profile, model, resume
