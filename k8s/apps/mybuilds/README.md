# mybuilds

Delivery-tracking app for the cluster
([spicyhek/mybuilds](https://github.com/spicyhek/mybuilds)). One pod on
`homelab-worker2`: the app, a Litestream sidecar that streams its SQLite
database to S3, and an init container that restores from S3 when the volume
is empty.

| File | Purpose |
| --- | --- |
| [`deploy.yml`](deploy.yml) | PVC, Deployment (Recreate, one replica), Service |
| [`rbac.yml`](rbac.yml) | ServiceAccount and read-only Role for the runtime watch |
| [`litestream.yml`](litestream.yml) | Litestream config, mounted through a generated ConfigMap |
| [`release-patch.yml`](release-patch.yml) | Release annotations and `RELEASE_ID`, rewritten by mybuilds' `bump-gitops` job |
| [`kustomization.yml`](kustomization.yml) | Image digest pin and the pieces above |
| [`../../argocd/applications/mybuilds.yml`](../../argocd/applications/mybuilds.yml) | Argo CD Application; **merging it deploys** |

## Before merging

`homelab-apps` syncs `k8s/argocd/applications` automatically, so merging the
Application is the deploy. Check each of these first:

1. **Disk baseline:** the planned week was waived on 2026-11-12. The "before"
   window is 2026-11-11 05:28 UTC to the deploy, about 27 hours, in which
   worker2's `sda` averaged 0.13% busy with 0.48 ms mean write latency.
2. **The image pin is the newest `main` build.** The first deploy pins
   `mybuilds/c5923c1/production/3` (SSE and the pipeline UI), set by hand
   with the same commands as `bump-gitops`. If `main` has moved on, re-pin
   (the digest is in the `Resolve digest` step of mybuilds' release run) or
   merge and then re-run `bump-gitops` on the latest `main` run.
3. **`INFRA_REPO_TOKEN` exists in the mybuilds repository**, the same kind of
   fine-grained token personal-site uses. Until the manifests are on `main`,
   mybuilds' `bump-gitops` job only warns; after that it needs the token on
   every push.
4. **`mybuilds-litestream-aws` exists** in `default` (below). Without it the
   pod stays in `CreateContainerConfigError`.
5. **The tunnel route exists** (below), or the app runs but is unreachable.

After the merge, every push to mybuilds' `main` deploys: `bump-gitops` opens
and squash-merges a `Deploy mybuilds sha-...` pull request here, and Argo CD
syncs it. The reliability scorecard counts these commits as mybuilds
promotions, next to its release workflow runs.

Each ingestion endpoint answers 503 until its key is in `mybuilds-ingest`
and the pod has restarted.

## Tracking itself

mybuilds is in its own service map, so its deploys appear next to
personal-site's (its `docs/self-tracking.md`). That needs the same wiring as
any tracked repository ([below](#wiring-up-a-tracked-repository), with
`repo=spicyhek/mybuilds`), the `managed` label on the Deployment and the
notification annotations on the Application, both in this directory.

A deploy of mybuilds replaces the one pod (`Recreate`), so nothing is
watching for the few seconds in between. The old pod records the start of
the rollout before it stops; the new pod finds the finished rollout in its
first list and rebuilds the pod steps from object timestamps, which the UI
labels *reconstructed*. The new pod then verifies its own public URL, which
is why the AWS probe stays the independent check of mybuilds.

## Service map

[`services.json`](services.json) lists the services mybuilds tracks: each
one's repository, release workflow and job names, Argo CD Application,
workload and public check (mybuilds' `internal/services/services.go`). It is
mounted from the `mybuilds-services` ConfigMap and named by
`MYBUILDS_SERVICES_FILE`. Since mybuilds 1.14.0 the image has no built-in map,
so without the file it logs a warning and tracks nothing.

Editing the file changes the ConfigMap's hash suffix, which restarts the
pod. That deploy shows up in mybuilds as a config release of mybuilds.

## Secrets

Both are created by hand and never stored in Git.

- `mybuilds-litestream-aws`: S3 credentials, see [Litestream replica](#litestream-replica).
- `mybuilds-ingest`: one key per ingestion endpoint. Every key is optional.

| Key | Also configured in |
| --- | --- |
| `MYBUILDS_GITHUB_WEBHOOK_SECRET` | The webhook on each tracked repository (Workflow runs and Workflow jobs events) |
| `MYBUILDS_CI_EVENT_SECRET` | The `MYBUILDS_CI_EVENT_SECRET` Actions secret of each tracked repository |
| `MYBUILDS_ARGOCD_TOKEN` | The `mybuilds-argocd-token` key of `argocd-notifications-secret`, used by the `mybuilds` webhook service in [`../../argocd/notifications`](../../argocd/notifications) |
| `MYBUILDS_GITHUB_TOKEN` | Nowhere else: a fine-grained GitHub token for the tracked repositories with Actions: Read-only, which lets mybuilds follow running jobs' steps. Add it with `kubectl -n default patch secret mybuilds-ingest --type merge -p '{"stringData":{"MYBUILDS_GITHUB_TOKEN":"…"}}'` |

Generate the values into a file outside the repository, create the Secret
from it, then copy each value to the place in the table and delete the file:

```bash
umask 077
for k in MYBUILDS_GITHUB_WEBHOOK_SECRET MYBUILDS_CI_EVENT_SECRET MYBUILDS_ARGOCD_TOKEN; do
  echo "$k=$(openssl rand -hex 32)"
done > ~/mybuilds-ingest.env
kubectl -n default create secret generic mybuilds-ingest --from-env-file="$HOME/mybuilds-ingest.env"
```

Changing a key needs a pod restart (`kubectl -n default rollout restart
deployment/mybuilds`), since the values are read at startup. The payloads and
signatures are in mybuilds'
[`docs/ingestion.md`](https://github.com/spicyhek/mybuilds/blob/main/docs/ingestion.md).

### Wiring up a tracked repository

Copy each value straight from the Secret so it is never printed. Run this
where `kubectl` can read Secrets and `gh` is signed in as the repository
owner; `secret` decodes one key of `mybuilds-ingest`:

```bash
repo=spicyhek/homelab-hosted-personal-site
secret() { kubectl -n default get secret mybuilds-ingest -o "jsonpath={.data.$1}" | base64 -d; }

# CI events: read by the release workflow's "Report ... to mybuilds" steps.
secret MYBUILDS_CI_EVENT_SECRET | gh secret set MYBUILDS_CI_EVENT_SECRET --repo "$repo"

# Webhook: Workflow runs and Workflow jobs only. GitHub masks the secret in its reply.
jq -n --arg secret "$(secret MYBUILDS_GITHUB_WEBHOOK_SECRET)" '{
    name: "web", active: true, events: ["workflow_run", "workflow_job"],
    config: {url: "https://mybuilds.brendanmanley.com/hooks/github",
             content_type: "json", insecure_ssl: "0", secret: $secret}}' |
  gh api "repos/$repo/hooks" --input - --jq '.id'
```

The Argo CD token is set once for the cluster; the notifications controller
reloads its Secret without a restart. The value is copied base64-encoded, as
stored:

```bash
token="$(kubectl -n default get secret mybuilds-ingest -o jsonpath='{.data.MYBUILDS_ARGOCD_TOKEN}')"
kubectl -n argocd patch secret argocd-notifications-secret --type merge \
  --patch "{\"data\":{\"mybuilds-argocd-token\":\"${token}\"}}"
unset token
```

An Application reports to mybuilds once it carries the four
`notifications.argoproj.io/subscribe.mybuilds-*.mybuilds` annotations, as
[`personal-site.yml`](../../argocd/applications/personal-site.yml) does, and
is in mybuilds' [service map](#service-map). GitHub's webhook page lists each delivery and its
response, which is the quickest check after the first push.

## Ingestion buffer

GitHub, CI and Argo CD deliveries go through a Cloudflare Worker that queues
them in SQS, and mybuilds drains the queue, so a restart of the pod loses
nothing (mybuilds' `docs/buffer.md`). The queues and the two IAM users are in
[`../../../terraform/reliability-control-plane/mybuilds-ingest.tf`](../../../terraform/reliability-control-plane/mybuilds-ingest.tf);
their access keys are created by hand, like the Litestream user's, so no
secret sits in the Terraform state. To set it up:

1. Merge the Terraform change and let the `production` apply run.
2. Create the keys and the Secret. The consumer is off until the Secret
   exists, and reads it at startup:

   ```bash
   umask 077
   aws iam create-access-key --user-name mybuilds-ingest-consumer \
     --query 'AccessKey.[AccessKeyId,SecretAccessKey]' --output text |
     awk '{print "MYBUILDS_SQS_ACCESS_KEY_ID=" $1; print "MYBUILDS_SQS_SECRET_ACCESS_KEY=" $2}' > ~/mybuilds-sqs.env
   echo "MYBUILDS_SQS_QUEUE_URL=https://sqs.us-west-1.amazonaws.com/062700375181/mybuilds-ingest" >> ~/mybuilds-sqs.env
   kubectl -n default create secret generic mybuilds-sqs --from-env-file="$HOME/mybuilds-sqs.env"
   rm ~/mybuilds-sqs.env
   kubectl -n default rollout restart deployment/mybuilds
   ```

3. Give the Worker its secrets, from the mybuilds repository's `worker/`
   directory, signed in to Cloudflare with `wrangler login`: the
   `mybuilds-ingest-worker` user's key (`aws iam create-access-key
   --user-name mybuilds-ingest-worker`) as `AWS_ACCESS_KEY_ID` and
   `AWS_SECRET_ACCESS_KEY`, and the three keys of `mybuilds-ingest` under
   their own names, each with `wrangler secret put <NAME>`.
4. Add `CLOUDFLARE_API_TOKEN` (Workers Scripts and Workers Routes edit) and
   `CLOUDFLARE_ACCOUNT_ID` to the mybuilds repository's secrets. The release
   workflow deploys the Worker and its routes whenever `worker/` changes;
   the first deploy can also be `wrangler deploy` by hand.
5. In the Cloudflare dashboard, set the Worker's route to **fail open**, so
   that past the free plan's daily limit requests fall through the tunnel to
   mybuilds instead of being refused.

The Argo CD notification URL in [`../../argocd/notifications`](../../argocd/notifications)
is the public one for the same reason. A delivery that fails five times
lands in `mybuilds-ingest-dlq`; inspect it with `aws sqs receive-message`
and redrive it from the console once the cause is fixed.

## Tunnel route

The tunnel is remotely managed, so its routes live in the Cloudflare
dashboard, not here. Add a public hostname to the homelab tunnel:

- Hostname: `mybuilds.brendanmanley.com`
- Service: `HTTP` `mybuilds.default.svc.cluster.local:80`

Only Service port 80 is routed. `/metrics` is on port 9090 and stays
cluster-internal. The Worker route above takes the ingestion paths on the
same hostname without changing this route.

## After deploying

```bash
kubectl -n default rollout status deployment/mybuilds
kubectl -n default logs deployment/mybuilds -c litestream --tail=20
curl -sI https://mybuilds.brendanmanley.com/healthz | grep -i x-release-id
aws s3 ls s3://homelab-backups-062700375181-us-west-1-an/mybuilds/ --recursive | head
```

The release ID header should match `release-patch.yml`, and Litestream should
have written a snapshot under `mybuilds/` within a minute.

## Restore and rollback

- **Lost volume:** delete the PVC and the pod. The new volume is empty, so the
  init container restores the latest replica before the app starts.
- **Bad image:** revert the `Deploy mybuilds sha-...` commit, or push a fix
  to mybuilds' `main`, which promotes itself. The schema migrates forward only, so a rollback across
  a migration needs a restore from a point in time before it
  (`litestream restore -timestamp`).
- **Remove the app:** delete `../../argocd/applications/mybuilds.yml`. Argo
  CD prunes the workload; the PVC's local-path volume is deleted with it, and
  the S3 replica stays.

The security context is restricted: uid 65532 (the image's `nonroot`), no
capabilities, read-only root filesystem.

## Runtime watch

The Rollout stage comes from a read-only watch of the Deployments,
ReplicaSets and Pods labeled `mybuilds.brendanmanley.com/managed=true`
([`rbac.yml`](rbac.yml)):

- ServiceAccount `mybuilds` with Role `mybuilds-runtime-watch`: `get`,
  `list` and `watch` on `deployments` and `replicasets` (apps) and `pods`
  in `default`. No Secrets, exec, logs or write verbs.
- The token is not automounted. A projected volume mounts a short-lived
  token, the cluster CA and the namespace into the `mybuilds` container only,
  so the Litestream containers have no API access.
- The informers resync every 30 minutes from their cache; only their
  initial list and watch reach the API server.

Check the permissions with:

```bash
kubectl auth can-i --list -n default --as=system:serviceaccount:default:mybuilds
```

If the Role is missing, the app still runs; it logs list errors and its
releases stop at Reconcile. `mybuilds_runtime_watch_synced` on the metrics
port turns 1 once the watch has listed everything.

## Litestream replica

A Litestream sidecar streams the SQLite database to
`s3://homelab-backups-062700375181-us-west-1-an/mybuilds/`. An init container
restores from there when the volume is empty.

- **IAM user:** `homelab-mybuilds-litestream`, with only
  [`litestream-iam-policy.json`](litestream-iam-policy.json): list, read, write
  and delete under `mybuilds/`, plus `s3:GetBucketLocation`. It has no access to
  `sqlite-backups/` or any other prefix.
- **Bucket:** private, AES256 default encryption, versioning enabled.
  Litestream deletes old WAL segments and snapshots continuously, so the
  `mybuilds/` lifecycle rule in
  [`../../backups/bucket-lifecycle.json`](../../backups/bucket-lifecycle.json)
  expires replaced versions after 7 days and aborts multipart uploads left
  incomplete for a day. Without it, every deleted object would be kept forever.
- **Kubernetes Secret:** `mybuilds-litestream-aws` in `default`, with
  `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`. It is created by hand and is
  not stored in Git.

The CI Terraform apply role cannot manage IAM users or bucket lifecycle, so
these are applied by hand, like the NIDS backup user. They move into Terraform
in M4 together with the SQS users.

### Setup

Run with an admin AWS profile. `put-bucket-lifecycle-configuration` replaces
the bucket's whole lifecycle configuration, so the file also carries the
existing `backups/` rule. Compare it with
`aws s3api get-bucket-lifecycle-configuration` first.

```bash
aws iam create-user --user-name homelab-mybuilds-litestream \
  --tags Key=Project,Value=mybuilds Key=ManagedBy,Value=manual

aws iam put-user-policy --user-name homelab-mybuilds-litestream \
  --policy-name MybuildsLitestreamReplica \
  --policy-document file://k8s/apps/mybuilds/litestream-iam-policy.json

aws s3api put-bucket-lifecycle-configuration \
  --bucket homelab-backups-062700375181-us-west-1-an \
  --lifecycle-configuration file://k8s/backups/bucket-lifecycle.json
```

Create the access key and the Secret in one step, so the key is never printed.
This needs `kubectl` with write access:

```bash
aws iam create-access-key --user-name homelab-mybuilds-litestream \
  --query 'AccessKey.[AccessKeyId,SecretAccessKey]' --output text |
  { read -r id secret
    kubectl -n default create secret generic mybuilds-litestream-aws \
      --from-literal=AWS_ACCESS_KEY_ID="$id" \
      --from-literal=AWS_SECRET_ACCESS_KEY="$secret"; }
```

## Placement

Pin the pod and its local-path volume to `homelab-worker2`, which boots from a
USB SSD. `homelab-worker1` runs on an SD card, and the control plane's disk
already holds the k3s datastore, NIDS and Zeek. On 2026-11-10 each worker had
about 380 MiB available, with cloudflared, a personal-site replica and a
status-api replica running. The planned budget is 96 MiB requested and 256 MiB
limit across the app and Litestream containers.

Record a week of disk I/O before deploying; see the queries in
[`../../observability/README.md`](../../observability/README.md#disk-io).
The baseline window is 2026-11-11 05:28 to 2026-11-18 05:28 UTC.

The containers request 96 MiB together (app 48 MiB, Litestream 48 MiB) and
are limited to 256 MiB (160 + 96). The restore init container runs before
either and uses the Litestream budget.

mybuilds' own metrics are not scraped yet. Alloy only keeps an allowlist of
series for Grafana Cloud, so adding them is a separate change.
