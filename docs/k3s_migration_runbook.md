# Zivo k3s Migration & Zero-Downtime Operations Runbook

Dedicated single-VPS (expandable to multi-node HA) k3s deployment for Zivo
only. Uses **CloudNativePG (PostgreSQL 18 + built-in PgBouncer + Barman Cloud
Plugin)**, **SeaweedFS** (Apache 2.0 S3 replacement for archived MinIO),
**Traefik + cert-manager**, **ArgoCD `RollingSync`**, and Zivo's **ETA engine**
(`zivo-worker-io`, `zivo-worker-cpu`, `zivo-scheduler`).

> **Recommended VPS sizing:** 4 vCPU / 8 GB RAM minimum, **4 to 8 vCPU / 16 GB RAM**
> recommended (headroom for 2 `zivo-app` replicas + rollout surge + Chromium/ffmpeg
> on `zivo-worker-cpu` + CloudNativePG + SeaweedFS).

## 1. Bootstrap k3s on a dedicated Zivo VPS

```bash
# Install k3s with built-in Traefik owning ports 80/443 directly (no Caddy bridge).
curl -sfL https://get.k3s.io | INSTALL_K3S_EXEC="server --write-kubeconfig-mode=644" sh -

# Verify node and Traefik
sudo kubectl get nodes -o wide
sudo kubectl get pods -n kube-system
```

## 2. Install Cluster Operators (one-time)

