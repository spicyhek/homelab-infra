#!/usr/bin/env bash
# Managed by homelab-infra: host/worker
set -euo pipefail

if [[ "${EUID}" != 0 ]]; then
  echo "Run this installer with sudo on a homelab worker." >&2
  exit 1
fi
case "$(hostname -s)" in
  homelab-worker1 | homelab-worker2) ;;
  *)
    echo "This configuration is only for homelab-worker1 and homelab-worker2." >&2
    exit 1
    ;;
esac
if [[ "$#" -gt 1 || ( "$#" -eq 1 && "$1" != --restart-k3s-agent ) ]]; then
  echo "Usage: sudo bash install.sh [--restart-k3s-agent]" >&2
  exit 1
fi

source_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
for tool in ip systemctl install; do
  command -v "${tool}" >/dev/null
done
systemctl is-active --quiet k3s-agent

# flannel-iface: eth0 fails the agent start if eth0 has no IPv4 address, so
# refuse to install while the wired interface is down or unaddressed.
wired_ip="$(ip -4 -o addr show dev eth0 scope global | awk '{split($4, a, "/"); print a[1]; exit}')"
if [[ -z "${wired_ip}" ]]; then
  echo "eth0 has no global IPv4 address; connect the cable before installing." >&2
  exit 1
fi
printf 'eth0 IPv4 address: %s\n' "${wired_ip}"

source_file="${source_dir}/91-network.yaml"
target=/etc/rancher/k3s/config.yaml.d/91-network.yaml

# Refuse to overwrite an unrelated administrator-owned file at the managed path.
if [[ -e "${target}" ]] && ! grep -q 'Managed by homelab-infra: host/worker' "${target}"; then
  echo "Refusing to overwrite unmanaged file: ${target}" >&2
  exit 1
fi

backup_dir="$(mktemp -d /var/tmp/homelab-worker-network-backup.XXXXXXXX)"
chmod 0700 "${backup_dir}"
printf 'Backing up existing managed files to %s\n' "${backup_dir}"
trap 'echo "Installation failed; review changes and backups at ${backup_dir}" >&2' ERR
if [[ -e "${target}" ]]; then
  cp -a --parents "${target}" "${backup_dir}/"
fi
install -D -o root -g root -m 0644 "${source_file}" "${target}"
printf 'Installed %s. Previous managed file, if any: %s\n' "${target}" "${backup_dir}"

if [[ "${1:-}" == --restart-k3s-agent ]]; then
  # Pods on this node lose cross-node traffic while flannel restarts.
  systemctl restart k3s-agent
  systemctl is-active --quiet k3s-agent
  echo 'k3s-agent restarted with flannel pinned to eth0.'
else
  echo 'Pinning activates at the next k3s-agent restart.'
  echo 'To activate now: sudo systemctl restart k3s-agent'
fi
