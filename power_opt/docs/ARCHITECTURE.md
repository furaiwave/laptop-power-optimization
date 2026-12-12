# PowerOpt Architecture Documentation

## Overview

PowerOpt is a daemon that continuously optimizes laptop power settings using machine learning. It collects telemetry, predicts outcomes for candidate power profiles, and applies the optimal profile with safety guarantees.

## System Components

### 1. Telemetry Collector (`collector.py`)

**Purpose**: Cross-platform hardware metrics collection at fixed interval (default 3s).

**Metrics Collected**:
- CPU: frequency (current/min/max), load %, temperature, package power (RAPL/WMI)
- GPU: load %, memory used, temperature, power draw, power limit
- Battery: percentage, charge/discharge rate (W), design capacity
- System: RAM %, disk I/O, network I/O
- Processes: top 5 by CPU usage
- Display: brightness, refresh rate

**Platform Abstraction**:
- Windows: `psutil` + `wmi` (WMI) + `powercfg`
- Linux: `psutil` + sysfs (`/sys/class/...`, `/sys/devices/...`) + `nvidia-smi`/`amdgpu`

**Output**: `TelemetrySample` dataclass → SQLite + callbacks

### 2. Feature Engineering (`features.py`)

**Purpose**: Transform raw telemetry window into fixed-size feature vector.

**Window**: Sliding window of last N samples (default 10 = 30s history)

**Features** (~40 dimensions):
- Current state: CPU load, temp, freq ratio, GPU load/temp, battery %, power, RAM %
- Trends: EWMA of CPU load, temp slope, battery drain rate, freq stability
- Context: hour of day, AC/battery, brightness, refresh rate
- App class (one-hot): office, video, compile, game, idle
- Top process type: browser, editor, terminal

### 3. Decision Engine (`decision.py`)

**Purpose**: Select optimal power profile for current context.

**Flow**:
```
Telemetry Window → Feature Vector → Candidate Profiles → ML Prediction → Pareto Filter → Policy Select → Profile
```

**Candidate Generation**: Grid search over config ranges (governor × epp × GPU limit × brightness × refresh)

**Pareto Filtering**: Keep non-dominated profiles (minimize power & temp, maximize perf)

**Policies**:
- `max_battery`: Minimize predicted power
- `max_perf`: Maximize predicted performance
- `cool`: Minimize predicted temperature
- `balanced` (default): Minimize power/perf ratio

**Exploration**: ε-greedy (default 30%) for data collection during learning phase

**Safety Checks**: Reject profiles violating thermal/battery constraints

### 4. Actuator (`actuator.py`)

**Purpose**: Apply power profile atomically with validation and rollback.

**Transaction Pattern**:
```
Snapshot → Apply All Settings → Validate (2s) → Commit or Rollback
```

**Settings Applied**:
- CPU: governor, frequency limits, EPP, turbo
- GPU: power limit, clock offset
- Display: brightness, refresh rate
- Thermal: fan curve
- Background services: disable/enable

**Rollback Triggers**:
- Temperature > threshold
- System freeze (heartbeat loss)
- Settings not applied (verification)
- Critical process crash

### 5. ML Models (`models/`)

**Architecture**: Three independent LightGBM regressors
- `model_power`: Predicts average power (W)
- `model_perf`: Predicts normalized performance (0-1)
- `model_temp`: Predicts peak CPU temperature (°C)

**Input**: Concatenated [context_features + profile_encoding] (~50 features)

**Profile Encoding** (9 features):
- Governor (0/1/2), EPP (0-1), min/max freq ratio, no_turbo (0/1)
- GPU limit (0-1), GPU offset (-1 to 1), brightness (0-1), refresh (0-1)

**Training Data**: Episodes from exploration + heuristic decisions
- Each episode: 30-300s stable profile → (context, profile, outcomes)
- Outcomes: avg_power, perf_score, avg_temp, max_temp

**Online Learning**: Daily incremental `fit(init_model=old, new_data)`

### 6. Exploration (`exploration.py`)

**Purpose**: Collect diverse training data during cold-start and continuously.

**Policy**: ε-greedy profile selection
- ε=0.3: 30% random valid profile, 70% heuristic/ML
- Episode: Apply profile → collect samples for min 60s → log episode

