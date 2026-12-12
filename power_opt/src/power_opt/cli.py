from __future__ import annotations

import typer
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from pathlib import Path
from typing import Optional

from power_opt.daemon import PowerOptDaemon, run_daemon
from power_opt.config import load_config, CONFIG
from power_opt.storage import Storage
from power_opt.models.trainer import ModelTrainer
from power_opt.models.predictor import PowerPredictor

app = typer.Typer(name="power-opt", help="ML-based laptop power optimization daemon")
console = Console()


@app.command()
def start(
    config: str = typer.Option("config.toml", "--config", "-c", help="Path to config file"),
    foreground: bool = typer.Option(False, "--foreground", "-f", help="Run in foreground"),
):
    """Start the power optimization daemon."""
    console.print(Panel.fit("[bold green]Starting PowerOpt Daemon[/bold green]"))
    daemon = PowerOptDaemon(config)
    daemon.start()

    if foreground:
        try:
            while daemon._running:
                import time
                time.sleep(1.0)
        except KeyboardInterrupt:
            pass
        finally:
            daemon.stop()
    else:
        import sys
        console.print("[green]Daemon started in background[/green]")
        sys.exit(0)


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
    success = trainer.train(min_episodes=min_episodes)

    if success:
        console.print("[green]Training completed successfully[/green]")
    else:
        console.print("[red]Training failed[/red]")

    storage.close()


@app.command()
def benchmark(
    config: str = typer.Option("config.toml", "--config", "-c", help="Path to config file"),
    duration: int = typer.Option(300, "--duration", "-d", help="Duration per scenario in seconds"),
    scenarios: str = typer.Option("office,video,compile,idle", "--scenarios", "-s", help="Comma-separated scenarios"),
):
    """Run benchmark scenarios."""
    from power_opt.bench import BenchmarkRunner

    cfg = load_config(config)
    runner = BenchmarkRunner(cfg)

    scenario_list = [s.strip() for s in scenarios.split(",")]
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


@app.command()
def apply(
    profile: str = typer.Argument(..., help="Profile name: balanced, power_saver, performance, cool, video, compile"),
    config: str = typer.Option("config.toml", "--config", "-c", help="Path to config file"),
):
    """Manually apply a power profile."""
    from power_opt.actuator import Actuator
    from power_opt.config import load_config
    from power_opt.types import PowerProfile, CpuGovernor

    cfg = load_config(config)
    actuator = Actuator(cfg.safety)

    profiles = {
        "balanced": PowerProfile(governor=CpuGovernor.BALANCED, epp=50, gpu_power_limit_pct=80, brightness_pct=70),
        "power_saver": PowerProfile(governor=CpuGovernor.POWERSAVE, epp=100, gpu_power_limit_pct=50, brightness_pct=30),
        "performance": PowerProfile(governor=CpuGovernor.PERFORMANCE, epp=0, gpu_power_limit_pct=100, brightness_pct=100),
        "cool": PowerProfile(governor=CpuGovernor.POWERSAVE, epp=100, gpu_power_limit_pct=60, brightness_pct=40),
        "video": PowerProfile(governor=CpuGovernor.BALANCED, epp=50, gpu_power_limit_pct=70, brightness_pct=60),
        "compile": PowerProfile(governor=CpuGovernor.PERFORMANCE, epp=0, gpu_power_limit_pct=50, brightness_pct=50),
    }

    if profile not in profiles:
        console.print(f"[red]Unknown profile: {profile}[/red]")
        console.print(f"Available: {', '.join(profiles.keys())}")
        return

    result = actuator.apply(profiles[profile])
    if result.success:
        console.print(f"[green]Applied {profile} profile successfully[/green]")
    else:
        console.print(f"[red]Failed to apply profile: {result.error}[/red]")


@app.command()
def rollback(
    config: str = typer.Option("config.toml", "--config", "-c", help="Path to config file"),
):
    """Rollback to previous profile."""
    from power_opt.actuator import Actuator
    from power_opt.config import load_config

    cfg = load_config(config)
    actuator = Actuator(cfg.safety)

    if actuator.force_rollback():
        console.print("[green]Rollback successful[/green]")
    else:
        console.print("[red]Rollback failed[/red]")


@app.command()
def install_service(
    config: str = typer.Option("config.toml", "--config", "-c", help="Path to config file"),
):
    """Install as system service (Windows/Linux)."""
    import sys
    import subprocess
    from pathlib import Path

    if sys.platform == "win32":
        console.print("[yellow]Windows service installation not yet implemented[/yellow]")
    else:
        service_content = f"""[Unit]
Description=PowerOpt - ML Power Optimization Daemon
After=network.target

[Service]
Type=simple
User=root
WorkingDirectory={Path.cwd()}
ExecStart={sys.executable} -m power_opt.cli start --config {config} --foreground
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


if __name__ == "__main__":
    app()