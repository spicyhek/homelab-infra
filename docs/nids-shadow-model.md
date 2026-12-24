# nids model: the v2 tree

The nids API has one model: the `zeek-conn-window-v2` tree. It labels every flow with a warm, undegraded window (it
reads the v2 features the Zeek converter sends alongside the normal flows). The rest are stored as unvalidated with
the reason: the ~60 s of cold windows after a converter restart (`window_not_warm`), degraded windows, and flows
without v2 features. Alert-side rules then relabel known benign look-alikes (mynids `app/alert_rules.py`).

If the v2 bundle cannot load or fails on a batch, every flow in it is stored as unvalidated (`v2_unavailable`),
`/healthz` reports `degraded` with "Model inference is unavailable; flows are stored as unvalidated until it
recovers", and `/readyz` stays ready, so ingestion never stops because of the model. Every stored flow records
`model_id`: the model, plus the alert rule that relabeled it if any, or none when no model judged it.

History: v2 ran in shadow beside the original Keras model from 2026-11-05 and became operational on 2026-11-08
(#55). Keras then labeled only the flows v2 could not judge and ran in shadow, until mynids 2.0.0 removed it.
The sections below on promotion and shadow review are the record of that rollout.

Operational v2 model: `nids-v6-tree-baseline-v2`, `tree_model.joblib` sha256
`e0c5b9fd21a3c19880e53eb9694d6f475e6df5f1731318fd96c2b010b6ac6ba8`. It passed the mynids reserved final test on
2026-11-05 (all six gates; `mynids/data/evaluation/final-test-nids-v6/FINAL-REPORT.md`, a private local file), ran
in shadow from 2026-11-05, and passed the live parity re-check of 2026-11-07 apart from inherent window ties (see
below). It adds a `BRUTE_FORCE` class; Keras counts brute force under `OTHER_ATTACK`.

## How it is wired

- `k8s/apps/nids/deploy.yml`: `NIDS_OPERATIONAL_MODEL`, `NIDS_V2_MODEL_DIR` and `NIDS_V2_MODEL_SHA256` (the app
  still accepts the older `NIDS_SHADOW_MODEL_*` names), plus a **read-only** hostPath mount of
  `/var/lib/mynids-models` at `/models`. The app unpickles `tree_model.joblib` only if it matches the pinned hash.
- `k8s/daemonsets/zeek/zeek.yml`: `NIDS_EXPORT_FEATURES_V2=true` on `zeek-converter`. If the server ever rejects
  the extra fields (HTTP 422), the batch is resent without them, so v1 flows are never lost.
- The bundle is staged by hand on `homelab-control-plane`, where the nids pod is pinned. It stays out of the public
  `ghcr.io/spicyhek/mynids` image, a ConfigMap (the bundle is ~1.8 MB, over the limit) and the database volume.
  The hostPath uses `type: Directory`: if the stage is missing, the new pod cannot start, and `maxUnavailable: 0`
  keeps the old pod serving.

## 1. Preflight (control plane)

```bash
ssh brendanmanley@192.168.1.104   # Wi-Fi, per host/control-plane/README.md
# Database size: shadow rows roughly double per-flow storage under the same 28-day retention.
# The storage dir is root 0700, so the glob must expand under sudo, not in your shell.
sudo sh -c 'du -sh /var/lib/rancher/k3s/storage/*_default_nids-data'
df -h /
# DNS must work and both images should already be cached (no pull needed); see the 2026-10-29 postmortem.
getent hosts ghcr.io
sudo k3s crictl images | grep -E 'spicyhek/mynids|zeek/zeek'
```

`local-path` does not enforce the PVC's 2Gi request; the node's free space is the real limit. The nids SQLite
backup CronJob is currently suspended (#42), so shadow rows are not backed up either.

## 2. Stage the bundle (before merging)

From the desktop (PowerShell):

```powershell
scp Z:\GithubProjects\mynids\data\models\nids-v6-tree-baseline-v2\tree_model.joblib Z:\GithubProjects\mynids\data\models\nids-v6-tree-baseline-v2\feature_order.json Z:\GithubProjects\mynids\data\models\nids-v6-tree-baseline-v2\label_map.json Z:\GithubProjects\mynids\data\models\nids-v6-tree-baseline-v2\feature_contract.json brendanmanley@192.168.1.104:/tmp/
```

On the control plane:

```bash
sudo install -d -o root -g root -m 0755 /var/lib/mynids-models/nids-v6-tree-baseline-v2
cd /tmp && sudo install -o root -g root -m 0644 tree_model.joblib feature_order.json label_map.json feature_contract.json /var/lib/mynids-models/nids-v6-tree-baseline-v2/
sha256sum /var/lib/mynids-models/nids-v6-tree-baseline-v2/*
rm /tmp/tree_model.joblib /tmp/feature_order.json /tmp/label_map.json /tmp/feature_contract.json
```

Expected hashes:

```
903a23ab41e746a237dc34793ee02de6eb3e138d2db9a551860c7b337c929432  feature_contract.json
a042091f9a60579975e409333b6fd31275eb4c81ef543845c3980b6121a2e8c3  feature_order.json
a592dc474e64d88943112547a030cee7bfa22f41c3bde3523704b49a9a3c2ed5  label_map.json
e0c5b9fd21a3c19880e53eb9694d6f475e6df5f1731318fd96c2b010b6ac6ba8  tree_model.joblib
```

Never overwrite a staged version in place; stage a new version directory and change the env values in Git.

## 3. Merge

Argo CD syncs two applications independently:
- `mynids` rolls the nids pod. The old pod serves until the new one is ready.
- `zeek` restarts the Zeek DaemonSet pod. **This causes a short capture gap.** The converter resumes from its state
  file, and its v2 windows are cold for the first ~60 s.

## 4. Verify

```bash
export KUBECONFIG=/home/brendanmanley/.kube/codex-readonly.yaml
kubectl rollout status deploy/nids --timeout=5m
kubectl rollout status ds/zeek --timeout=5m
kubectl logs deploy/nids --since=10m | grep -i shadow      # no "unavailable" errors expected
kubectl logs ds/zeek -c zeek-converter --since=10m | tail  # no repeated "rejected features_v2"
```

- `/healthz` must not list "Shadow model is configured but unavailable." Operational `status` stays `ok` either way.
- After traffic flows, `GET /api/internal/shadow/summary?hours=1` (ingest token required) should show
  `shadow_available: true`, the `configured_model_id` `nids-v6-tree-baseline-v2:e0c5b9fd21a3`, rising `classified`
  counts, and an agreement matrix against production.

## What to watch during shadow

- **Online vs offline parity.** Training and the final test ran Zeek offline with the image's default `local`
  scripts plus the VXLAN policy. The live sensor loads only `json-logs` plus the same VXLAN redefs.
  - A parity check on 2026-11-07 compared 9.3 h of live conn.log against an offline replay of the same capture
    (`mynids/data/evaluation/analyses/20261103T004336Z-24f3f36a/parity-v1/PARITY.md`, a private local file). It
    found **no difference from the script set** and 0 shadow label flips in 49k flows.
  - It did find that the default 9216-byte `Pcap::snaplen` truncated this host's offloaded apiserver responses
    (up to ~17 KB). That logged false content gaps (`missed_bytes`, history `g`) on ~1.2 % of live connections,
    which offline replays never have. `local.zeek` now sets `Pcap::snaplen = 262144`.
  - The re-check on a 1 h capture after that change
    (`mynids/data/evaluation/analyses/20261107T075956Z-81fd7a5b/parity-v2/PARITY.md`, private) found **0 live-only
    content gaps** (v1: 581), 0 shadow label flips, and identical connection records apart from 2 that were open
    when the capture stopped. Its frozen verdict failed only the all-features criterion (98.7 % vs 99 %), from ±1–2
    window counts caused by live write order and sparse multicast timing, which are inherent to live processing.
- Shadow alert rate vs the final test's 0/h on homelab benign, and disagreements with the production model.
- Database growth and disk I/O on the shared USB NVMe (see the control-plane disk notes).

## Promotion to operational

The mynids promotion gates proposed at least a week of live shadow. **On 2026-11-08 the operator waived the rest of
that week** and promoted after about 3 days (from 2026-11-05 ~02:00Z). The shadow evidence at that point:
- 114,827 flows a day, with no shadow errors or restarts.
- 22 shadow alerts in 387,150 flows (16 BRUTE_FORCE, 6 DOS_DDOS), all explained and benign:
  - 20 came from three bursts of short SSH sessions from the operator's desktop to the control plane: 1 on 11-06,
    9 from a per-file `scp` copy on 11-07, and 10 from SSH copy tests on 11-08.
  - 2 were single aborted HTTP connections, one confirmed to a Tailscale DERP relay.
- Over the same period, Keras raised about 2,000 benign false positives a day.

The image must be `sha-4160e63…` or later (mynids #12), which already runs with Keras operational and records
`model_id`.

1. **Database backup: optional, and skipped for this promotion.** Switching modes rewrites no existing rows: only new
   flows get v2 labels, the schema change already happened in #12, and rolling back is one variable. A full copy, by
   contrast, reads and writes about 3 GB on the control-plane disk, which has stalled etcd under heavy reads. The
   hourly backup CronJob stays suspended (#42) for the same reason. If a copy is wanted anyway, the host has no
   `sqlite3` CLI, so use the pod's Python, whose online backup copies a consistent snapshot while the app keeps
   writing. `pages`/`sleep` throttle it to roughly 10 MB/s (about 5 min for 3 GB); `kubectl cp` is not throttled.
   Run it at a quiet time from the desktop (a kubeconfig with `exec` rights), PowerShell:

   ```powershell
   kubectl exec deploy/nids -- python -c "import sqlite3; s=sqlite3.connect('/data/nids.sqlite3'); d=sqlite3.connect('/tmp/nids-pre-v2.sqlite3'); s.backup(d, pages=256, sleep=0.1); d.close(); s.close(); print('backup ok')"
   $pod = kubectl get pod -l app=nids -o jsonpath='{.items[0].metadata.name}'
   kubectl cp "default/${pod}:/tmp/nids-pre-v2.sqlite3" .\nids-pre-v2.sqlite3
   kubectl exec deploy/nids -- rm /tmp/nids-pre-v2.sqlite3
   python -c "import sqlite3; print(sqlite3.connect('nids-pre-v2.sqlite3').execute('PRAGMA quick_check').fetchone())"
   ```

   Expect `('ok',)`. Keep the copy off the host; it holds 28 days of flow metadata.
2. **Merge.** Only the nids pod restarts (Zeek is untouched). The bundle is already staged; nothing to copy.
3. **Verify** (same kubeconfig as above):

   ```bash
   kubectl rollout status deploy/nids --timeout=5m
   kubectl logs deploy/nids --since=10m | grep -iE 'v2 model|shadow|traceback'   # nothing expected
   ```

   - `/healthz`: `status` `ok`, no "Keras fallback" warning.
   - The public dashboard shows `nids-v6-tree-baseline-v2` as the model and has a "Suspected brute force" card.
   - `GET /api/internal/shadow/summary?hours=1` (ingest token): `operational_model: v2`, `configured_model_id`
     `cicids2018_dense_model:…` (Keras is the shadow now), `shadow_available: true`, and
     `operational_label_sources` with `nids-v6-tree-baseline-v2:e0c5b9fd21a3` taking most flows.
4. **Watch for several days.**
   - Operational alerts should fall from Keras's ~90–105/h of benign false positives to near 0.
   - The Keras share of `operational_label_sources` is the fallback rate: it should be small and mostly right after
     restarts. A large or growing share means v2 is not judging flows; check `/healthz`.
   - In the shadow agreement matrix, rows are now v2 (production) and columns Keras (shadow). Review every flow
     that v2 labels as an attack, whatever Keras says.
   - **Known false positives in shadow** (2026-11-05 to 11-08, all benign):
     - BRUTE_FORCE on bursts of short SSH sessions from the operator's desktop, and DOS_DDOS when those sessions
       end with a TCP reset, as Windows `scp` often does. Per-file `scp` copies and quick test logins to the control
       plane did this: a handful of sessions within a minute was enough, and one burst raised 9 alerts in 6 s. The
       model sees connection counts, not login results, so a burst of real logins looks like a burst of guesses. `scp` opens one login per
       `host:` argument, so fetch several files with one login instead: `scp -r host:/dir .`, a quoted remote
       wildcard (`scp "host:/var/lib/zeek-logs/conn.2026-11-07-0*.log" .`), or
       `ssh host "tar cf - -C /dir a b" | tar xf -` from Git Bash. Windows OpenSSH cannot multiplex connections.
       (Tested 2026-11-08; the table is in mynids `training/CAPTURE_GUIDE.md`.)
     - BRUTE_FORCE on AI-agent diagnostic sessions (Claude Code), which run each check as a separate
       `ssh brendanmanley@homelab-control-plane "..."` from Git Bash. Seen in operation on 2026-11-23 23:26–23:32 PST
       (1 alert, bucket 2026-11-24T07:00Z): 9 sessions in 6 minutes, all `Accepted publickey` with the desktop's
       `homelab` key (`SHA256:VYTCCx…`) on the first attempt, `conn_state` `SF`, 0 failed or pre-auth attempts in sshd,
       and each login matched a Bash tool call in the session transcript. It recurred on 2026-11-25 13:10–13:11 PST
       (bucket 2026-11-25T21:00Z) from the investigation of that alert: 6 sessions in 65 s. To tell this case apart,
       check sshd (`journalctl -u ssh`): every session is `Accepted publickey` for `brendanmanley` with the
       `homelab` key and nothing failed. The source is a temporary IPv6 address in the LAN prefix that the desktop
       rotates. The Zeek `ssh.log` client depends on the agent's shell: `SSH-2.0-OpenSSH_9.7` from Git Bash,
       `SSH-2.0-OpenSSH_for_Windows_9.5` from PowerShell. Zeek's `auth_attempts` can read 3 for Windows `ssh` even
       though sshd logged no failures, so go by sshd, not that field. To reduce it, batch checks into fewer `ssh`
       calls.
     - DOS_DDOS on a single aborted HTTP connection to a Tailscale DERP relay (`derp*.tailscale.com`). Seen in
       operation on 2026-11-25 13:47 PST (bucket 2026-11-25T21:00Z): control plane → `192.73.240.121:80`, 3 packets,
       history `ShR`. Tailscale reaches DERP relays by IP from its DERP map, so `dns.log` has no lookup for them. To
       tell this case apart, look for other connections to the same IP in the same minute: `http.log` shows
       `GET /generate_204` from `Go-http-client/1.1` answered 204 (Tailscale's captive-portal check), and `conn.log`
       usually shows STUN to UDP 3478. It recurred in a new form on 2026-12-08 06:06 PST (2 alerts at 0.54, bucket
       2026-12-08T14:00Z) while Tailscale reconnected after the gateway restart in
       [postmortem 2026-12-08](postmortems/2026-12-08-gateway-restart-worker2-overlay-loss.md): unanswered SYNs to
       `172.237.61.197:443` and `176.58.93.154:443` (`S0`, history `S`, 2 packets, no reply), among 22–26 such
       attempts per IP in 5 minutes. The same IPs had STUN on UDP 3478 and, for one of them, `GET /generate_204`
       on port 80.
     - OTHER_ATTACK on DNS retries over TCP that the router refuses. Seen in operation on 2026-11-25 13:49–13:52 PST
       (3 alerts at 0.61–0.64, bucket 2026-11-25T21:00Z). When the router (`192.168.1.254`, `2600:1700:38c0:a2e0::1`)
       doesn't answer a UDP query, here `github.com AAAA`, the control plane's resolver retries over TCP/53. The router
       doesn't serve DNS over TCP, so every attempt is `REJ` with history `Sr` (1 packet each way). It sent about 70
       such pairs over IPv4 and IPv6 between 13:49 and 13:56 PST, and v2 flagged 3 of them. In the same 5 minutes
       the router left about half of the control plane's UDP queries unanswered (Zeek `S0`). No Kubernetes job or
       systemd timer ran then. The `github.com` lookups are probably Argo CD's repo-server polling Git through
       CoreDNS (an `_grpc_config.argocd-repo-server` lookup appears in the same seconds). Lookups of the
       `homelab-backups-…` S3 bucket were happening at the same time too. To tell this case apart, check that the source is the control plane, the destination is the
       router on TCP 53, `conn_state` is `REJ` and `dns.log` has unanswered UDP queries (no `rcode`) just before.
       It recurred on 2026-12-08 06:08:16 PST (3 alerts at 0.62, bucket 2026-12-08T14:00Z), two minutes after the
       gateway came back from the restart in
       [postmortem 2026-12-08](postmortems/2026-12-08-gateway-restart-worker2-overlay-loss.md), under mynids 2.1.0.
       The refused-attempt rule did not clear them. The stored rows do not keep the window features, so which of the
       rule's limits they exceeded was not checked.
     - DOS_DDOS on the control plane's unanswered connection attempts to the router on TCP 1400 while the gateway
       restarts. Seen in operation on 2026-12-08 06:02:52–06:03:03 PST (3 alerts at 0.64–1.00, bucket
       2026-12-08T14:00Z), during the gateway outage in
       [postmortem 2026-12-08](postmortems/2026-12-08-gateway-restart-worker2-overlay-loss.md). Control plane →
       `192.168.1.254:1400`, `S0`, history `S`, 2 packets, no reply. In the 06:00 PST hour the control plane sent 17
       of these that went unanswered and 43 that the router refused once it was back (`REJ`, not flagged), plus 49
       unanswered UDP 5351 (NAT-PMP/PCP) queries. Smaller sets appeared in the 08:00 and 16:00 PST hours and none in
       the hours before 06:00, so the traffic follows network changes. UDP 5351 suggests Tailscale's port-mapping
       probe; the sending process was not confirmed. To tell this case apart, check that the source is the control
       plane, the destination is the router on TCP 1400 or UDP 5351, and the gateway was unreachable at the time
       (the network guard logs `gateway-unreachable`).
     - DOS_DDOS on the control plane's unanswered connection attempts to Pods on a node whose pod network is down.
       Benign as traffic, but a real outage signal. Seen in operation on 2026-12-08 08:42–12:35 PST (11 alerts at
       0.55–0.85, buckets 16:00Z–20:00Z) and 16:36:55 PST (1 alert at 0.94, bucket 2026-12-09T00:00Z), while the
       VXLAN overlay to worker2 was down
       ([postmortem 2026-12-08](postmortems/2026-12-08-gateway-restart-worker2-overlay-loss.md)). The source is the
       control plane's cloudflared Pod (`10.42.0.209`) and the destinations are Pods in worker2's pod CIDR
       (`10.42.1.0/24`): `10.42.1.124:3000` (status-api's port) and `10.42.1.168:8080` (mybuilds' port).
       Every attempt is `S0`, history `S`, 2 packets, no reply. Because the sensor decodes flannel VXLAN, `conn.log`
       shows the failure directly:
       - The control plane made 530–1,030 unanswered connections an hour to Pods on worker2 from 06:09 to 16:42 PST,
         1,522 of them to `10.42.1.124:3000`. Before 06:00 it made none (worker2's Pods called the control plane, not
         the other way round).
       - Outer VXLAN (UDP 8472, service `vxlan`) from the control plane to worker2's `192.168.1.143` continued at
         1,600–1,800 flows an hour, but return traffic from `.143` fell from about 4,070 an hour to none from 07:00
         PST on.
       - Connections from the control plane to worker1's Pods (`10.42.2.0/24`) completed (`SF`) the whole time.

       The model flagged 11 of the 1,522 attempts to `10.42.1.124:3000`, and the lone-SYN rule did not clear them. To tell this
       case apart, check that the source is in the control plane's pod CIDR (`10.42.0.0/24`), every destination is
       in one other node's pod CIDR, all attempts are `S0`, and `conn.log` shows outer VXLAN to that node with none
       coming back. Treat it as an outage to fix, not an attack: check the node's overlay and DNS
       (`kubectl get nodes -o wide`, a test Pod on that node).
     - DOS_DDOS on the workers' unanswered connection attempts to the Kubernetes API while the control plane cannot
       transmit. Benign as traffic, but a real outage signal. Seen in operation on 2026-12-23 18:19:49–18:20:01 PST
       (43 alerts at 1.00, bucket 2026-12-24T02:00Z), during the Ethernet stall in
       [postmortem 2026-12-23](postmortems/2026-12-23-control-plane-ethernet-transmit-stall.md). worker1
       (`192.168.1.78`, 41 alerts) and worker2 (`192.168.1.158`, 2 alerts) → `192.168.1.122:6443`, all `S0`, history
       `S`, 1–5 packets, no reply. This is the reverse direction of the 2026-12-08 case above. The control plane
       still received, so Zeek saw the attempts arrive: 62 from worker1 and 24 from worker2 between 18:19:44 and
       18:20:01, and none after that. The lone-SYN rule did not clear the 43, probably because worker1 exceeded its
       limit of 10 same-service connections in 60 s; the stored rows do not keep the window features, so this was
       not checked. To tell this case apart, check that the sources are only the workers' node addresses, the
       destination is the control plane on TCP 6443, every attempt is `S0`, and the network guard logs
       `wired-unreachable` at the same time.
     - DOS_DDOS on a worker's short API connections just after the control plane comes back. Seen in operation on
       2026-12-23 20:00:50 PST (2 alerts at 0.83 and 0.88, bucket 2026-12-24T04:00Z), 10 seconds after both workers
       became `Ready` in the same incident. worker2 → `192.168.1.122:6443`, TLS, `RSTO`, histories `ShADadR` and
       `ShADadFRR`, under 0.1 s, 1,690 bytes sent and 2,664 received on both. The worker reset them itself; what it
       was doing was not checked. To tell this case apart, check that the source is a worker, the handshake
       completed, and most of the worker's other connections to 6443 around then ended normally (`SF`, 22 of 25
       here).

## Roll back

- **To another v2 bundle:** stage it under `/var/lib/mynids-models` and point `NIDS_V2_MODEL_DIR` /
  `NIDS_V2_MODEL_SHA256` at it. Stored rows keep the `model_id` that labeled them.
- **To the Keras model:** no longer possible in place. mynids 2.0.0 removed it, and `NIDS_OPERATIONAL_MODEL=keras`
  now stops the app at startup. Deploying a 1.x image (1.10.0 is the last) with `NIDS_OPERATIONAL_MODEL=keras`
  restores it.
