#!/bin/bash
# Run from the power_opt directory as a normal user; sudo is asked for where needed.
set -e

echo "Installing PowerOpt dependencies..."

# System dependencies (sensors are optional; nvidia-smi comes with the NVIDIA driver)
if command -v apt-get &> /dev/null; then
    sudo apt-get update
    sudo apt-get install -y python3 python3-venv python3-pip lm-sensors
elif command -v dnf &> /dev/null; then
    sudo dnf install -y python3 python3-pip lm_sensors
elif command -v pacman &> /dev/null; then
    sudo pacman -S --needed python python-pip lm_sensors
fi

python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || {
    echo "Python 3.11 or newer is required" >&2
    exit 1
}

python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e ".[dev]"

echo "Installation complete!"
echo "Changing power settings needs root:"
echo "  sudo .venv/bin/power-opt start"
echo "Install as a service:"
echo "  sudo .venv/bin/power-opt install-service"
