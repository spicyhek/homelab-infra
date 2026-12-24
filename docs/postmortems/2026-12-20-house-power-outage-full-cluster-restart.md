# House power outage took down every node, and wrong boot clocks kept the cluster down for 14 minutes after power returned

- **Start:** 2026-12-20T13:55:58-08:00
- **Detected:** 2026-12-20T13:58:01-08:00
- **Investigation started:** 2026-12-20T14:30:05-08:00
- **Recovered:** 2026-12-20T14:14:58-08:00
- **Closed:** unknown
- **Status:** Resolved; follow-ups open

All timeline times are PST. The operator remembers the power going out at about
13:50 and coming back at about 14:00. The records put the loss a few minutes
later, between 13:55:00 and 13:55:58:
- The probe run at 13:54:58 passed every check.
- The Argo CD repo-server on the control plane logged a request that started at
  13:55:00.
- The next probe run, at 13:55:58, failed all five checks with HTTP 502.

Start is that first failed run, from the probe Lambda's CloudWatch Logs.
Detection is the first alarm transition, `homelab-ClusterHealthy` to `ALARM` at
13:58:01, from the CloudWatch alarm history. Investigation start is the first
diagnostic command, `kubectl get nodes` at 14:30:05. Recovery is the first
probe run to pass all five checks, at 14:14:58. The alarms returned to `OK` from
14:15:01 to 14:15:39. Argo CD was still broken after that, but it does not
serve users (see Impact).

This is the cluster's first power outage.

## Summary

A house power outage cut power to all three Raspberry Pis and the home gateway
together. Nothing in the setup supplies power when the mains is out, so every
service stopped and all five external checks failed. Replicas on other nodes
could not help, because every node lost power at once.

Power returned at about 14:00 and the nodes booted between 14:00:51 and
14:01:28. Service did not return until 14:13:40, when the Kubernetes API became
ready. Two things caused the delay:

1. **The gateway took about three minutes to boot.** The nodes had no DHCP
   address until 14:03:56–14:04:28, and k3s's network preflight on the control
   plane held the server back until then.
2. **Every node's clock came up months in the past.** None of the nodes has a
   battery-backed clock:
   - The Pi 4 workers have no RTC.
   - The Pi 5 control plane's RTC has no battery and reset to 1970.
   After boot the clocks read September 8 (control plane) and July 27
   (workers). k3s rejected its own certificates as "not yet valid" (they are
   valid from 2026-10-16), so the server could not start and the agents could
   not join. chrony uses NTS, whose TLS check also needs a roughly correct
   clock, so it could not fix the time quickly either. The clocks were
   corrected at 14:13:23–14:13:29, from `ntp-bootstrap.ubuntu.com`. k3s became
   ready eleven seconds later. About 9 of the 14 minutes between power
   returning and service recovering were spent waiting for the clock.

Workloads restarted between 14:13:48 and 14:14:33. The probe passed every check
at 14:14:58, and all alarms were back to `OK` by 14:15:39.

Argo CD's repo-server did not recover. Its `copyutil` init container failed
with `/bin/ln: Already exists` on every restart, so Argo CD could not render
manifests and every Application showed sync status `Unknown`. GitOps stayed
stopped until the operator deleted the Pod at 14:42:45. The new Pod was running
at 14:43:03, and the Applications returned to `Synced` from 14:44:26.

## Impact

- **All public endpoints** (site, origin, NIDS, cluster status, mybuilds) were
  down from 13:55:58 to 14:14:58, 19 minutes and 20 consecutive failed probe
  runs. Cloudflare returned HTTP 502 for the first run, then HTTP 530 (no
  tunnel connector) until 14:13:58.
- **The whole cluster** was down: the control plane, its embedded etcd, both
  workers, and every Pod. Kubernetes reported no node as `NotReady`, because
  the API server was down for the whole outage. Every node's `Ready` condition
  still shows its old transition time, so node conditions give no record of the
  outage.
- **GitOps was down from about 14:14 to 14:44, about 30 minutes.**
  `argocd-repo-server` was in `Init:CrashLoopBackOff`. All ten Applications
  changed from `Synced` to `Unknown` at about 14:15. Nothing merged to `main`
  in that window would have been applied. No alarm covers this; it was found
  during the investigation.
- **Logs were lost.**
  - The control plane's system journal has no entries from December 17 18:13
    until the reboot, about 2.8 days.
  - worker1's journal has no entries after December 6 05:02 from before this
    boot.
  - worker2 kept its journal up to 13:54:47.
