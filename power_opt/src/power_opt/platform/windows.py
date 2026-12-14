from __future__ import annotations

import logging
import re
import subprocess
import threading
import time

import psutil
import pythoncom
import wmi

from power_opt.platform import BatteryInfo, CpuInfo, DisplayInfo, PlatformInterface
from power_opt.types import CpuGovernor, Platform, SystemSnapshot

logger = logging.getLogger(__name__)

SCHEMES = {
    CpuGovernor.POWERSAVE: "a1841308-3541-4fab-bc81-f71556f20b4a",
    CpuGovernor.BALANCED: "381b4222-f694-41f0-9685-ff5bb260df2e",
    CpuGovernor.PERFORMANCE: "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c",
}
# processor settings of a power plan that this program changes
SETTINGS = ("PROCTHROTTLEMIN", "PROCTHROTTLEMAX", "PERFEPP", "PERFBOOSTMODE")
GUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
HEX = re.compile(r"0x[0-9a-fA-F]{8}")


def _powercfg(*args: str) -> str:
    """Output of powercfg; raises when the command fails."""
    return subprocess.run(
        ["powercfg", *args],
        check=True,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=10,
    ).stdout


def active_scheme() -> str | None:
    """GUID of the active plan. Plan names are translated, so they cannot be matched."""
    try:
        match = GUID.search(_powercfg("/getactivescheme"))
    except (OSError, subprocess.SubprocessError):
        return None
    return match.group(0) if match else None


def read_setting(scheme: str, name: str) -> tuple[int, int] | None:
    """(plugged in, on battery) values, None if the machine does not have the setting."""
    try:
        output = _powercfg("/qh", scheme, "SUB_PROCESSOR", name)
    except (OSError, subprocess.SubprocessError):
        return None
    values = HEX.findall(output)
    # the two "current value" lines come last, after the range of allowed values
    if "SUB_PROCESSOR" not in output or len(values) < 2:
        return None
    return int(values[-2], 16), int(values[-1], 16)


def write_setting(scheme: str, name: str, ac: int, dc: int) -> bool:
    try:
        _powercfg("/setacvalueindex", scheme, "SUB_PROCESSOR", name, str(ac))
        _powercfg("/setdcvalueindex", scheme, "SUB_PROCESSOR", name, str(dc))
        _powercfg("/setactive", scheme)
        return True
    except (OSError, subprocess.SubprocessError) as error:
        logger.warning(f"powercfg could not set {name}: {error}")
        return False


