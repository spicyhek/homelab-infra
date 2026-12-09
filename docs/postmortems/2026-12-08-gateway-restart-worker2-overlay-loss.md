# Gateway restart left worker2 cut off from the pod network and mybuilds down for 10.7 hours

- **Start:** 2026-12-08T06:02:58-08:00
- **Detected:** 2026-12-08T06:04:58-08:00
- **Investigation started:** 2026-12-08T16:34:56-08:00
- **Recovered:** 2026-12-08T16:46:33-08:00
- **Closed:** unknown
- **Status:** Resolved; worker interface pinning awaiting install

All timeline times are PST. The start is the first failed check in the probe
Lambda's log, an HTTP 502 on all five endpoints in the run that began at
06:02:58. Detection is the first alarm transition, `ClusterHealthy` to `ALARM`
at 06:04:58, from the CloudWatch alarm history. Investigation start is the first
`DescribeAlarmHistory` call recorded by CloudTrail, made when the operator asked
about "the alarms at around 12pm". No alarm changed state near noon;
`MybuildsHealthy` had been in `ALARM` since 06:05:04. Recovery is
`MybuildsHealthy` returning to `OK` at 16:46:33, after the operator rebooted
worker2. The other services had recovered by 07:38:58.

## Summary

At about 06:02 the home gateway stopped forwarding traffic. Its Wi-Fi network
went down too, which suggests the gateway restarted. All three cloudflared
connectors lost the Cloudflare edge, and every external check failed (502, then
530) until the tunnel reconnected at 06:07:34–06:07:54.

Most of the cluster recovered by itself, but the VXLAN pod network between the
control plane and worker2 did not. CoreDNS runs only on the control plane, so
every Pod on worker2 lost cluster DNS:
- mybuilds could not resolve the SQS endpoint, and its `/healthz` timed out for
  the rest of the day.
- worker2's cloudflared connector could not resolve the in-cluster service
  names, so requests that Cloudflare routed through it hung until the client
  gave up.

Those hung requests caused intermittent probe timeouts on the other four
endpoints until 07:38, and 34 more alarm flaps. After 07:38 only mybuilds stayed
down.

Because the node stayed `Ready`, no restart or reschedule happened. The incident
was investigated at 16:34, about 10.5 hours after the alarms fired. worker2 was
rebooted at about 16:44; it came back on its wired interface, the pod network
and DNS recovered, and `MybuildsHealthy` returned to `OK` at 16:46:33.

## Impact

- **All public endpoints:** the site, origin, NIDS, cluster status and mybuilds
  were unreachable from about 06:02:58 to 06:07:54 (502 then 530 from
  Cloudflare), five probe runs.
- **mybuilds:** unavailable from 06:02:58 to 16:46. Every probe check failed: 633
  read timeouts after the tunnel came back, plus 502/530 errors at the edges.
  The service also could not receive SQS messages from 06:06:04 to 16:45:48, so
  its queue consumption stopped for 10.7 hours. Whether messages were waiting
  was not checked.
- **Site, origin, NIDS and cluster status:** degraded from 06:12 to 07:38. In 87
  probe runs, 119 checks timed out reading (`origin` 39, `cluster` 39, `site` 21,
  `nids` 20), while other requests in the same runs succeeded. worker2's
  cloudflared logged 565 requests that ended with `context canceled` and 24 that
  failed DNS lookup for in-cluster services over the day. Real visitor errors in
  Cloudflare's analytics were not checked.
- **Pods on worker2:** status-api, personal-site, cloudflared, mybuilds,
  node-exporter and the Traefik service load balancer had no cluster DNS and no
  path to the control plane's Pods for about 10.7 hours. Connections between
  Pods on worker2 kept working.
- **Backups:** Litestream on worker2 also lost DNS. It resumed compaction at
  16:45:49, but the S3 replica's state during the outage was not checked.
- **NIDS:** 20 false attack alerts (17 DOS_DDOS, 3 OTHER_ATTACK) between 06:02 and
  16:37, all from the control plane's own traffic. Eight came from the gateway
  restart and twelve from the lost pod network to worker2. None was a real
  attack. The patterns are recorded under "Known false positives in shadow" in
  [`docs/nids-shadow-model.md`](../nids-shadow-model.md).
- **Alerting:** 40 alarm transitions, each sending an SNS email: 39 between 06:04
  and 07:38 and the final `OK` at 16:46. `MybuildsHealthy` sat in `ALARM` for
  10h41m, and nothing re-notified while it did.

## Timeline

- **06:02:24–06:02:46:** All three cloudflared connectors logged
  `no recent network activity` on their QUIC connections to the Cloudflare edge
  and began redialing.
- **06:02:52:** The control plane's network guard reported
  `wired network unhealthy: gateway-unreachable`. The gateway was unreachable
  over both interfaces, so the guard made no change, as designed.