- **Filesystems were shut down uncleanly.** ext4 ran orphan cleanup on the
  control plane's root filesystem, and its FAT boot partition had the dirty bit
  set. fsck cleared 21 orphaned inodes on worker2's root filesystem. No damaged
  data was found. etcd opened normally (`kvstore restored`,
  revision 59396144). The NIDS SQLite database and the mybuilds Litestream
  replica were not checked.
- **Alerting:** 10 SNS emails, five `ALARM` and five `OK`. None re-notified,
  and none reported that Argo CD was still broken after the `OK`s.

## Timeline

Node boot times come from `uptime -s`. Times during boot come from journal
monotonic offsets added to those boot times, because the logged wall-clock
times were wrong until 14:13.

- **13:54:47:** worker2's last entry that reached its disk. Its kubelet had
  been logging every 10 seconds.
- **13:54:58:** The probe run passed every check.
- **13:55:00:** The control plane's argocd-repo-server logged its last request.
- **13:55:00–13:55:58:** Power was lost to all three nodes and the gateway.
- **13:55:58:** The probe run failed all five checks with HTTP 502.
- **13:56:58:** The probe got HTTP 530 on every check, meaning Cloudflare had no
  tunnel connector. Every run until 14:13:58 got the same result.
- **13:58:01–13:58:39:** `ClusterHealthy`, `OriginHealthy`, `NidsHealthy`,
  `MybuildsHealthy` and `SiteHealthy` went to `ALARM`.
