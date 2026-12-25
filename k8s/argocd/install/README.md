# Argo CD installation

`kustomization.yml` pins the upstream, non-HA Argo CD manifest. Argo CD does not
manage its own installation, so a bad upgrade cannot remove the tool needed to
undo it. Merging a change here deploys nothing: apply it by hand.

The settings in `argocd-notifications-cm` belong to
[`../notifications`](../notifications), which Argo CD does sync. The upstream
manifest declares that ConfigMap without data, so applying it leaves them alone.

## Apply or upgrade

1. Change the version in `kustomization.yml`, open a pull request and merge it.
   For a new minor version, read the
   [upgrade notes](https://argo-cd.readthedocs.io/en/stable/operator-manual/upgrading/overview/)
   first.
2. On the control plane, once `~/projects/homelab-infra` has the merged commit,
   review the change. `kubectl diff` exits 1 when there are differences.

   ```bash
   sudo k3s kubectl diff --server-side --force-conflicts -k ~/projects/homelab-infra/k8s/argocd/install
   ```

   Stop if it reverts something that was changed on the cluster on purpose, for
   example in `argocd-cm`.
3. Apply it. Applications keep running, but Argo CD pauses while its Pods
   restart.

   ```bash
   sudo k3s kubectl apply --server-side --force-conflicts -k ~/projects/homelab-infra/k8s/argocd/install
   ```

4. Check that every rollout finishes, and that all Applications return to
   `Synced` and `Healthy`.

   ```bash
   sudo k3s kubectl -n argocd rollout status deployment,statefulset --timeout=5m
   sudo k3s kubectl -n argocd get applications
   ```

To roll back within the same minor version, revert the commit and apply again.

## Repo-server and node reboots

After a node reboot, Kubernetes keeps a Pod's `emptyDir` and runs its init
containers again. Before v3.3.7, `copyutil` used `ln -s`, which failed with
`/bin/ln: Already exists` because the link from the first start was still there.
Argo CD could not render manifests until the Pod was deleted. This happened on
[December 20](../../../docs/postmortems/2026-12-20-house-power-outage-full-cluster-restart.md)
and again on
[December 23, 2026](../../../docs/postmortems/2026-12-23-control-plane-ethernet-transmit-stall.md).
Later versions use `ln -sf`.
