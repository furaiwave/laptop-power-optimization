# PowerOpt: ML-based Laptop Power Optimization

An intelligent daemon that automatically tunes laptop power settings (CPU frequency, GPU limits, display brightness, thermal curves) using machine learning to balance performance, battery life, and temperature.

## Features

- **Cross-platform**: Windows 10/11 and Linux (systemd)
- **ML-driven**: LightGBM models predict power/performance/temperature for each profile
- **Safe**: Transactional apply with automatic rollback on instability
- **Adaptive**: Online learning from real usage patterns
- **Lightweight**: <50MB RAM, <1ms inference, <0.5% CPU overhead

## Quick Start

### Linux

```bash
# Clone and install
git clone https://github.com/your-repo/power-opt
cd power-opt
chmod +x scripts/install_linux.sh
./scripts/install_linux.sh

# Activate and run
source .venv/bin/activate
power-opt start --foreground

# Or install as service
power-opt install-service
sudo systemctl start power-opt
```

### Windows (PowerShell as Administrator)

```powershell
git clone https://github.com/your-repo/power-opt
cd power-opt
.\scripts\install_windows.ps1

# Activate and run
.\.venv\Scripts\Activate.ps1
power-opt start --foreground

# Install as service (Admin)
.\scripts\install_windows.ps1 -InstallService
```

## Usage

```bash
# Start daemon
power-opt start [--config config.toml] [--foreground]

# Check status
power-opt status

# Train models manually
power-opt train [--min-episodes 500]

# Run benchmarks
power-opt benchmark --scenarios office,video,compile,idle --duration 300

# Apply profile manually
power-opt apply balanced|power_saver|performance|cool|video|compile

# Rollback to safe defaults
power-opt rollback
```

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                      POWER-OPT DAEMON                           │
├──────────────────┬──────────────────┬───────────────────────────┤
│  COLLECTOR       │  DECISION ENGINE │  ACTUATOR                 │
│  (every 3s)      │  (every 30s)     │  (transactional)          │
├──────────────────┼──────────────────┼───────────────────────────┤
│ • CPU freq/load  │ • Feature vector │ • Apply power profile     │
│ • GPU load/temp  │   assembly       │   (atomic transaction)    │
│ • Battery: W, %  │ • Model inference│ • Validate post-apply     │
│   charge rate    │   (LightGBM)     │   (2s monitoring)         │
│ • Thermals       │ • Policy select  │ • Rollback on anomaly     │
│ • Active processes│  (Pareto front) │ • Log outcome to SQLite   │
│ • Display state  │ • Explore/exploit│                           │
└──────────────────┴──────────────────┴───────────────────────────┘
```

### Components

| Module | Responsibility |
|--------|----------------|
| `collector.py` | Cross-platform telemetry (psutil + WMI/sysfs) |
| `platform/` | Windows (WMI/powercfg) / Linux (sysfs/cpupower/nvidia-smi) |
| `actuator.py` | Safe profile application with rollback |
| `decision.py` | Heuristic + ML-based profile selection |
| `features.py` | Sliding window feature engineering |
| `models/` | LightGBM training (power/perf/temp) + inference |
| `exploration.py` | ε-greedy exploration for data collection |
| `storage.py` | SQLite persistence (WAL mode) |
| `daemon.py` | Main loop, scheduling, coordination |

## Configuration

Edit `config.toml` to customize:

```toml
[daemon]
collect_interval_sec = 3
decision_interval_sec = 30

[safety]
cpu_temp_max_c = 90
max_freq_change_ratio = 0.3

[ml]
exploration_rate = 0.3
retrain_interval_hours = 24
```

## Model Training

1. **Cold start** (first 2-3 days): Heuristic rules + random exploration
2. **Data collection**: Episodes logged with (context, profile, outcomes)
3. **Training**: 3 LightGBM regressors (power, performance, temperature)
4. **Inference**: Predict outcomes for candidate profiles → Pareto filter → policy select
5. **Online update**: Daily incremental retraining with new episodes

## Safety

- All changes wrapped in transaction with full rollback
- Hard limits: CPU < 90°C, GPU < 85°C, brightness ≥ 10%
- Max frequency change per step: 30%
- Minimum profile duration: 30 seconds
- Consecutive failure limit: 3 → fallback to OS default

## Benchmarking

```bash
power-opt benchmark --scenarios office,video,compile,idle,game --duration 300
```

Compares against baselines: OS defaults, TLP/ThrottleStop, manual profiles.

## Requirements

- Python 3.11+
- Linux: `lm-sensors`, `cpupower`, `nvidia-smi` (optional)
- Windows: WMI access, `powercfg`, `nvidia-smi` (optional)
- Admin/root for power management

## License

MIT