- **06:02:58:** The probe run failed every check with HTTP 502. Later runs got
  HTTP 530, meaning the tunnel had no connector.
- **06:03:21:** The k3s server logged a new agent connection from worker2.
- **06:04:58–06:05:51:** `ClusterHealthy`, `MybuildsHealthy`, `OriginHealthy`,
  `NidsHealthy` and `SiteHealthy` went to `ALARM`.
- **06:05:58:** The network guard logged `wired network recovered`.
- **06:06:04:** mybuilds logged its first failed SQS receive. From 06:07 the
  error was `lookup sqs.us-west-1.amazonaws.com: i/o timeout`, repeated every
  minute until 16:45.
- **06:07:31–06:09:00:** The control plane's `wlan0` reassociated with the
  gateway's access point, dropped at 06:08:33 and reassociated at 06:09:00.
- **06:07:34–06:07:54:** The cloudflared connectors on worker2, the control plane
  and worker1 re-registered with the edge.
- **06:07:58:** Every check except `mybuilds` passed.
- **06:08:03:** worker2's cloudflared logged its first failed lookup of an
  in-cluster service.
- **06:08:33–06:08:58:** `OriginHealthy`, `NidsHealthy`, `SiteHealthy` and
  `ClusterHealthy` returned to `OK`.
- **06:09:00:** The control plane's cloudflared Pod made its first unanswered
  connection to the status-api Pod on worker2 (`10.42.1.124:3000`), according
  to the NIDS sensor's Zeek `conn.log`. These continued until 16:42:01.
- **06:12:16–07:38:16:** Intermittent read timeouts on `site`, `origin`, `nids`
  and `cluster` (119 in 87 runs). `ClusterHealthy` flapped nine times,
  `OriginHealthy` four times and `SiteHealthy` twice.
- **07:38:58:** `ClusterHealthy` returned to `OK` for the last time. Only
  `mybuilds` kept failing.
- **16:34:56:** Investigation began with the CloudWatch alarm history, then the
  probe logs.
- **16:35–16:39:** The mybuilds log showed DNS timeouts. A test Pod on each node
  found that DNS failed only on worker2, even when sent straight to the CoreDNS
  Pod IP. From the control plane, Pods on worker2 did not answer ping or HTTP,
  while Pods on worker1 did. The flannel forwarding entries on the control plane
  matched worker2's advertised VTEP MAC and node address (192.168.1.143), and
  the node was `Ready` with no condition changes since October 22.
- **16:40–16:43:** Moving mybuilds to worker1 was considered and rejected. The
  Deployment is pinned to worker2, which boots from a USB SSD while worker1 runs
  from an SD card. Its `local-path` volume is bound to worker2, and Litestream's
  S3 copy was likely stale.
- **16:44:01:** worker2 went `NotReady` as the operator rebooted it.
- **16:44:50:** worker2 was `Ready` again, now advertising 192.168.1.158 for
  flannel.
- **16:45:42–16:45:49:** Litestream restored and resumed, mybuilds started
  listening, and worker2's cloudflared re-registered four edge connections.
- **16:46:03:** Every Pod on worker2 was running. From the control plane, all of
  them answered ping, and `/healthz` returned 200 through the Service and the
  public URL.
- **16:46:33:** `MybuildsHealthy` returned to `OK`.

## Causes

1. **Triggering cause: the home gateway stopped forwarding for about three
   minutes.** The gateway was unreachable from the control plane over both
   Ethernet and Wi-Fi from about 06:02:52 to 06:05:58, and its Wi-Fi was not
   stable again until 06:09. The pattern matches a gateway restart, as in the
   [November 3 gateway outage](2026-11-03-gateway-outage-external-probe-alarms.md).
   The gateway's own logs were not checked, so the reason was not determined.
2. **Main cause: the pod network between the control plane and worker2 did not
   recover.** After the gateway came back, packets from the control plane's
   flannel interface to worker2's Pods were lost. Worker2's host still answered
   ping at 192.168.1.143 (0.7 ms), and the kubelet API and the k3s agent tunnel
   kept working. Inference: the overlay most likely ran over worker2's Wi-Fi.
   After the reboot, 192.168.1.143 answered ARP with the gateway's Wi-Fi-side
   MAC (`e0:22:03:50:d3:f7`) rather than a Raspberry Pi MAC, and worker2 came
   back on its Ethernet MAC (`88:a2:9e:a8:82:a6`) at 192.168.1.158. Unlike the
   control plane, the workers have no `flannel-iface` or `node-ip` pinning, so
   the agent uses whatever interface it detects at startup. Why VXLAN to that
   address failed while host traffic did not was not determined: worker2's
   journal and Wi-Fi state could not be inspected. Whether worker1 could still
   reach worker2's Pods was not tested. The NIDS sensor, which decodes flannel's
   VXLAN, shows the overlay failed in both directions. Before 06:00, about 4,070
   VXLAN flows an hour came from 192.168.1.143 to the control plane. From 07:00
   there were none, while the control plane kept sending 1,600–1,800 an hour to
   that address. Over the same period the control plane's connections to
   worker1's Pods completed normally.