1. **cert-manager** (Let's Encrypt TLS):
   ```bash
   kubectl apply -f https://github.com/cert-manager/cert-manager/releases/latest/download/cert-manager.yaml
   kubectl wait --for=condition=Available deployment --all -n cert-manager --timeout=180s
   ```
2. **CloudNativePG operator + Barman Cloud plugin**:
   ```bash
   helm repo add cnpg https://cloudnative-pg.github.io/charts
   helm repo update
   helm upgrade --install cnpg cnpg/cloudnative-pg \
     --namespace cnpg-system --create-namespace --wait
   # Install the CNPG Barman Cloud plugin matching your CNPG operator version:
   # https://cloudnative-pg.io/plugin-barman-cloud/
   ```
3. **ArgoCD** (GitOps `RollingSync`):
   ```bash
   kubectl create namespace argocd
   kubectl apply -n argocd -f https://raw.githubusercontent.com/argoproj/argo-cd/stable/manifests/install.yaml
   kubectl wait --for=condition=Available deployment --all -n argocd --timeout=300s
   # Enable progressive syncs (required for ApplicationSet strategy.type: RollingSync)
   kubectl apply -f k8s/argocd/prod/argocd-cmd-params-cm-patch.yaml
   kubectl rollout restart deployment/argocd-applicationset-controller -n argocd
   ```
4. **Confirm PG 18 image tag** in [k8s/platform/cnpg/cluster.yaml](../k8s/platform/cnpg/cluster.yaml)
   matches the current published CloudNativePG PostgreSQL 18 tag.

## 3. Create Namespace & Secrets (never commit plaintext)

```bash
kubectl create namespace zivo

# 1. Copy and fill secret templates locally (or encrypt with SOPS + age):
#    - k8s/platform/cnpg/secrets.example.yaml     -> zivo-pg-app-creds, zivo-pg-backup-s3-creds
#    - k8s/platform/seaweedfs/secrets.example.yaml -> seaweedfs-s3-config
#    - k8s/secrets/zivo-app-secrets.example.yaml  -> zivo-app-secrets
kubectl apply -f /secure/path/cnpg-secrets.yaml
kubectl apply -f /secure/path/seaweedfs-secrets.yaml
kubectl apply -f /secure/path/zivo-app-secrets.yaml

# 2. GHCR image pull secret (if the package is private)
kubectl create secret docker-registry ghcr-pull-secret -n zivo \
  --docker-server=ghcr.io \
  --docker-username=<GITHUB_USER> \
  --docker-password=<GHCR_READ_PACKAGES_PAT>
```

## 4. Build First Image & Deploy via ArgoCD

1. Trigger `.github/workflows/k3s-release.yml` (push tag `k3s-v1.0.0` or run manually).
   This pushes `ghcr.io/benitojd/zivo-tutor:sha-<short>` and commits the tag to
   `k8s/environments/prod/common-values.yaml`.
2. Register the repository in ArgoCD and apply the App-of-Apps root manifest
   (sync-waves bring up CNPG + SeaweedFS first at `-2`, edge + network policies
   at `-1`, and the `RollingSync` ApplicationSet at `0`):
   ```bash
   kubectl apply -f k8s/argocd/prod/root-app.yaml
   ```
3. Wait for `zivo-pg` (`instances: 1`), `zivo-pg-pooler-rw`, `seaweedfs`,
   `zivo-app` (`2/2`), `zivo-worker-io`, `zivo-worker-cpu`, and `zivo-scheduler`.

## 5. Data Migration & Zero-Downtime Cutover

1. Run a fresh PostgreSQL backup before cutover:
   ```bash
   pg_dump "$ZIVO_DATABASE_URL" --format=custom --file=/tmp/zivo-pre-k3s.dump
   ```
2. Restore the PostgreSQL dump into `zivo-pg` inside k3s and upload any
   existing `/data` artifacts (audiobooks, backups, Pi sessions) to SeaweedFS
   bucket `zivo-app` using `aws --endpoint-url ... s3 cp`.
3. Verify k3s health **before** switching DNS:
   - `curl -fsS --resolve zivo.fyi:443:<NEW_VPS_IP> https://zivo.fyi/api/ready`
   - Confirm `zivo-worker-io`, `zivo-worker-cpu`, `zivo-scheduler` return `200`
     on `:9101/livez`, `:9101/readyz`, and `:9101/metrics`.
4. Take a final short delta dump/restore right at cutover, then lower DNS TTL
   earlier and point `zivo.fyi` (and `www.zivo.fyi`) to the k3s VPS IP.
5. Keep the old Docker Compose stack intact (read-only/stopped) during burn-in
   for instant DNS rollback.

## 6. Ongoing Zero-Downtime Deploys & Rollbacks

- **Normal deploy:** tag `k3s-v*` (or run `k3s-release.yml`). ArgoCD rolls out:
  1. Stage `app`: `zivo-app` surges 1 new pod → waits for `/api/ready` (`200`) →
     `preStop` sleeps `5s` → sends `SIGTERM` → `/api/ready` flips to `503` →
     in-flight requests drain cleanly (up to `50s`) → exits `0`.
  2. Stage `workers`: `zivo-worker-io`, `zivo-worker-cpu`, and `zivo-scheduler`
     roll with `SIGTERM` drain + lease-based recovery if grace elapses.
- **Instant rollback:** revert the tag commit on `main` (ArgoCD auto-syncs) or
  run `kubectl rollout undo deployment/zivo-app -n zivo`.
- **Database migrations:** always keep schema changes **expand-and-contract**
  (additive first, remove old columns/constraints only in a later release).

## 7. DR Restore Drill (verify monthly)

Test restoring `zivo-pg-backup-store` from the off-VPS R2/S3 bucket into a
scratch `Cluster` (`zivo-pg-restore-test`) in a separate namespace and verify
row counts + `SELECT count(*) FROM public.eta_jobs`.

## 8. Expanding to Multi-Node HA Later

1. Join 2 more k3s server/agent nodes.
2. Change `spec.instances: 1` → `3` in `k8s/platform/cnpg/cluster.yaml`.
3. Migrate SeaweedFS to clustered mode or external Cloudflare R2 / S3 (just
   change `ZIVO_S3_ENDPOINT_URL`, with zero app code changes).
4. Scale `zivo-worker-cpu` / `zivo-worker-io` replicas horizontally.