- **About 14:00:** Power returned (operator's report).
- **14:00:51, 14:00:54, 14:01:28:** worker2, the control plane and worker1
  started their kernels. The Pi 5's RTC set the clock to 1970-01-01, then the
  system clock fell back to 2026-09-08 20:01 on the control plane and
  2026-07-27 13:44 on the workers.
- **14:01:00:** On the control plane, journald found `system.journal`
  "corrupted or uncleanly shut down" and renamed it. ext4 ran orphan cleanup on
  the root filesystem.
- **14:01:03–14:04:26:** k3s on the control plane failed its network preflight
  38 times, every 5 seconds, each time with
  `network guard failed without further recovery: unexpected interface inspection result`.
  `eth0` had carrier from 14:01:06 but no IPv4 address, because the gateway was
  still booting.
- **14:03:56–14:04:28:** The gateway issued DHCP leases: worker1 at 14:03:56,
  worker2 at 14:04:20, the control plane at 14:04:28.
- **14:04:31:** The control plane's preflight passed and the k3s server
  started. It opened etcd, then failed every 2 seconds with
  `x509: certificate has expired or is not yet valid: current time 2026-09-08T20:04:41-07:00 is before 2026-10-16T22:28:30Z`.
  Both worker agents logged the same kind of error from 14:04:33.
- **14:13:01–14:13:16:** chrony made its first NTS key-exchange attempts on all
  three nodes. Each failed with
  `The certificate chain uses not yet valid certificate`. Before this, chrony
  had logged nothing since it started.
- **14:13:23–14:13:29:** chrony selected `ntp-bootstrap.ubuntu.com` and stepped
  the clocks: worker2 at 14:13:23, the control plane at 14:13:25 (by 102.8
  days), worker1 at 14:13:29. Each worker moved about 146 days.
- **14:13:40:** The k3s API server passed `/readyz` and `k3s.service` started.
- **14:13:48–14:14:01:** Pods started on all nodes, beginning with zeek, nids,
  CoreDNS and Traefik on the control plane.
- **About 14:14:** `argocd-repo-server`'s `copyutil` init container exited 1
  with `/bin/ln: Already exists` and went into back-off.
- **About 14:13–14:14:** cloudflared on worker1 could not pull its image
  (`lookup auth.docker.io: Try again`) while CoreDNS was starting. It started
  at 14:14:33.
- **14:13:58:** The last failing probe run: HTTP 530 on every check.
- **14:14:58:** The first probe run since 13:54:58 to pass all five checks.
- **14:15:01–14:15:39:** All five alarms returned to `OK`, with `SiteHealthy`
  last.
- **About 14:15–14:16:** All ten Argo CD Applications changed from `Synced` to
  `Unknown`.
- **14:30:05:** Investigation began.
- **14:36:07:** `argocd-repo-server` was still `0/1` and crash-looping.
- **14:42:45:** The operator deleted the repo-server Pod, and its ReplicaSet
  created a new one.
- **14:43:03:** The new repo-server container was running and ready.
- **14:44:26–14:44:54:** Argo CD events show nine Applications returning from
  `Unknown` to `Synced`: cloudflared, zeek, homelab-apps, status-api,
  argocd-notifications, mynids, node-observability, nids-backup and mybuilds.
  No event was seen for personal-site. The operator confirmed Argo CD was
  healthy.

## Causes

1. **Triggering cause: the house lost mains power for about five minutes.** The
   three nodes, the gateway and (presumably) the switch all run on house power
   with no UPS. All three nodes rebooted within 37 seconds of each other, and
   the gateway also had to reboot. The README's "known single-site failure
   domain" covers the switch and router, but not power. Power is a larger
   version of the same problem: one event removes every node, so replicas,
   DaemonSets and spreading Pods across nodes give no protection.
2. **Main cause of the slow recovery: no node keeps time across a power
   loss.**
   - The Pi 4 workers have no RTC.
   - The Pi 5 has an RTC, but no battery is fitted. The kernel read
     `1970-01-01T00:00:16` from it at boot.
   - No node saves the time to disk, so after boot the clocks fell back to a
     fixed date months in the past.

   k3s checks certificates against the system clock. Its serving certificates
   are valid from 2026-10-16, so the server and agents refused to connect until
   the clock was corrected. Without battery-backed or saved time, any power
   loss leads to this whenever certificates are newer than that fallback date.
   That will keep happening as certificates are rotated.
3. **Contributing condition: time sync depends on the internet, DNS and a
   working clock.**
   - All chrony sources are Ubuntu's public NTS pools, reached through the
     gateway's DNS.
   - NTS's TLS check failed while the clock was wrong. Only
     `ntp-bootstrap.ubuntu.com`, Ubuntu's NTS fallback for a wrong clock,
     fixed it.
   - chrony made no attempt to reach any source until about 14:13, almost nine
     minutes after the network came back. Why it waited was not determined.
     Inference: it was retrying the pool names' DNS lookups on a growing
     interval, after they failed while the gateway was down.
   - There is no time source on the LAN.
4. **Contributing condition: the gateway's boot time adds about three minutes
   to every power loss.** All three nodes get their addresses by DHCP from the
   gateway. The control plane's k3s preflight waits for `192.168.1.122` and the
   gateway to be reachable, so the cluster cannot start before the gateway
   has booted.
5. **Contributing condition: the network guard fails on a missing address.**
   - `ip -j -4 address show dev eth0` prints `[]` when the interface has no
     IPv4 address. This was confirmed on a veth interface with no address.
   - `inspect_network()` in
     [`network_guard.py`](../../host/control-plane/network_guard.py) treats
     that as an error ("unexpected interface inspection result") instead of
     returning `missing-address`.
   - So `wait-online` exits at once instead of waiting up to 120 seconds, and
     k3s goes through a restart every 5 seconds (38 here).
   - The timer's `missing-address` recovery path described in the
     [control-plane README](../../host/control-plane/README.md) can never run.
   - This did not lengthen this outage, since the gateway was down anyway, but
     the recovery that the October fixes rely on does not work.
6. **Contributing condition: Argo CD's repo-server does not recover from a
   node restart.**
   - The node rebooted, but the Pod object stayed. Kubernetes created a new
     sandbox and kept the Pod's `emptyDir` volume.
   - The `copyutil` init container runs
     `cp --update=none … && ln -s /var/run/argocd/argocd /var/run/argocd/argocd-cmp-server`.
   - The symlink was still there from the first start, so `ln -s` fails every
     time.
   - The Pod had run since October 20, through k3s restarts that did not
     replace its sandbox, which is why this had not shown before.
   - Argo CD is installed outside this repository, so the init command is not
     under Git.
7. **Contributing condition: logs are lost on power loss.**
   - The control plane's journal was at its 4 GB limit (3.9 GB used, 8.1 MB
     free at boot).
   - journald renamed the uncleanly closed journal, which held December 17
     18:13 to the outage, and that file no longer exists.
   - Inference: the renamed file was named with the boot-time clock
     (September 8), so the size-capped cleanup treated it as the oldest file
     and deleted it first.
   - worker1's journal from December 6 05:02 to the outage is also missing.
     The cause was not determined.
   - journald syncs to disk only every 5 minutes by default, so the last
     minutes before an outage are lost even when the file survives.

## Resolution

