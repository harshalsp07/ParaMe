#!/usr/bin/env bash
# ==============================================================================
# Oracle Cloud Always-Free 1 GB Mumbai VM — 1 GB LZ4 zram + low-latency tuning
# Run once on BOTH VM-1 (API + Caddy) and VM-2 (LiveKit voice agent).
# ==============================================================================
set -euo pipefail

ZRAM_SIZE_MB="${ZRAM_SIZE_MB:-1024}"

echo "Configuring ${ZRAM_SIZE_MB} MB LZ4 zram swap..."
if command -v modprobe >/dev/null 2>&1; then
    sudo modprobe zram num_devices=1 || true
fi

if [ -e /sys/block/zram0/comp_algorithm ]; then
    echo lz4 | sudo tee /sys/block/zram0/comp_algorithm >/dev/null 2>&1 || true
fi

if swapon --show=NAME 2>/dev/null | grep -q '/dev/zram0'; then
    echo "zram0 already active."
elif [ -b /dev/zram0 ]; then
    echo "${ZRAM_SIZE_MB}M" | sudo tee /sys/block/zram0/disksize >/dev/null
    sudo mkswap /dev/zram0 >/dev/null
    sudo swapon -p 100 /dev/zram0
    echo "Activated /dev/zram0 (${ZRAM_SIZE_MB} MB, priority 100)."
else
    echo "WARN: /dev/zram0 unavailable in this kernel; ensure /swapfile fallback is configured."
fi

# Favor compressed RAM pages before touching disk swap.
sudo sysctl -w vm.swappiness=100 >/dev/null
sudo sysctl -w vm.page-cluster=0 >/dev/null
sudo sysctl -w vm.vfs_cache_pressure=50 >/dev/null
sudo sysctl -w net.core.rmem_max=2500000 >/dev/null 2>&1 || true
sudo sysctl -w net.core.wmem_max=2500000 >/dev/null 2>&1 || true

cat <<'EOF' | sudo tee /etc/sysctl.d/99-parame-zram.conf >/dev/null
vm.swappiness=100
vm.page-cluster=0
vm.vfs_cache_pressure=50
net.core.rmem_max=2500000
net.core.wmem_max=2500000
EOF

free -h
swapon --show || true