**Episode Outcomes**:
- Average power (CPU + GPU)
- Performance score (load × freq_ratio)
- Temperature stats
- Stability flag

### 7. Storage (`storage.py`)

**Backend**: SQLite with WAL mode for concurrent read/write

**Tables**:
- `telemetry`: Raw samples (time-series)
- `episodes`: Labeled training data (context, profile, outcomes)
- `applied_profiles`: Audit log of profile applications
- `model_metadata`: Model version, training timestamp, metrics

## Data Flow

```
┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│  Collector  │────▶│  SQLite     │◀───│  Trainer    │
│  (3s)       │     │  (telemetry)│     │  (daily)    │
└─────────────┘     └─────────────┘     └─────────────┘
       │                   │                   │
       ▼                   ▼                   ▼
┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│ Feature     │     │ Episodes    │     │  Models     │
│ Window      │────▶│ (labeled)   │────▶│ (LightGBM)  │
└─────────────┘     └─────────────┘     └─────────────┘
       │                   │                   │
       ▼                   ▼                   ▼
┌─────────────────────────────────────────────────┐
│            Decision Engine                      │
│  Features + Candidates → Predict → Pareto → Pick│
└─────────────────────────────────────────────────┘
       │
       ▼
┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│  Actuator   │────▶│  Validate   │────▶│  Episode    │
│  (apply)    │     │  (2s)       │     │  Logger     │
└─────────────┘     └─────────────┘     └─────────────┘
```

## Safety Architecture

### Hard Constraints (never violated)
```python
CPU_TEMP_MAX = 90°C
GPU_TEMP_MAX = 85°C
BATTERY_DRAIN_MAX = 30W
MIN_BRIGHTNESS = 10%
MAX_FREQ_CHANGE = 30% per step
MIN_PROFILE_DURATION = 30s
```

### Defense in Depth
1. **Config validation**: Pydantic models enforce ranges
2. **Actuator transaction**: Atomic apply + verification
3. **Post-apply monitoring**: 2s stability check
4. **Automatic rollback**: On any anomaly
5. **Failure tracking**: 3 consecutive failures → OS default
6. **Privilege separation**: Service runs with minimal required caps

## Platform-Specific Details

### Windows
- CPU: `powercfg /setactive` (scheme GUIDs), `PROCTHROTTLEMIN/MAX`
- GPU: `nvidia-smi -pl` (NVIDIA), WMI (Intel/AMD limited)
- Battery: `Win32_Battery`, `psutil.sensors_battery()`
- Thermal: `MSAcpi_ThermalZoneTemperature`
- Services: `sc config/stop`
- Privileges: `SeSystemEnvironmentPrivilege`, run as SYSTEM

### Linux
- CPU: `cpufreq` sysfs (governor, min/max freq), `energy_performance_preference`
- GPU: `nvidia-smi -pl`, `amdgpu pp_od_clk_voltage`
- Battery: `/sys/class/power_supply/BAT*/`
- Thermal: `/sys/class/thermal/thermal_zone*/temp`
- RAPL: `/sys/class/powercap/intel-rapl:*/energy_uj`
- Services: `systemctl stop/disable`
- Privileges: `cap_sys_admin`, `cap_sys_resource`, `cap_dac_override`

## Performance Targets

| Metric | Target |
|--------|--------|
| Collector CPU | < 0.5% (1 core) |
| Collector RAM | < 50 MB |
| Inference latency | < 1 ms |
| Model size | < 10 MB |
| Apply + validate | < 3 s |
| Rollback time | < 1 s |

## Configuration

All tunable parameters in `config.toml`:
- Daemon intervals
- Safety limits
- Profile grid ranges
- ML hyperparameters
- Exploration rate
- Predefined profiles

## Monitoring & Debugging

```bash
# Status
power-opt status

# Live logs
journalctl -u power-opt -f  # Linux
Get-EventLog -LogName Application -Source PowerOpt  # Windows

# Database inspection
sqlite3 power_opt.db "SELECT * FROM episodes ORDER BY timestamp DESC LIMIT 10;"
sqlite3 power_opt.db "SELECT * FROM applied_profiles ORDER BY timestamp DESC LIMIT 10;"

# Model inspection
python -c "from power_opt.models.predictor import PowerPredictor; p=PowerPredictor(); p.load(); print(p.get_feature_importance())"
```