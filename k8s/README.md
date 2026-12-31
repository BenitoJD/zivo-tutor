# Zivo k3s Deployment Stack

Production-grade k3s setup for Zivo, modeled after `olli`'s GitOps + ETA worker
topology with 2026 upgrades:

- **Shared DRY Helm chart** (`charts/zivo/`) driving 5 Deployments from one
  immutable GHCR image:
  - `zivo-llm-gateway` (`llm_gateway.py`, `replicas: 2`, Service port `8788`,
    `/readyz` + `/healthz` probes, `PodDisruptionBudget minAvailable: 1`):
    OpenAI-compatible key-failover proxy in front of AMR Link. All app/worker
    pods use `ZIVO_LLM_GATEWAY_URL=http://zivo-llm-gateway.zivo.svc.cluster.local:8788/v1`.
  - `zivo-app` (`replicas: 2`, `RollingUpdate maxSurge 1 / maxUnavailable 0`,
    `SIGTERM` graceful drain, DB-free `/api/live`, drain-aware `/api/ready`,
    `PodDisruptionBudget minAvailable: 1`).
  - `zivo-worker-io` (`run_eta_worker_io.py`, high concurrency `16`, light RAM).
  - `zivo-worker-cpu` (`run_eta_worker_cpu.py`, concurrency `1`, `3Gi` memory
    limit, `/dev/shm` `256Mi` for Chromium/ffmpeg).
  - `zivo-scheduler` (`run_eta_scheduler.py`, dedicated pod for `@eta_scheduler`
    tasks + `LISTEN zivo_webhook_outbox` drainer).
- **CloudNativePG (PostgreSQL 18)** (`platform/cnpg/`): `instances: 1` on a
  single VPS (bump to `3` for multi-node HA), built-in `Pooler` CRD
  (PgBouncer), and `barman-cloud.cloudnative-pg.io` plugin archiving WAL + daily
  base backups to an **off-VPS** S3/R2 bucket.
- **SeaweedFS** (`platform/seaweedfs/`): Apache 2.0 S3-compatible object store.
- **Traefik + cert-manager** (`platform/edge/`): Let's Encrypt TLS, security
  headers, `1 GB` upload ceiling, and `600s` SSE read/idle timeouts. The
  `zivo-app` Service also sets Traefik sticky-cookie annotations so in-memory
  realtime listening streams stay on one web pod.
- **NetworkPolicies** (`platform/network-policies/`): default-deny ingress with
  explicit least-privilege allowances.
- **ArgoCD `ApplicationSet`** (`argocd/prod/zivo-appset.yaml`): three-stage
  `RollingSync` (`gateway` first, then `app`, then `worker-io` / `worker-cpu` /
  `scheduler`).

See [docs/k3s_migration_runbook.md](../docs/k3s_migration_runbook.md) for the
full step-by-step bootstrap, cutover, rollback, and DR restore checklist.

## Local validation

```bash
helm lint k8s/charts/zivo -f k8s/environments/prod/common-values.yaml -f k8s/environments/prod/app-values.yaml
helm template zivo-app k8s/charts/zivo -f k8s/environments/prod/common-values.yaml -f k8s/environments/prod/app-values.yaml
helm template zivo-llm-gateway k8s/charts/zivo -f k8s/environments/prod/common-values.yaml -f k8s/environments/prod/llm-gateway-values.yaml
kubectl kustomize k8s/platform/cnpg
kubectl kustomize k8s/platform/seaweedfs
kubectl kustomize k8s/platform/edge
kubectl kustomize k8s/platform/network-policies
```
