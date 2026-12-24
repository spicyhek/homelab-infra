# Control-plane Ethernet stopped transmitting, and the network guard could not recover it

- **Start:** 2026-12-23T18:19:20-08:00
- **Detected:** 2026-12-23T18:21:54-08:00
- **Investigation started:** 2026-12-23T19:50:58-08:00
- **Recovered:** 2026-12-23T20:00:58-08:00
- **Closed:** unknown
- **Status:** Resolved; the network guard fix and the fixed kernel are installed, other follow-ups open

All timeline times are PST. Start is the first failure in the records: at
18:19:20 a worker2 lease update timed out and the control plane's tunnel
connector lost an edge connection. The lease request had been waiting for 10
seconds, so the stall itself probably began at about 18:19:10. Detection is the
first alarm transition, `ClusterHealthy` to `ALARM`, from the CloudWatch alarm
history. Investigation start is the first diagnostic command run against the
cluster. Recovery is the first probe run to pass all five checks. The last alarm
returned to `OK` at 20:01:54.

## Summary

The control plane's Ethernet port (`eth0`, on a Raspberry Pi 5) stopped sending
packets. The link stayed up and the port kept receiving, but its sent-packet
counter froze at 3,773,482 and outgoing packets piled up in the queue. The
symptoms match a known fault in the Pi 5's `macb` network driver
([Ubuntu bug 2133877](https://bugs.launchpad.net/ubuntu/+source/linux-raspi/+bug/2133877)).

Both workers lost the Kubernetes API at `192.168.1.122:6443` and cluster DNS,
and became `NotReady`. mybuilds went down, and the other public endpoints failed
about half of their checks.

The host's network guard detected the fault within seconds. Its first recovery
step, `networkctl reconfigure eth0`, dropped the DHCP address, and the stalled
port could not send a request for a new one. Its second step, cycling the link,
would probably have fixed the stall. It never ran, because the guard treats an
interface with no IPv4 address as an inspection error. That bug was found in the
[December 20 postmortem](2026-12-20-house-power-outage-full-cluster-restart.md)
and was still open.

The operator cycled the link by hand at 20:00:29. The port sent again at once,
the address returned nine seconds later, and every external check passed at
20:00:58, 1 hour 42 minutes after the start.

Later that evening the control plane was upgraded to Ubuntu 26.04 and a kernel
that contains the upstream fix for this fault.

## Impact

- **mybuilds:** down for the whole incident. It failed 100 of 101 probe runs,
  passing only the first. Its single replica is pinned to worker2 by a
  `nodeSelector`, and its database is on that node's local storage, so the
  replacement Pod stayed `Pending`.
- **Site, origin, NIDS and cluster status:** intermittent. Of the 101 probe runs
  from 18:19:58 to 19:59:58, `cluster` failed 50, `site` 47, `nids` 46 and
  `origin` 40, nearly all as read timeouts. No run passed all five checks. From
  the operator's LAN, 3 of 12 concurrent requests to the site succeeded at about
  19:59.
- **Both workers:** `NotReady` from 18:20:06 to 20:00:40. The hosts stayed up
  and their Pods kept running, but without cluster DNS or a path to the control
  plane's Pods.
- **Redundancy:** two of the three personal-site replicas and two of the three
  status-api replicas were replaced with Pods that stayed `Pending`.
- **Monitoring:** `metrics-server` had no metrics to serve.
  `kube-state-metrics` could not reach the API and went into
  `CrashLoopBackOff` until 20:01:58. Its restart count reached 51, some of which
  may predate this incident.
- **NIDS:** 45 `DOS_DDOS` alerts, all false positives caused by this incident.
  43 came between 18:19:49 and 18:20:01: 41 from worker1 and 2 from worker2, all
  unanswered connection attempts to the Kubernetes API at `192.168.1.122:6443`.
  The other 2 came at 20:00:50, ten seconds after the workers became `Ready`:
  short API connections that worker2 opened and reset. This differs from
  December 8, when the alerts were on the control plane's connections to worker
  Pods. Both patterns are described in the
  [NIDS runbook](../nids-shadow-model.md). Zeek recorded little traffic during
  the stall, so the NIDS had reduced coverage until the port recovered.
- **Alerting:** 24 alarm transitions (12 `ALARM`, 12 `OK`). `ClusterHealthy` and
  `MybuildsHealthy` stayed in `ALARM` throughout; the other 20 transitions were
  `SiteHealthy`, `NidsHealthy` and `OriginHealthy` flapping. Nothing re-notified
  during the 89 minutes before the investigation began.

## Timeline

- **18:18:58:** The last probe run before the incident passed every check.
- **About 18:19:10:** `eth0` stopped transmitting (inferred, see the header).
- **18:19:20:** worker2's first lease update timed out. The control plane's
  cloudflared logged `no recent network activity` on an edge connection.
- **18:19:22:** worker1's first lease update timed out.
- **18:19:23:** The network guard logged `wired-unreachable`: the gateway did not
  answer over `eth0` but did over Wi-Fi.
- **18:19:58:** First failing probe run (`origin`, `nids` and `cluster`).
- **18:20:06:** Kubernetes marked both workers `NotReady`.
- **18:20:29:** The fault had lasted 60 seconds, so the guard began recovery. Its
  diagnostics recorded `192.168.1.122` still present, a lease with 71,043
  seconds left, no NIC errors, and 3,773,482 packets sent.
- **18:20:35:** The guard ran `networkctl reconfigure eth0`. systemd-networkd
  logged `DHCP lease lost`, and the address was removed. The same guard run
  ended with `network guard failed without further recovery: unexpected
  interface inspection result`. It repeated that error about every 31 seconds,
  193 times in all, until the link was cycled.
- **18:21:54:** `ClusterHealthy` went to `ALARM`.
- **18:23:33:** `MybuildsHealthy` went to `ALARM`.
- **18:25:06–18:25:16:** Kubernetes evicted the workers' Pods and created
  replacements. argocd-repo-server and one personal-site replica started on the
  control plane; five others stayed `Pending`.
- **18:25:39–19:58:39:** `SiteHealthy`, `NidsHealthy` and `OriginHealthy`
  flapped.
- **19:50:58:** Investigation began. `kubectl get nodes` showed both workers
  `NotReady`.
- **19:57:05:** The sent-packet counter still read 3,773,482, with 2,638 packets
  queued. The received-packet counter was still rising.
- **20:00:29:** The operator took `eth0` down, waited two seconds and brought it
  up again.
- **20:00:34:** `eth0` regained carrier.
- **20:00:38:** DHCP restored `192.168.1.122`.
- **20:00:40:** Both workers became `Ready`.
- **20:00:44–20:00:47:** The pending Pods started, including mybuilds.
- **20:00:58:** The first probe run to pass all five checks.
- **20:01:00:** The guard logged `wired network recovered`.
- **20:01:33–20:01:54:** `MybuildsHealthy`, then `ClusterHealthy`, returned to
  `OK`.

Follow-up maintenance the same evening, not counted in the incident's duration:
- **20:11:** The corrected network guard was installed.
- **20:44:45:** k3s was stopped after an etcd snapshot, ahead of the upgrade.
- **About 21:03:** The control plane rebooted, still on the old kernel. k3s was
  running again at 21:04:24, but `argocd-repo-server` did not recover.
- **21:36:59–23:06:42:** The release upgrade to Ubuntu 26.04 installed its
  packages, including `linux-image-7.0.0-1024-raspi`.
- **23:08–23:10:** The control plane rebooted into the new kernel. `eth0`
  regained carrier at 23:10:44.
- **23:13:54:** The last alarm raised by the reboot returned to `OK`.
- **23:16:18:** The operator had deleted the stuck `argocd-repo-server` Pod; its
  replacement was created, and started 15 seconds later.

## Causes

1. **Triggering cause: the Pi 5's Ethernet port stopped transmitting.**
   - The sent-packet counter did not move between 18:20:29 and 19:57:05, while
     the received-packet counter did.
   - The link had not dropped since boot, and the NIC reported no errors.
   - The driver's queue held bytes it had never completed, and the kernel logged
     no `NETDEV WATCHDOG` message.
   - Cycling the link, which reinitializes the driver's rings, fixed it at once.

   Other Pi 5 users report the same signature in the Ubuntu bug, on kernels
   6.17 and 7.0. The upstream fix (`e438ec3e9e95`) detects a stall and restarts
   transmission. That this is the same fault is inferred from the symptoms; the
   driver itself was not traced.
2. **Main cause of the length: the network guard cannot act on a missing
   address.** `ip -j -4 address show dev eth0` prints `[]` when the interface has
   no IPv4 address, and `inspect_network()` in
   [`network_guard.py`](../../host/control-plane/network_guard.py) raised an
   error instead of returning `missing-address`. The unit test did not catch it,
   because its mock returned an interface with an empty address list, which the
   real command does not print. December 20 recorded this as an open P1.
3. **Contributing condition: the guard's own first step removed the address.**
   Reconfiguring drops a DHCP lease, and a port that cannot transmit cannot get a
   new one. A static address would not depend on DHCP. Static addressing has
   been an open action since October 20.
4. **Contributing condition: the guard restarted its recovery when the symptom
   changed.** `recover()` treated the move from `wired-unreachable` to
   `missing-address` as a new fault, which cleared its progress. With only the
   inspection bug fixed, it would have waited another 60 seconds and
   reconfigured again before cycling the link, adding about 90 seconds.
5. **Contributing condition: the control plane's kernel had no fix available.**
   It ran Ubuntu 25.10, which was past its support window, with
   `6.17.0-1021-raspi`. No newer version was offered. Ubuntu 26.04 has the fix
   from `linux-raspi` 7.0.0-1023.
6. **Contributing condition: cut-off workers kept receiving public traffic.**
   Their cloudflared connectors reached Cloudflare through their own working
   network, but could not resolve in-cluster names, because CoreDNS runs only on
   the control plane. They logged DNS timeouts and about 1,400
   `context canceled` lines between them. The
   [December 8 incident](2026-12-08-gateway-restart-worker2-overlay-loss.md) had
   the same failure on one worker.
7. **Contributing condition: slow human response.** Alarms fired within three
   minutes, but nothing escalated or re-notified, and the investigation began 89
   minutes later.

This is not a repeat of the
[October 22](2026-10-22-control-plane-ethernet-address-loss.md) failure as
recorded: there the link lost carrier first, and here it never did. Whether the
October incidents share a driver fault with this one is not known. The December
20 power outage did not leave the port stalled: `sar` shows `eth0` transmitting
in every minute sampled on December 21 and 22.

## Resolution

The operator cycled the link over SSH, which was using the control plane's Wi-Fi
address:

```bash
sudo sh -c 'ip link set eth0 down; sleep 2; ip link set eth0 up; networkctl reconfigure eth0'
```

DHCP, the workers and the pending Pods then recovered without further action. No
node or k3s restart was needed. By 20:01:58 every Pod was ready, and ten out of
ten requests to both the site and mybuilds succeeded.

A fix for both guard bugs, with tests that fail against the old code, was merged
in [#131](https://github.com/spicyhek/homelab-infra/pull/131) and
installed on the control plane at 20:11. The corrected inspection was also run
read-only there against a real interface with no IPv4 address, and returned
`missing-address`. With the fix, the guard should cycle the link about 90–100
seconds after it first sees a stall like this one. The full recovery has not been
tested on a real stall.

### Kernel upgrade

The operator upgraded the control plane from Ubuntu 25.10 to 26.04 that evening.
It has run `7.0.0-1024-raspi` since 23:10. The installed package's changelog
lists the fix, `net: macb: add TX stall timeout callback to recover from lost
TSTART`. At 23:58, `eth0` had sent about 650,000 packets with no errors and an
empty queue. All three nodes were `Ready` and every Pod was healthy. That is 48
minutes of running, and the stall was intermittent, so it does not yet show that
the fault is gone.

The two reboots had side effects:
- All five endpoint and cluster alarms fired on each reboot. `ClusterHealthy` was
  in `ALARM` from 20:46:54, two minutes after k3s was stopped, to 21:06:54, and
  again from 23:10:54 to 23:13:54. The others cleared within about three minutes
  each time.
- After the first reboot, `argocd-repo-server`'s `copyutil` init container failed
  with `/bin/ln: Already exists` until its Pod was deleted, so Argo CD could not
  render new commits for about 2 hours 12 minutes. This repeats the
  [December 20](2026-12-20-house-power-outage-full-cluster-restart.md) failure,
  whose P1 fix is still open. It will probably happen again on later reboots.

## Follow-up actions

| Priority | Action | Owner | Status |
| --- | --- | --- | --- |
| P0 | Fix both network guard bugs ([#131](https://github.com/spicyhek/homelab-infra/pull/131)) and install the fix on the control plane. This also completes the December 20 `inspect_network()` action | Operator | Done |
| P1 | Upgrade the control plane to Ubuntu 26.04 with `linux-raspi` 7.0.0-1024 or later. Users of the fixed kernel still report rare stalls, but they end after about 5 seconds | Operator | Done December 23; `7.0.0-1024-raspi` running |
| P1 | Give the control plane a static `192.168.1.122/24`, so that a reconfigure does not remove the address (open since October 20) | Operator | Open |
| P1 | Test the guard's full recovery with a planned fault, including the case where the reconfigure loses the address (overlaps the open October 22 validation action) | Operator | Open |
| P1 | Re-notify or escalate when an alarm stays in `ALARM` (open as a P2 since December 8) | Operator | Open |
| P1 | Stop workers without cluster DNS from serving tunnel traffic: run CoreDNS on more than one node or add a node-local cache, and make cloudflared's health depend on reaching the cluster (extends a December 8 action) | Operator | Open |
| P2 | Alert when `eth0`'s sent-packet counter stops while its received-packet counter rises, and when `homelab-network-guard.service` fails repeatedly | Operator | Open |
| P1 | Fix `copyutil` so that `argocd-repo-server` survives a control-plane reboot (open since December 20) | Operator | Open |
| P2 | If stalls recur on the new kernel, try turning off TSO, GSO and scatter-gather on `eth0`, a workaround reported by other users | Operator | Deferred |
| P2 | Decide whether mybuilds should be able to move off worker2, for example by restoring its Litestream replica on another node | Operator | Open |
| P2 | Triage the 43 `DOS_DDOS` alerts from the 18:00 hour (bucket `2026-12-24T02:00Z`) and the 2 from the 20:00 hour (bucket `2026-12-24T04:00Z`). All 45 were false positives | Operator | Done |

## Evidence and limits

The timeline comes from these records:
- the control plane's journal (network guard, `systemd-networkd`, kernel, sudo)
- `eth0` counters, queue statistics and `sar` samples from the control plane
- both workers' k3s agent logs
- node conditions, Pod creation and container start times
- the logs of all three cloudflared connectors
- the probe Lambda's CloudWatch Logs, one run per minute, and the CloudWatch
  alarm history
- the NIDS hourly alert counts, the 45 alert rows, and the Zeek connection logs
  for the 18:00 and 20:00 hours
- for the upgrade: the apt, dpkg and release-upgrade logs, the k3s unit's journal,
  the boot list and the installed kernel's changelog

These were not available or not checked:
- The NIC's registers and driver state, so the driver fault is not proven.
- The switch's port counters.
- Whether SQS messages waited while mybuilds was down. Its queue consumer and
  Litestream both restarted normally.
- Cloudflare's analytics for real visitors.

`homelab-BackupHealthy` has been in `ALARM` since October 10 and is not part of
this incident.