3. **Contributing condition: cluster DNS had one replica, on the control
   plane.** Losing the path to one node took away DNS for every Pod on worker2,
   and with it SQS, S3 and in-cluster service lookups. Node and Pod health stayed
   green, so Kubernetes took no action.
4. **Contributing condition: a stuck connector degraded every endpoint.**
   Cloudflare kept routing some requests to worker2's connector, which had
   working edge connections but could not resolve the origin services. Those
   requests hung until the probe's timeout, producing the 06:12–07:38 flapping.
   Why that traffic stopped after 07:38 was not determined. The control plane's
   own connector was also affected: from 06:09 to 16:42 its connection attempts
   to Pods on worker2 went unanswered. That included 1,522 attempts to the
   status-api Pod on port 3000 and, at 16:36, the mybuilds Pod on port 8080.
   So requests the control plane's connector sent to a Service with endpoints on
   worker2 failed as well.
5. **Contributing condition: the long-running alarm got no attention for 10.5
   hours.** Alerting worked: `MybuildsHealthy` went to `ALARM` within two
   minutes. But it arrived among 39 morning notifications, most of them flaps
   that cleared themselves, and the alarm never re-notified while it stayed
   red. This made the operator's response time 10.5 hours.

## Resolution

The operator rebooted worker2 at about 16:44. It returned on its Ethernet
interface, flannel re-established the overlay with the new address, and
CoreDNS, the SQS endpoint and the in-cluster services became resolvable from
worker2's Pods again. `MybuildsHealthy` returned to `OK` at 16:46:33.

The corrective change,
[#117](https://github.com/spicyhek/homelab-infra/pull/117), adds
[`host/worker`](../../host/worker/README.md). It is a K3s agent drop-in that sets
`flannel-iface: eth0` on both workers, plus an installer and a CI syntax check.
`node-ip` is not pinned because the workers' wired addresses come from DHCP
without a reservation. It takes effect once installed on each worker and
`k3s-agent` is restarted.

## Follow-up actions

| Priority | Action | Owner | Status |
| --- | --- | --- | --- |
| P1 | Run `host/worker/install.sh --restart-k3s-agent` (merged in #117) on worker2 and worker1; confirm the node InternalIP and flannel `public-ip` both equal the `eth0` address | Operator | Open |
| P1 | Reserve DHCP addresses for the workers' `eth0` MACs (`88:a2:9e:a8:82:70`, `88:a2:9e:a8:82:a6`), then pin `node-ip` in `host/worker/91-network.yaml` | Operator | Open |
| P1 | Add a check that resolves a cluster name and reaches a Pod on every node, so lost overlay or DNS on one node raises an alarm instead of only a service-level timeout. The NIDS sensor's `conn.log` already shows the signal from about 06:09: outer VXLAN to one node with nothing coming back, and every connection to that node's pod CIDR `S0` | Operator | Open |
| P2 | Re-notify, or escalate, when an alarm stays in `ALARM` for more than an hour | Operator | Open |
| P2 | Run CoreDNS with replicas on more than one node, or add a node-local DNS cache, so one node's overlay loss does not remove its DNS | Operator | Open |
| P2 | Check that the Litestream S3 replica for mybuilds is current, and whether SQS messages were waiting during the outage | Operator | Open |
| P2 | Check the gateway's logs for a restart or firmware update at about 06:02 on December 8 and 10:05 on November 3 | Operator | Open |

## Evidence and limits

The timeline comes from these records:
- the probe Lambda's CloudWatch Logs
- the CloudWatch alarm history
- CloudTrail (for the investigation start)
- the cloudflared logs of all three connectors, including worker2's container
  from before the reboot
- the mybuilds and Litestream container logs
- the control-plane journal (network guard, `wpa_supplicant`,
  `systemd-networkd`, k3s)
- the control plane's flannel forwarding and neighbor tables
- node conditions and annotations
- DNS tests from short-lived Pods on each node
- the NIDS sensor's Zeek `conn.log` on the control plane (hourly files for
  04:00–16:59), and the NIDS alert rows for 06:00–16:59, read on December 8
  after the incident

worker2's journal, interface state and Wi-Fi configuration were not inspected
before or after the reboot. That is why the claim that the overlay ran over Wi-Fi
is an inference from MAC addresses. The gateway's logs, Cloudflare's request
analytics, the SQS queue depth and the S3 replica were not examined. When worker2
started using 192.168.1.143 is unknown. The worker2 Pod IPs in the NIDS records
(`10.42.1.124`, `10.42.1.168`) were reassigned by the reboot. They are matched to
status-api and mybuilds by port and by the list of Pods on worker2, not by a
Pod listing from the time.