Mains power returned. The gateway issued addresses by 14:04:28. chrony stepped
every node's clock at 14:13:23–14:13:29, after which k3s accepted its
certificates and the API became ready at 14:13:40. Workloads started on their
own, and every external check passed by 14:14:58. No operator action was needed
for user-facing service.

Argo CD's repo-server needed the operator. The investigation used a read-only
kubeconfig, so at 14:42:45 the operator deleted the Pod. Its ReplicaSet created
a new Pod with a fresh `emptyDir`, `copyutil` succeeded, and the Applications
returned to `Synced` from 14:44:26:

```bash
kubectl -n argocd delete pod -l app.kubernetes.io/name=argocd-repo-server
```

The same failure will happen after the next unclean restart of the control
plane until `copyutil` is fixed (see the P1 below).

## Follow-up actions

| Priority | Action | Owner | Status |
| --- | --- | --- | --- |
| P0 | Delete the `argocd-repo-server` Pod, then confirm all Applications return to `Synced`/`Healthy` | Operator | Done |
| P1 | Put the gateway, switch and all three Pis on a UPS. About 30 minutes of runtime covers short outages like this one. Add NUT, or another shutdown signal, so the nodes shut down cleanly before the battery runs out | Operator | Open |
| P1 | Fit the Pi 5 RTC battery and enable charging (`dtparam=rtc_bbat_vchg=…` for a rechargeable cell), so the control plane boots with the right time | Operator | Open |
| P1 | Save the time to disk on every node and restore it at boot (for example, `fake-hwclock`, or a periodic save of the time), so a worker's boot clock is at most minutes stale and certificates stay valid | Operator | Open |
| P1 | Give chrony a LAN time source: serve time from the control plane to the workers (`allow 192.168.1.0/24`) once it has a battery RTC, and keep a non-NTS fallback for the first sync. Find out why chrony made no attempt for about nine minutes after DHCP | Operator | Open |
| P1 | Fix `inspect_network()` so that `[]` from `ip -j -4` returns `missing-address`, and add a unit test for it | Operator | Done ([#131](https://github.com/spicyhek/homelab-infra/pull/131)) |
| P1 | Make `copyutil` idempotent (`ln -sf`) or upgrade to an Argo CD release that fixes it, and bring the Argo CD installation under Git | Operator | Open |
| P2 | Alert when Argo CD Applications are `Unknown` or `Degraded`, or when argocd-repo-server is not ready | Operator | Open |
| P2 | Set journald `SyncIntervalSec` to about 30s on all nodes, and make room under `SystemMaxUse` on the control plane, so logs from before a crash survive | Operator | Open |
| P2 | Reserve or set static addresses for all nodes (overlaps the open December 8 item), so booting does not wait on the gateway's DHCP server | Operator | Open |
| P2 | Check the NIDS SQLite database (`PRAGMA integrity_check`), the mybuilds Litestream replica, and NIDS alerts for 13:50–14:20 after the unclean shutdown | Operator | Open |
| P2 | Move worker1 from its SD card to a USB SSD like worker2's, and find out why it had to pull the cloudflared image again after the reboot | Operator | Open |
| P2 | Add power to the README's "known single-site failure domain", and document the cold-start order: gateway, then clock, then k3s | Operator | Open |
| P2 | Run a cold-start drill after the fixes: power off everything at once, and measure the time from power return to all checks passing (about 14 minutes this time) | Operator | Deferred |

## Evidence and limits

The timeline comes from these records:
- `uptime -s` and the current boot's journal on all three nodes: journald,
  kernel, fsck, `systemd-networkd`, network guard, k3s and chrony entries,
  converted from monotonic offsets
- worker2's journal from before the outage
- the control plane's journal directory listing and file headers
- Pod `state.running.startedAt` values, container statuses, and Kubernetes
  events read at 14:30–14:45
- argocd-repo-server's logs from before and after the outage
- the probe Lambda's CloudWatch Logs for 13:53–14:17, one run per minute
- the CloudWatch alarm history, which matches the ten SNS alert emails

`homelab-BackupHealthy` has been in `ALARM` since October 10, 2026, long before
this incident. It sent no email during the outage and is not part of it.

These were not available or not checked:
- The gateway's logs.
- Whether the switch lost power.
- The UPS question. That there is no UPS is inferred from all three nodes
  rebooting together.
- Cloudflare analytics.
- The NIDS alerts and database.
- Why chrony did not try its sources until about 14:13.
- Why worker1's older journal is missing.

The reason the control plane's journal file was deleted is an inference from
its size limit and the boot-time clock, not a logged event.
