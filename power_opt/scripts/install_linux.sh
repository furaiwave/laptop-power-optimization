#!/bin/bash
set -e

echo "Installing PowerOpt dependencies..."

# System dependencies
if command -v apt-get &> /dev/null; then
    sudo apt-get update
    sudo apt-get install -y python3.11 python3.11-venv python3-pip \
        lm-sensors cpupower nvidia-smi \
        sqlite3
elif command -v dnf &> /dev/null; then
    sudo dnf install -y python3.11 python3.11-venv python3-pip \
        lm_sensors cpupower nvidia-smi \
        sqlite
elif command -v pacman &> /dev/null; then
    sudo pacman -S --needed python python-virtualenv pip \
        lm_sensors cpupower nvidia-utils \
        sqlite
fi

# Python environment
python3.11 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e ".[dev]"

# Permissions for power management
sudo usermod -a -G video $USER
sudo setcap cap_sys_admin,cap_sys_resource,cap_dac_override+ep $(which python3.11)

# Sensors detection
sudo sensors-detect --auto

echo "Installation complete!"
echo "Activate environment: source .venv/bin/activate"
echo "Run daemon: power-opt start --foreground"
echo "Install service: power-opt install-service"