class WindowsPlatform(PlatformInterface):
    def __init__(self):
        super().__init__()
        self._local = threading.local()
        self._stopped_services: list[str] = []

    @property
    def platform(self) -> Platform:
        return Platform.WINDOWS

    def _wmi(self, namespace: str = "root\\cimv2"):
        # COM objects belong to the thread that created them; every thread needs its own
        connections = getattr(self._local, "connections", None)
        if connections is None:
            pythoncom.CoInitialize()
            connections = self._local.connections = {}
        if namespace not in connections:
            connections[namespace] = wmi.WMI(namespace=namespace)
        return connections[namespace]

    def get_cpu_info(self) -> CpuInfo:
        freq = psutil.cpu_freq()
        load = psutil.cpu_percent(interval=0.1)

        temp_c = 0.0
        try:  # needs administrator rights and firmware support
            thermal = self._wmi("root\\WMI").MSAcpi_ThermalZoneTemperature()
            if thermal:
                temp_c = (thermal[0].CurrentTemperature / 10.0) - 273.15
        except Exception:
            pass

        scheme = active_scheme()
        governor = next((g.value for g, guid in SCHEMES.items() if guid == scheme), "balanced")

        return CpuInfo(
            current_freq_mhz=freq.current if freq else 0.0,
            min_freq_mhz=freq.min if freq else 0.0,
            max_freq_mhz=freq.max if freq else 0.0,
            governor=governor,
            epp=50,
            no_turbo=False,
            temp_c=temp_c,
            package_power_w=0.0,  # Windows has no built-in package power counter
            load_pct=load,
        )

    def get_battery_info(self) -> BatteryInfo:
        battery = psutil.sensors_battery()
        if not battery:
            return BatteryInfo(percent=100.0, power_w=0.0, capacity_wh=0.0, charging=True)

        power_w = 0.0
        capacity_wh = 0.0
        try:
            status = self._wmi("root\\WMI").BatteryStatus()
            if status and status[0].DischargeRate > 0:
                power_w = status[0].DischargeRate / 1000.0
            full = self._wmi("root\\WMI").BatteryFullChargedCapacity()
            if full:
                capacity_wh = full[0].FullChargedCapacity / 1000.0
        except Exception:
            pass
        return BatteryInfo(
            percent=battery.percent,
            power_w=power_w,
            capacity_wh=capacity_wh,
            charging=bool(battery.power_plugged),
        )

    def _brightness(self) -> int | None:
        """None on a display without software brightness control, e.g. a desktop monitor."""
        try:
            monitors = self._wmi("root\\WMI").WmiMonitorBrightness()
            return int(monitors[0].CurrentBrightness) if monitors else None
        except Exception:
            return None

    def get_display_info(self) -> DisplayInfo:
        brightness = self._brightness()
        return DisplayInfo(
            brightness_pct=100 if brightness is None else brightness, refresh_rate=60
        )

    def apply_cpu_governor(self, governor: CpuGovernor) -> bool:
        guid = SCHEMES[governor]
        try:
            # Modern Standby laptops only have "Balanced"; the other settings still apply
            if guid not in _powercfg("/list"):
                return True
            _powercfg("/setactive", guid)
            return True
        except (OSError, subprocess.SubprocessError) as error:
            logger.warning(f"Cannot switch the power plan: {error}")
            return False

    def _set(self, name: str, value: int) -> bool:
        scheme = active_scheme()
        if scheme is None:
            return False
        if read_setting(scheme, name) is None:
            return True
        return write_setting(scheme, name, value, value)

    def apply_cpu_freq_limits(self, min_ratio: float, max_ratio: float) -> bool:
        return self._set("PROCTHROTTLEMIN", int(min_ratio * 100)) and self._set(
            "PROCTHROTTLEMAX", int(max_ratio * 100)
        )

    def apply_cpu_epp(self, epp: int) -> bool:
        return self._set("PERFEPP", epp)

    def apply_cpu_no_turbo(self, enabled: bool) -> bool:
        return self._set("PERFBOOSTMODE", 0 if enabled else 2)  # 2 = aggressive, the default

    def apply_display_brightness(self, brightness_pct: int) -> bool:
        if self._brightness() is None:
            return True
        try:
            methods = self._wmi("root\\WMI").WmiMonitorBrightnessMethods()[0]
            methods.WmiSetBrightness(Brightness=brightness_pct, Timeout=0)
            return True
        except Exception as error:
            logger.warning(f"Cannot set the brightness: {error}")
            return False

    def manage_background_services(self, disable: list[str]) -> bool:
        # services are only stopped, never disabled: a reboot brings everything back
        for name in disable:
            try:
                if psutil.win_service_get(name).status() != "running":
                    continue
                result = subprocess.run(["sc", "stop", name], capture_output=True, timeout=10)
                if result.returncode == 0:
                    self._stopped_services.append(name)
            except (OSError, subprocess.SubprocessError, psutil.Error):
                continue
        return True

    def capture_snapshot(self) -> SystemSnapshot:
        cpu = self.get_cpu_info()
        gpu = self.get_gpu_info()
        brightness = self._brightness()
        scheme = active_scheme()

        state: dict = {"scheme": scheme, "settings": {}, "brightness": brightness}
        if scheme:
            # remember every plan that may be edited, not only the active one
            for guid in {scheme, *SCHEMES.values()}:
                values = {name: read_setting(guid, name) for name in SETTINGS}
                state["settings"][guid] = {n: list(v) for n, v in values.items() if v}

        return SystemSnapshot(
            timestamp=time.time(),
            cpu_governor=cpu.governor,
            cpu_min_freq_mhz=int(cpu.min_freq_mhz),
            cpu_max_freq_mhz=int(cpu.max_freq_mhz),
            cpu_epp=cpu.epp,
            gpu_power_limit_pct=gpu.power_limit_pct,
            brightness_pct=100 if brightness is None else brightness,
            fan_curve=[],
            enabled_services=[],
            platform_state=state,
        )

    def rollback(self, snapshot: SystemSnapshot) -> bool:
        state = snapshot.platform_state
        scheme = state.get("scheme")
        ok = True
        for guid, settings in state.get("settings", {}).items():
            for name, (ac, dc) in settings.items():
                if list(read_setting(guid, name) or ()) != [ac, dc]:
                    try:
                        _powercfg("/setacvalueindex", guid, "SUB_PROCESSOR", name, str(ac))
                        _powercfg("/setdcvalueindex", guid, "SUB_PROCESSOR", name, str(dc))
                    except (OSError, subprocess.SubprocessError):
                        ok = False
        if scheme:
            try:
                _powercfg("/setactive", scheme)
            except (OSError, subprocess.SubprocessError):
                ok = False

        ok = self.apply_gpu_power_limit(snapshot.gpu_power_limit_pct) and ok
        if state.get("brightness") is not None:
            ok = self.apply_display_brightness(state["brightness"]) and ok
        for name in self._stopped_services:
            subprocess.run(["sc", "start", name], capture_output=True, timeout=10, check=False)
        self._stopped_services.clear()
        return ok
