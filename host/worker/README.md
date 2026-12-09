# Worker network pinning

This drop-in pins the K3s agent's flannel VXLAN interface to `eth0` on
`homelab-worker1` and `homelab-worker2`. It addresses the December 8, 2026
incident. Worker2's node address and overlay were most likely on Wi-Fi (`wlan0`):
after the reboot its old address, .143, answered with the router's Wi-Fi-side MAC.
A Wi-Fi access-point flap broke the control-plane ↔ worker2 overlay for about
10.5 hours. Pods on worker2 could not reach CoreDNS on the control plane, and
`MybuildsHealthy` stayed in ALARM until worker2 was rebooted. After the reboot it
came back on `eth0` with a new DHCP address.

The control plane already pins this in
[`host/control-plane/91-network.yaml`](../control-plane/91-network.yaml).

## What it sets

`/etc/rancher/k3s/config.yaml.d/91-network.yaml`:

- `flannel-iface: eth0`: VXLAN traffic uses the wired interface.
- No `node-ip`. The workers' wired addresses come from DHCP without a
  reservation (worker2's `eth0` has held both .157 and .158), so a fixed IP
  would go stale.
  With `node-ip` unset, K3s takes the node IP from `flannel-iface`. Once the
  router reserves addresses for the workers' `eth0` MACs, add `node-ip` here as
  the control plane does.

| Node            | `eth0` MAC          | `wlan0` MAC         |
| --------------- | ------------------- | ------------------- |
| homelab-worker1 | `88:a2:9e:a8:82:70` | `88:a2:9e:a8:82:71` |
| homelab-worker2 | `88:a2:9e:a8:82:a6` | `88:a2:9e:a8:82:a7` |

If `eth0` has no IPv4 address when the agent starts, the agent exits instead of
falling back to Wi-Fi. The packaged `k3s-agent` unit's `Restart=always` retries
until the wired address returns. This is intentional: an agent that reports Ready
over Wi-Fi while its overlay is broken is harder to notice than one that is NotReady.

## Install

Argo CD does not install host files. Review and merge through the normal PR
workflow, then on each worker, from a checkout or a reviewed copy of this
directory:

```bash
sudo bash host/worker/install.sh --restart-k3s-agent
```

The installer checks the hostname, that `k3s-agent` is active, and that `eth0`
has an IPv4 address. It refuses to overwrite an unmanaged file at the target
path and backs up a previous managed copy to
`/var/tmp/homelab-worker-network-backup.*`. Omit `--restart-k3s-agent` to defer
activation to the next agent restart. The restart briefly interrupts cross-node
traffic for pods on that worker.

## Verify

From the control plane:

```bash
KUBECONFIG=/home/brendanmanley/.kube/codex-readonly.yaml kubectl get node homelab-worker2 \
  -o jsonpath='{.status.addresses[0].address} {.metadata.annotations.flannel\.alpha\.coreos\.com/public-ip}{"\n"}'
ip neigh show 192.168.1.158        # expect worker2's eth0 MAC, 88:a2:9e:a8:82:a6
bridge fdb show dev flannel.1      # worker2's VTEP should point at the same address
```

Both addresses should equal the worker's current `eth0` IPv4 address. Ping a pod
IP on the worker from the control plane, and confirm a pod on the worker resolves
a name through CoreDNS.

## Roll back

```bash
sudo mv /etc/rancher/k3s/config.yaml.d/91-network.yaml /etc/rancher/k3s/config.yaml.d/91-network.yaml.disabled
sudo systemctl restart k3s-agent
```
