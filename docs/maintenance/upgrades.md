# Upgrade procedures

This document covers two independent upgrade concerns:

1. [InvenioRDM application release](#inveniordm-application-release) — deploying a new version of the application or chart
2. [EKS Kubernetes version upgrade](#eks-kubernetes-version-upgrade) — the underlying cluster runtime

---

## InvenioRDM application release

Use this procedure to deploy a new version of the application image, update
chart values, or upgrade the Helm chart itself.

### 1. Build and push the application image

If you are not set up with the gpg password manager, `docker login` may fail with a "credential store error". To work around this, you can disable the credential store for Docker by creating a config file with an empty `credsStore`:

```bash 
mkdir -p ~/.docker
  echo '{"credsStore": ""}' > ~/.docker/config.json
```

then

```bash
AWS_ACCOUNT=$(AWS_PROFILE=<your-profile> aws sts get-caller-identity --query Account --output text)
ECR="${AWS_ACCOUNT}.dkr.ecr.us-east-2.amazonaws.com"

AWS_PROFILE=<your-profile> aws ecr get-login-password --region us-east-2 \
  | docker login --username AWS --password-stdin ${ECR}

cd ../chicago-invenio
TAG=$(git rev-parse HEAD)  # Use the latest commit hash as the image tag
rm Pipfile.lock  # ensure dependencies are up to date
invenio-cli packages lock

docker build -t chicago-invenio:${TAG} .
docker tag chicago-invenio:${TAG} ${ECR}/chicago-invenio:${TAG}
docker push ${ECR}/chicago-invenio:${TAG}
```

Update `values-uchicago.yaml` with the new image tag and commit/push before proceeding.

### 2. Update chart dependencies (if the chart version changed)

```bash
helm dependency update charts/invenio
```

### 3. Check what the upgrade will change

The deployed release can differ from the repo — values committed but not yet
deployed, or changes made in the cluster by hand (e.g. the `web` HPA's
`maxReplicas` was set with `kubectl patch` in September 2026) — so an upgrade
may apply more than the change you're making. Compare a server-side dry run
against the deployed manifest:

```bash
helm -n invenio get manifest invenio > /tmp/deployed.yaml

helm upgrade invenio charts/invenio \
  --namespace invenio \
  --values values-uchicago.yaml \
  --values values-uchicago-private.yaml \
  --dry-run=server \
  | awk '/^MANIFEST:/{m=1; next} /^NOTES:/{m=0} m' > /tmp/new.yaml

diff -u /tmp/deployed.yaml /tmp/new.yaml
```

Use `--dry-run=server`: `Secret/invenio` uses `lookup` to keep its existing
values, and a client-side dry run (or `helm template`) can't see the cluster,
so it shows every app secret regenerating when a real upgrade wouldn't change
them. The Ingress also uses `lookup`: it reads the CloudFront origin header
value from Secret `invenio-origin-verify` (`ingress.originVerify`), and
rendering **fails** without cluster access rather than produce an Ingress
without the header check. See
[aws-cost-reductions.md](../setup/aws-cost-reductions.md#before-blocking-anything-accept-traffic-only-from-cloudfront).

**Check the image tag first.** On 27 November 2026 the deployed release
(revision 54, 20 November) ran image `f1246395…` while `values-uchicago.yaml`
still said `b1f6b065…` (12 October). An upgrade from the repo would have rolled
the app back. If you deploy a new image, commit its tag in the same change.

Any change to the OpenSearch StatefulSet (including its ConfigMap, via the
`configchecksum` annotation) restarts all three OpenSearch nodes one at a
time; see [opensearch.md](opensearch.md#rolling-restarts-and-the-readiness-probe).

### 4. Apply the upgrade

```bash
helm upgrade invenio charts/invenio \
  --namespace invenio \
  --values values-uchicago.yaml \
  --values values-uchicago-private.yaml
```

### 5. Monitor the rollout

```bash
kubectl get all -n invenio
kubectl rollout status deployment/invenio-web -n invenio
kubectl rollout status deployment/invenio-worker -n invenio
kubectl get pods -n invenio
```

If the OpenSearch StatefulSet changed, also wait for it; each node waits for
the cluster to be `green` before the next restarts, so this takes 10–15
minutes:

```bash
kubectl rollout status statefulset/invenio-opensearch-master -n invenio
```

#### Web pod startup time

Each web pod's uwsgi loads the app in all 4 worker processes at once, which
takes 28–36 seconds (measured September 2026) and longer on a busy node. The
web container's startup probe allows about 110 seconds (10 s initial delay +
`failureThreshold` 20 × 5 s period, set in `values-uchicago.yaml`).

History, in case it needs changing again:

- The chart default is `failureThreshold: 3` (~25 s).
- July 2026 (`61d6465`): raised to 5 (~35 s) when `web.uwsgi.processes` went
  from 2 to 4, which made startup slower.
- 25 September 2026 (revision 48): raised to 20. With 5, three of the six new
  pods in the previous rollout were killed mid-startup and restarted
  (`SIGINT/SIGTERM received` followed by a `KeyboardInterrupt` inside
  `create_app` in the previous container's log).

The startup probe only runs until the container first passes, so a longer
window doesn't slow detection of later failures. An app that can't import
exits straight away regardless.

If pods restart during a rollout, compare the `WSGI app 0 ... ready in N
seconds` lines in the web container's log with the probe window:

```bash
kubectl -n invenio logs <pod> -c web --previous | grep 'ready in'
```

### 6. Run a smoke test

```bash
curl -s -o /dev/null -w "%{http_code}" https://knowledge.uchicago.edu
```

Expected: `200`. Don't test `uchicago.cottagelabs.com`: since November 2026 it's
served by a separate CloudFront distribution that returns a `301` redirect
without reaching the app (see
[aws-cloudfront.md](../setup/aws-cloudfront.md)). If the site returns an
error, roll back:

```bash
helm rollback invenio -n invenio
```

---

## Reinstalling from scratch

Use this procedure when you need a clean reinstall (e.g. after a failed initial
deployment) without losing persistent data in RDS or EFS.

> **On production, this procedure destroys the view and download statistics
> unless you snapshot and restore them.** The statistics exist only in
> OpenSearch. Deleting the OpenSearch PVCs removes them, and even if the PVCs
> are kept, the init job runs `invenio index destroy --yes-i-know`, which
> deletes every index, stats included. The snapshot repository registration
> and the `daily-snapshots` policy live in the OpenSearch cluster too, so they
> are lost as well. See [Reinstalling production](#reinstalling-production)
> below.

### What persists across a reinstall

| Resource | Why |
|---|---|
| RDS database | External to the chart; not touched by `helm uninstall` |
| EFS shared volume (`shared-volume` PVC) | `helm.sh/resource-policy: keep` annotation |
| Invenio secret (salts) | `helm.sh/resource-policy: keep` annotation |
| RabbitMQ PVC | Managed by the cluster operator, not the Helm chart |

OpenSearch PVCs are **not** kept and must be deleted manually — see below.

### Procedure

```bash
helm uninstall invenio -n invenio

# Delete OpenSearch PVCs (data is rebuilt by the init job)
kubectl delete pvc \
  invenio-opensearch-master-invenio-opensearch-master-0 \
  invenio-opensearch-master-invenio-opensearch-master-1 \
  invenio-opensearch-master-invenio-opensearch-master-2 \
  -n invenio

helm install invenio charts/invenio \
  --namespace invenio \
  --values values-uchicago.yaml \
  --values values-uchicago-private.yaml
```

> **Note:** The init job (`invenio.init: true`) is idempotent — it handles
> pre-existing DB tables, roles, users, and OpenSearch indices gracefully, so
> there is no need to wipe RDS between reinstalls unless you specifically want
> a clean database.

### Monitoring the init job

```bash
kubectl logs -n invenio -l job-name=invenio-install-init -f
```

The job may restart once if OpenSearch isn't ready when it first runs — this is
expected. Once it completes, set `invenio.init: false` and run `helm upgrade` to
prevent it running again on future upgrades.

### Reinstalling production

Before `helm uninstall`, take a final snapshot of the statistics (the
snapshots themselves are in S3 and survive):

```bash
os() { kubectl -n invenio exec invenio-opensearch-master-0 -c opensearch -- \
  curl -s -H 'Content-Type: application/json' "$@"; }

os -X PUT 'localhost:9200/_snapshot/s3-snapshots/pre-reinstall?wait_for_completion=true' -d '{
  "indices": "chicago-invenio-*",
  "include_global_state": false
}'
os 'localhost:9200/_cat/snapshots/s3-snapshots?v' | grep pre-reinstall   # must be SUCCESS
```

Then follow the procedure above. Once the init job has completed:

1. Register the snapshot repository again
   ([setup step 3.5](../setup/aws-backups.md#35-register-the-snapshot-repository)).
2. Restore the statistics indices from `pre-reinstall`. The init job will
   have created empty stats indices with the same names, so delete those
   first:
   ```bash
   os -X DELETE 'localhost:9200/chicago-invenio-stats-*,chicago-invenio-events-stats-*'
   os -X POST 'localhost:9200/_snapshot/s3-snapshots/pre-reinstall/_restore?wait_for_completion=true' -d '{
     "indices": "chicago-invenio-stats-*,chicago-invenio-events-stats-*",
     "include_global_state": false
   }'
   ```
3. Recreate the `daily-snapshots` policy
   ([setup step 3.6](../setup/aws-backups.md#36-create-the-snapshot-management-policy)).
4. Rebuild the search indices from the database:
   `kubectl -n invenio exec deploy/invenio-web -c web -- invenio rdm rebuild-all-indices`.

`invenio.init` is still `true` in `values-uchicago.yaml`. It only runs on
`helm install` (it's a `post-install` hook), not on upgrades.

---

## EKS Kubernetes version upgrade

EKS requires upgrading one minor version at a time (e.g. 1.32 → 1.33 → 1.34).
Repeat the steps in this section for each version step.

> **Before you start:** check the [EKS Kubernetes versions page](https://docs.aws.amazon.com/eks/latest/userguide/kubernetes-versions.html)
> for any breaking changes or deprecations in the target version.

### 0. Check readiness and take a cluster backup

EKS runs upgrade checks itself. All should be `PASSING`:

```bash
AWS_PROFILE=<your-profile> aws eks list-insights --cluster-name chicago-invenio \
  --region us-east-2 --output json \
  | jq -r '.insights[] | [.kubernetesVersion, .insightStatus.status, .name] | @tsv'
```

They cover deprecated APIs, add-on compatibility, version skew and cluster
health. They don't cover what we installed with Helm (AWS Load Balancer
Controller, cert-manager, external-dns) or the RabbitMQ operators; check
those projects' supported Kubernetes versions.

Then take an on-demand AWS Backup of the cluster (about $2.50 for 14 days, as
of December 2026). It saves every Kubernetes object in every namespace,
including the Secrets that exist only in the cluster (see
[aws-backups.md](../setup/aws-backups.md#kubernetes-objects-and-secrets)), plus
snapshots of the PVCs. If an upgrade goes badly, the objects can be restored
in one step, per namespace or whole, to this cluster or a new one.

```bash
AWS_ACCOUNT=$(AWS_PROFILE=<your-profile> aws sts get-caller-identity --query Account --output text)

AWS_PROFILE=<your-profile> aws backup start-backup-job \
  --region us-east-2 \
  --backup-vault-name chicago-invenio-backup-vault \
  --resource-arn arn:aws:eks:us-east-2:${AWS_ACCOUNT}:cluster/chicago-invenio \
  --iam-role-arn arn:aws:iam::${AWS_ACCOUNT}:role/AWSBackupDefaultServiceRole \
  --lifecycle DeleteAfterDays=14

# Wait until the EKS job and its child EBS/EFS jobs are COMPLETED
AWS_PROFILE=<your-profile> aws backup list-backup-jobs --region us-east-2 \
  --by-created-after $(date -u -d '1 hour ago' +%Y-%m-%dT%H:%M:%SZ) --output json \
  | jq -r '.BackupJobs[] | [.ResourceType, .State, .PercentDone] | @tsv'
```

Notes from the first run (1 December 2026, 1.34 → 1.35):

- The cluster state (6.6 MB), EFS and RabbitMQ volume finished in about a
  minute. The three 20 GB OpenSearch volume snapshots took 26 minutes, as these
  were their first snapshots. Later snapshots are incremental and should be
  faster. Don't start the upgrade until they finish.
- The child job for the `chicago-invenio-import-data` bucket (the
  `import-data-s3` PV) **fails**: the backup role has no S3 permissions and
  the bucket isn't versioned, which AWS Backup requires. That's expected. The
  bucket is deliberately not backed up (see
  [aws-backups.md](../setup/aws-backups.md#what-needs-backing-up)), so leave it
  failing. The rest of the backup is still usable, though AWS Backup may mark
  the cluster backup as partial.
- The OpenSearch volume snapshots are **not** a reliable way to restore
  OpenSearch (see
  [aws-backups.md](../setup/aws-backups.md#why-opensearch-uses-snapshots-rather-than-volume-backups)).
  Restore statistics from the OpenSearch snapshots in S3.
- RDS is outside the cluster and isn't included. The upgrade doesn't touch it.

### 1. Update `cluster.yaml`

Bump the `metadata.version` field in `cluster.yaml` to the target version,
then commit and push so the file stays in sync with the live cluster.

### 2. Upgrade the control plane

```bash
AWS_PROFILE=<your-profile> eksctl upgrade cluster \
  --name chicago-invenio \
  --version <target-version> \
  --approve
```

This took 6 minutes for 1.34 → 1.35 and had no effect on the site. Nodes
can run one minor version behind the control plane until step 3.

### 3. Upgrade the managed node group

```bash
AWS_PROFILE=<your-profile> eksctl upgrade nodegroup \
  --cluster chicago-invenio \
  --name workers \
  --kubernetes-version <target-version>
```

EKS starts new nodes first (one per zone), then drains and removes the old
ones one at a time. It took 21 minutes for 3 nodes in December 2026. Do it at
a quiet time for UChicago users, e.g. 09:00–12:00 UTC (3–6am in Chicago).
Total traffic is flat around the clock because most of it is bots, so pick
the time by human users, not load.

What to expect:

| Component | During the drain |
|---|---|
| Web (6 pods, no PodDisruptionBudget) | A drained node's web pods go at once. Expect 4+ healthy targets, and a few ALB 5xx (29 out of ~4,000 requests, 0.7%, in December 2026) |
| OpenSearch (3 pods, PDB allows 1 down) | Yellow, with up to ~300 unassigned replica shards, while each pod moves; green again within a few minutes |
| RabbitMQ (1 pod) | Down for a minute or two while it moves. Background tasks queued in that window may fail |
| Workers, scheduler | Restart elsewhere |

The us-east-2a node holds two OpenSearch pods and RabbitMQ, whose EBS
volumes can only attach in 2a. The PDB lets one OpenSearch pod go at a time,
so the second waits for the first to be back and the cluster to be green. If
that took longer than the 15-minute drain timeout, the node-group upgrade would
stop with an error (re-run it). In December 2026 it didn't come close.

To watch while it runs:

```bash
kubectl get nodes -w
kubectl -n invenio get pods -o wide -w
kubectl -n invenio exec invenio-opensearch-master-1 -c opensearch -- \
  curl -s localhost:9200/_cluster/health | jq -c '{status, number_of_nodes, unassigned_shards}'
```

`kubectl exec` into an OpenSearch pod hangs while that pod is being moved,
so a loop that runs it can stall for several minutes. For a gap-free view of the
site afterwards, use the ALB metrics in step 5.

### 4. Upgrade EKS addons

Upgrade each add-on after the node group is ready. First compare what's
installed with the default version for the new Kubernetes version:

```bash
export AWS_PROFILE=<your-profile> AWS_DEFAULT_REGION=us-east-2
TARGET=<target-version>
for ADDON in $(aws eks list-addons --cluster-name chicago-invenio --output json | jq -r '.addons[]'); do
  CUR=$(aws eks describe-addon --cluster-name chicago-invenio --addon-name ${ADDON} \
    --output json | jq -r '.addon.addonVersion')
  DEF=$(aws eks describe-addon-versions --addon-name ${ADDON} --kubernetes-version ${TARGET} \
    --output json | jq -r '[.addons[0].addonVersions[] | select(.compatibilities[]?.defaultVersion)][0].addonVersion')
  echo "${ADDON} ${CUR} -> ${DEF}"
done
```

There are nine add-ons (as of December 2026): `amazon-cloudwatch-observability`,
`aws-ebs-csi-driver`, `aws-efs-csi-driver`, `aws-mountpoint-s3-csi-driver`,
`coredns`, `eks-pod-identity-agent`, `kube-proxy`, `metrics-server` and
`vpc-cni`. **`kube-proxy` must** move to the new minor version. The others
only need to support it, which the `EKS add-on version compatibility` insight
in step 0 checks, but it's a good time to bring them up to date.

**Don't take a major version jump as part of a cluster upgrade.** Re-run the
list on the day: defaults change. On 1 December 2026 the 1.35 default for
`aws-efs-csi-driver` was v3.6.0; on 2 December it was v4.0.0. The EFS driver
mounts the uploaded files (`shared-volume`), so its major updates need their
release notes read first and their own maintenance slot. The same applies to
`amazon-cloudwatch-observability` (below).

Update `kube-proxy` first, then the rest. Check the site after each one:
`curl -s -o /dev/null -w "%{http_code}\n" https://knowledge.uchicago.edu/`.
Updating `vpc-cni`, `kube-proxy` and the CSI drivers restarts their
DaemonSet pods one node at a time; in December 2026 none of them affected the
site.

Two add-ons carry our own settings, which must survive the update:

| Add-on | Setting | Where it's documented |
|---|---|---|
| `aws-ebs-csi-driver` | `{"controller":{"extraVolumeTags":{"project":"chicago-invenio"}}}` | `cluster.yaml`, [aws-cost-reductions.md](../setup/aws-cost-reductions.md#costs-the-tag-filter-misses) |
| `amazon-cloudwatch-observability` | Container Insights and Application Signals off, agent `replicas: 0` | [aws-monitoring-and-alerting.md](../setup/aws-monitoring-and-alerting.md) |

Update the add-ons one at a time, passing each one's current settings back
explicitly so a new version can't drop them:

```bash
ADDON=<addon-name>
VERSION=<version from the list above>
CONFIG=$(aws eks describe-addon --cluster-name chicago-invenio --addon-name ${ADDON} \
  --output json | jq -r '.addon.configurationValues // empty')

aws eks update-addon \
  --cluster-name chicago-invenio \
  --addon-name ${ADDON} \
  --addon-version ${VERSION} \
  ${CONFIG:+--configuration-values "${CONFIG}"} \
  --resolve-conflicts OVERWRITE

aws eks describe-addon --cluster-name chicago-invenio --addon-name ${ADDON} \
  --output json | jq '.addon | {status, addonVersion, configurationValues}'
```

Wait for `ACTIVE`, and check that `configurationValues` is unchanged, before
moving to the next. `OVERWRITE` replaces fields changed by hand in the
cluster (e.g. with `kubectl edit`) with the add-on's own values. Our settings
are in `configurationValues`, so they're kept.

**`amazon-cloudwatch-observability`: update it separately, not during a
cluster upgrade.** It jumps major versions (v6.5.0 → v8.0.1 available in
December 2026). Our configuration disables most of it, and with an
incomplete configuration the agent crash-loops (see
[aws-monitoring-and-alerting.md](../setup/aws-monitoring-and-alerting.md)).
Check the new version's configuration schema first
(`aws eks describe-addon-configuration --addon-name amazon-cloudwatch-observability --addon-version <v>`).
After updating it, watch the `amazon-cloudwatch` namespace for restarting pods.

### 5. Verify

```bash
kubectl get nodes -o wide          # all nodes should show the new version
kubectl get pods -A | grep -v Running  # no pods should be stuck
kubectl -n invenio exec invenio-opensearch-master-1 -c opensearch -- \
  curl -s localhost:9200/_cluster/health | jq -c '{status, number_of_nodes}'   # green, 3

export AWS_PROFILE=<your-profile> AWS_DEFAULT_REGION=us-east-2
for A in $(aws eks list-addons --cluster-name chicago-invenio --output json | jq -r '.addons[]'); do
  aws eks describe-addon --cluster-name chicago-invenio --addon-name $A --output json \
    | jq -r '.addon | [.addonName, .addonVersion, .status, (.health.issues | length)] | @tsv'
done
aws eks list-insights --cluster-name chicago-invenio --output json \
  | jq -r '.insights[] | select(.insightStatus.status != "PASSING") | [.kubernetesVersion, .insightStatus.status, .name] | @tsv'
```

How the site fared during the upgrade (2-minute buckets; set the times):

```bash
LB=app/k8s-invenio-invenio-045be042be/81d27c95610e7615
TG=$(aws elbv2 describe-target-groups --output json \
  | jq -r '.TargetGroups[] | select(.TargetGroupName | test("inveniow")) | .TargetGroupArn' | sed 's#.*:##')
q() { aws cloudwatch get-metric-statistics --namespace AWS/ApplicationELB --metric-name $1 \
  --dimensions Name=LoadBalancer,Value=$LB $3 --start-time <start> --end-time <end> \
  --period 120 --statistics $2 --output json \
  | jq -r --arg s $2 '[.Datapoints | sort_by(.Timestamp)[] | "\(.Timestamp | todate | .[11:16])=\(.[$s] | floor)"] | join(" ")'; }
echo "healthy: $(q HealthyHostCount Minimum Name=TargetGroup,Value=$TG)"
echo "elb5xx:  $(q HTTPCode_ELB_5XX_Count Sum)"
echo "requests: $(q RequestCount Sum)"
```

(With AWS CLI v1, `--output json` timestamps are numbers, hence `todate`.)

Finally, commit `cluster.yaml` and add a row to the upgrade record below.

### Upgrade record

| Date | Versions | Notes |
|---|---|---|
| 2 Dec 2026, 10:03–10:36 UTC | 1.34 → 1.35 (control plane `eks.29`, v1.35.9; nodes `1.35.9-20261119`) | Cluster backup taken the day before (step 0), kept to 15 Dec. Control plane 6 min; node group 21 min (10:09–10:30). Healthy web targets never below 4; 29 ELB/target 5xx out of ~4,000 requests; OpenSearch yellow (≤ 299 unassigned shards) for a few minutes per move; no alarms fired. Add-ons updated: `kube-proxy` v1.35.3-eksbuild.69, `coredns` v1.13.2-eksbuild.75, `metrics-server` v0.9.1-eksbuild.2, `eks-pod-identity-agent` v1.4.1-eksbuild.3, `aws-mountpoint-s3-csi-driver` v2.9.2-eksbuild.1, `vpc-cni` v1.22.4-eksbuild.14, `aws-ebs-csi-driver` v1.69.0-eksbuild.1 (tag setting kept). **Held:** `amazon-cloudwatch-observability` v6.5.0 (v8 available) and `aws-efs-csi-driver` v3.0.0 (v4.0.0 became the default that morning). Afterwards, the `Deprecated APIs removed in Kubernetes v1.37` insight turned WARNING: one call to `storage.k8s.io/v1beta1/volumeattributesclasses` by "Kubernetes Java Client" at 15:22 UTC on 1 Dec, i.e. the AWS Backup cluster backup in step 0, not anything we deploy. Recheck before a 1.37 upgrade. |
