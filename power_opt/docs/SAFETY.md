# PowerOpt Safety Documentation

## Safety Principles

1. **Fail-safe defaults**: Any failure → rollback to known-good state
2. **Defense in depth**: Multiple independent safety layers
3. **Minimal privilege**: Only required capabilities
4. **Observability**: Full audit trail of all changes
5. **User control**: Manual override always possible

## Safety Layers

### Layer 1: Configuration Validation
- Pydantic models enforce ranges on all parameters
- Profile generation respects min/max bounds
- Invalid configs rejected at startup

### Layer 2: Actuator Transaction
```python
with Transaction() as tx:
    tx.add(apply_cpu_governor(...))
    tx.add(apply_cpu_freq_limits(...))
    # ... all settings
# If any fails → full rollback
```

### Layer 3: Post-Apply Validation
After applying profile, monitor for 2 seconds:
- CPU temperature not rising > 5°C
- Frequencies actually changed
- No system freeze (heartbeat)
- No critical process termination

### Layer 4: Automatic Rollback
Triggers:
- Validation failure
- Temperature > threshold (90°C CPU, 85°C GPU)
- Application returns failure
- Consecutive failures > 3

Rollback restores:
- CPU governor, frequency limits, EPP
- GPU power limit
- Display brightness
- Background services

### Layer 5: Hard Constraints (Never Violated)
| Constraint | Value | Enforcement |
|------------|-------|-------------|
| CPU temp max | 90°C | Pre-check + validation |
| GPU temp max | 85°C | Pre-check + validation |
| Battery drain max | 30W | Profile rejection |
| Min brightness | 10% | Config clamp |
| Max freq change | 30%/step | Rate limiter |
| Min profile duration | 30s | Decision throttle |

## Risk Analysis

### Hardware Risks

| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| CPU overheating | Low | High | Temp monitoring, rollback, hard limit |
| GPU overheating | Low | High | Temp monitoring, power limit clamp |
| Voltage instability | Very Low | High | No voltage control in MVP |
| Fan failure | Very Low | Medium | Fan curve optional, not required |
| Battery damage | Low | High | Drain rate limit, charge monitoring |

### Software Risks

| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| Daemon crash | Low | Medium | Systemd/Windows service restart |
| Model corruption | Low | Low | Model versioning, fallback to heuristics |
| DB corruption | Very Low | Low | WAL mode, backup on startup |
| Permission loss | Low | Medium | Capability checks at startup |
| Explorer freeze | Very Low | High | Minimal UI, background only |

### Operational Risks

| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| User confusion | Medium | Low | Clear status CLI, logging |
| Conflict with vendor tools | Medium | Medium | Detection, documentation |
| Windows updates reset settings | Medium | Low | Service re-applies on wake |
| Sleep/wake issues | Low | Medium | Handle power events |

## Testing Safety

### Unit Tests
- `test_actuator_rollback.py`: Rollback on validation failure, apply failure, timeout
- `test_collector.py`: Collection continuity, error handling
- `test_decision.py`: Safety checks reject unsafe profiles

### Integration Tests
- Simulated thermal stress (mock temp > threshold)
- Simulated apply failures
- Consecutive failure counting
- Service restart recovery

### Fault Injection
```python
# Test rollback under various failures
mock_platform.validate_result = (False, "Overheat")
mock_platform.apply_gpu_power_limit = lambda x: False
mock_platform.apply_cpu_governor = lambda x: (_ for _ in ()).throw(Exception("WMI error"))
```

### Stress Testing
- Run daemon for 72h continuous
- Rapid profile switching (forced)
- Concurrent benchmark + daemon
- Sleep/wake cycles

## Deployment Safety

### Installation
- Linux: `cap_sys_admin`, `cap_sys_resource`, `cap_dac_override` only
- Windows: Service as `LocalSystem` with `SeSystemEnvironmentPrivilege`
- No kernel modules, no signed drivers required

### Uninstallation
```bash
# Linux
systemctl stop power-opt
systemctl disable power-opt
rm /etc/systemd/system/power-opt.service
systemctl daemon-reload

# Windows
sc stop PowerOpt
sc delete PowerOpt
```

### Rollback Procedure
1. `power-opt rollback` - immediate restore
2. `systemctl stop power-opt` / `sc stop PowerOpt` - stop daemon
3. OS power settings restored automatically

## Monitoring & Alerting

### Key Metrics to Watch
- `actuator.consecutive_failures` > 0
- `cpu_temp_c` > 80°C sustained
- `battery_power_w` > 25W on battery
- `model_ready` = false for > 24h

### Log Events
- `APPLIED`: Profile applied successfully
- `ROLLED_BACK`: Automatic rollback with reason
- `FAILED`: Apply failed, rollback executed
- `SKIPPED`: Profile unchanged or too soon
- `TRAINING`: Model retrain started/completed

### Health Check Endpoint
```bash
power-opt status
# Returns JSON with all safety-relevant state
```

## Incident Response

### Overheating
1. Daemon automatically rolls back at 90°C
2. Check `journalctl -u power-opt | grep ROLLED_BACK`
3. Verify cooling (dust, fan, thermal paste)
4. Adjust `cpu_temp_warn_c` lower if needed

### Battery Drain
1. Check `battery_power_w` in status
2. Verify `power_saver` profile applied on battery < 20%
3. Check for runaway background processes
4. Disable daemon temporarily: `systemctl stop power-opt`

### System Instability
1. Stop daemon immediately
2. Run `power-opt rollback`
3. Check `applied_profiles` table for recent changes
4. Report issue with logs and DB dump

## Compliance

- No persistent hardware modifications (BIOS, VBIOS)
- No voltage/clock changes beyond OS-supported ranges
- Respects OEM thermal policies
- Compatible with Windows Modern Standby / Linux suspend
- No telemetry sent off-device