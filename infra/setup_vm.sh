#!/usr/bin/env bash
# ==============================================================================
# 1 GB AMD Micro VM Setup & Deployment Script (LiveKit Cloud default)
# Usage: bash infra/setup_vm.sh [--selfhost-lk]
# ==============================================================================
set -euo pipefail

SELFHOST_LK=0
for arg in "$@"; do
    case "$arg" in
        --selfhost-lk)
            SELFHOST_LK=1
            ;;
        *)
            echo "Unknown option: $arg" >&2
            echo "Usage: $0 [--selfhost-lk]" >&2
            exit 2
            ;;
    esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
ENV_FILE="${REPO_ROOT}/.env"

if [[ ! -f "$ENV_FILE" ]]; then
    echo "Missing ${ENV_FILE}. Create .env before running setup_vm.sh." >&2
    exit 1
fi

echo "Configuring 1 GB AMD Micro VM for ParaMe..."

# 1. Create a 1 GB emergency swapfile if absent.
if [[ ! -f /swapfile ]]; then
    echo "Creating 1 GB emergency swapfile..."
    sudo fallocate -l 1G /swapfile || sudo dd if=/dev/zero of=/swapfile bs=1M count=1024
    sudo chmod 600 /swapfile
    sudo mkswap /swapfile
    sudo swapon /swapfile
    if ! grep -q '^/swapfile ' /etc/fstab; then
        echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
    fi
else
    echo "Swapfile already exists."
fi

# 2. Tune swappiness aggressively low (10) so active processes stay in RAM.
sudo tee /etc/sysctl.d/99-parame.conf >/dev/null <<'EOF'
vm.swappiness=10
vm.vfs_cache_pressure=50
EOF
sudo sysctl --system >/dev/null

# 3. Cap systemd-journald disk/memory footprint at 32 MB.
sudo mkdir -p /etc/systemd/journald.conf.d
sudo tee /etc/systemd/journald.conf.d/32m-limit.conf >/dev/null <<'EOF'
[Journal]
SystemMaxUse=32M
RuntimeMaxUse=32M
EOF
sudo systemctl restart systemd-journald || true

# 4. Install Docker if not already present.
if ! command -v docker >/dev/null 2>&1; then
    echo "Installing Docker..."
    curl -fsSL https://get.docker.com | sudo sh
    sudo usermod -aG docker "$USER"
    sudo systemctl enable --now docker
fi

# 5. Configure firewall: HTTP/HTTPS always; WebRTC ports only with --selfhost-lk.
if command -v ufw >/dev/null 2>&1; then
    sudo ufw allow 80/tcp
    sudo ufw allow 443/tcp
    if [[ "$SELFHOST_LK" -eq 1 ]]; then
        sudo ufw allow 7881/tcp
        sudo ufw allow 7882/udp
    fi
fi

# Oracle Cloud iptables fallback rules (insert before REJECT rule, idempotent).
if command -v iptables >/dev/null 2>&1; then
    open_tcp_port() {
        local port="$1"
        if ! sudo iptables -C INPUT -m state --state NEW -p tcp --dport "$port" -j ACCEPT 2>/dev/null; then
            local reject_line
            reject_line="$(sudo iptables -L INPUT -n --line-numbers | awk '/REJECT/ {print $1; exit}')"
            if [[ -n "$reject_line" ]]; then
                sudo iptables -I INPUT "$reject_line" -m state --state NEW -p tcp --dport "$port" -j ACCEPT
            else
                sudo iptables -A INPUT -m state --state NEW -p tcp --dport "$port" -j ACCEPT
            fi
        fi
    }
    open_udp_port() {
        local port="$1"
        if ! sudo iptables -C INPUT -m state --state NEW -p udp --dport "$port" -j ACCEPT 2>/dev/null; then
            local reject_line
            reject_line="$(sudo iptables -L INPUT -n --line-numbers | awk '/REJECT/ {print $1; exit}')"
            if [[ -n "$reject_line" ]]; then
                sudo iptables -I INPUT "$reject_line" -m state --state NEW -p udp --dport "$port" -j ACCEPT
            else
                sudo iptables -A INPUT -m state --state NEW -p udp --dport "$port" -j ACCEPT
            fi
        fi
    }
    open_tcp_port 80
    open_tcp_port 443
    if [[ "$SELFHOST_LK" -eq 1 ]]; then
        open_tcp_port 7881
        open_udp_port 7882
    fi
    sudo netfilter-persistent save 2>/dev/null || true
fi

# 6. Start Lean Compose stack (caddy 64m + backend 200m + agent 280m = 544m).
COMPOSE_ARGS=(
    -f "${SCRIPT_DIR}/docker-compose.yml"
    -f "${SCRIPT_DIR}/docker-compose.prod.yml"
    --env-file "$ENV_FILE"
)
if [[ "$SELFHOST_LK" -eq 1 ]]; then
    echo "Enabling opt-in self-hosted LiveKit override (+128m mem_limit)..."
    COMPOSE_ARGS+=(-f "${SCRIPT_DIR}/docker-compose.selfhost-lk.yml")
fi

echo "Starting ParaMe Docker stack..."
docker compose "${COMPOSE_ARGS[@]}" up -d --build

# 7. Wait for backend /health through Caddy.
echo "Waiting for http://127.0.0.1/health..."
for i in $(seq 1 30); do
    if curl -fsS http://127.0.0.1/health >/dev/null 2>&1; then
        echo "Health check passed!"
        docker compose "${COMPOSE_ARGS[@]}" ps
        free -h
        exit 0
    fi
    sleep 2
done

echo "Timed out waiting for /health." >&2
docker compose "${COMPOSE_ARGS[@]}" logs --tail=50 >&2 || true
exit 1
