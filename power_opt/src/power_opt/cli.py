from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from power_opt.actuator import Actuator
from power_opt.config import load_config, use_config
from power_opt.daemon import run_daemon, state_path_for
from power_opt.decision import PROFILE_NAMES, profile_from_config
from power_opt.models.predictor import PowerPredictor
from power_opt.models.trainer import ModelTrainer
from power_opt.storage import Storage

app = typer.Typer(name="power-opt", help="ML-based laptop power optimization daemon")
console = Console()


@app.command()
def start(
    config: str = typer.Option("config.toml", "--config", "-c", help="Path to config file"),
    foreground: bool = typer.Option(
        False, "--foreground", "-f", help="Accepted for compatibility; it always runs in front"
    ),
):
    """Run the power optimization daemon until Ctrl+C."""
    console.print(Panel.fit("[bold green]Starting PowerOpt Daemon[/bold green]"))
    run_daemon(config)


@app.command()
def status(
    config: str = typer.Option("config.toml", "--config", "-c", help="Path to config file"),
):
    """Show daemon status."""
    cfg = load_config(config)
    storage = Storage(cfg.daemon.db_path)
    stats = storage.get_stats()

    table = Table(title="PowerOpt Status")
    table.add_column("Metric", style="cyan")
    table.add_column("Value", style="green")

    table.add_row("Telemetry Samples", str(stats["telemetry_samples"]))
    table.add_row("Episodes Recorded", str(stats["episodes"]))
    table.add_row("Profiles Applied", str(stats["applied_profiles"]))
    table.add_row("Latest Telemetry", str(stats["latest_telemetry"] or "N/A"))
    table.add_row("Latest Episode", str(stats["latest_episode"] or "N/A"))

    predictor = PowerPredictor(cfg.daemon.model_dir)
    model_loaded = predictor.load()
    table.add_row("ML Model Ready", "Yes" if model_loaded else "No")

    console.print(table)
    storage.close()


@app.command()
def train(
    config: str = typer.Option("config.toml", "--config", "-c", help="Path to config file"),
    min_episodes: int = typer.Option(500, "--min-episodes", help="Minimum episodes for training"),
):
    """Train ML models from collected data."""
    cfg = load_config(config)
    storage = Storage(cfg.daemon.db_path)
    trainer = ModelTrainer(storage, cfg.daemon.model_dir)

    console.print("[yellow]Training models...[/yellow]")
    use_config(cfg)
    success = trainer.train(min_episodes=min_episodes)

    if success:
        console.print("[green]Training completed successfully[/green]")
    else:
        console.print("[red]Training failed: see the message above[/red]")
        storage.close()
        raise typer.Exit(1)

    storage.close()


@app.command()
def benchmark(
    config: str = typer.Option("config.toml", "--config", "-c", help="Path to config file"),
    duration: int = typer.Option(300, "--duration", "-d", help="Duration per scenario in seconds"),
    scenarios: str = typer.Option("office,video,compile,idle", "--scenarios", "-s", help="Comma-separated scenarios"),
):
    """Run benchmark scenarios."""
    from power_opt.bench import SCENARIOS, BenchmarkRunner

    cfg = load_config(config)
    runner = BenchmarkRunner(cfg)

    scenario_list = [s.strip() for s in scenarios.split(",") if s.strip()]
    unknown = [s for s in scenario_list if s not in SCENARIOS]
    if unknown:
        console.print(f"[red]Unknown scenarios: {', '.join(unknown)}[/red]")
        console.print(f"Available: {', '.join(SCENARIOS)}")
        raise typer.Exit(1)
    console.print(f"[yellow]Running benchmarks: {scenario_list}[/yellow]")

    results = runner.run_all(scenario_list, duration)

    table = Table(title="Benchmark Results")
    table.add_column("Scenario", style="cyan")
    table.add_column("Avg Power (W)", style="green")
    table.add_column("Avg Temp (°C)", style="yellow")
    table.add_column("Perf Score", style="magenta")

    for scenario, metrics in results.items():
        table.add_row(
            scenario,
            f"{metrics.get('avg_power_w', 0):.1f}",
            f"{metrics.get('avg_temp_c', 0):.1f}",
            f"{metrics.get('perf_score', 0):.2f}",
        )

    console.print(table)


def _actuator(config: str) -> Actuator:
    cfg = load_config(config)
    use_config(cfg)
    return Actuator(cfg.safety, state_path_for(cfg.daemon.db_path))


@app.command()
def apply(
    profile: str = typer.Argument(..., help=f"Profile name: {', '.join(PROFILE_NAMES)}"),
    config: str = typer.Option("config.toml", "--config", "-c", help="Path to config file"),
):
    """Manually apply a power profile."""
    if profile not in PROFILE_NAMES:
        console.print(f"[red]Unknown profile: {profile}[/red]")
        console.print(f"Available: {', '.join(PROFILE_NAMES)}")
        raise typer.Exit(1)

    actuator = _actuator(config)
    result = actuator.apply(profile_from_config(profile))
    if result.success:
        console.print(f"[green]Applied {profile} profile successfully[/green]")
    else:
        console.print(f"[red]Failed to apply profile: {result.error}[/red]")
        raise typer.Exit(1)


@app.command()
def rollback(
    config: str = typer.Option("config.toml", "--config", "-c", help="Path to config file"),
):
    """Restore the settings from before the last applied profile."""
    if _actuator(config).force_rollback():
        console.print("[green]Rollback successful[/green]")
    else:
        console.print("[red]Nothing to roll back, or restoring failed[/red]")
        raise typer.Exit(1)


@app.command()
def install_service(
    config: str = typer.Option("config.toml", "--config", "-c", help="Path to config file"),
):
    """Install as system service (Windows/Linux)."""
    if sys.platform == "win32":
        console.print(
            "[yellow]On Windows run scripts\\install_windows.ps1 -InstallService[/yellow]"
        )
    else:
        service_content = f"""[Unit]
Description=PowerOpt - ML Power Optimization Daemon
After=network.target

[Service]
Type=simple
User=root
WorkingDirectory={Path.cwd()}
ExecStart="{sys.executable}" -m power_opt.cli start --config "{config}" --foreground
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
"""
        service_path = Path("/etc/systemd/system/power-opt.service")
        try:
            service_path.write_text(service_content)
            subprocess.run(["systemctl", "daemon-reload"], check=True)
            subprocess.run(["systemctl", "enable", "power-opt"], check=True)
            console.print("[green]Service installed. Start with: systemctl start power-opt[/green]")
        except Exception as e:
            console.print(f"[red]Failed to install service: {e}[/red]")
            raise typer.Exit(1) from e


if __name__ == "__main__":
    app()