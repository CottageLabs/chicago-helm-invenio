# Monitoring and alerting

This document covers the CloudWatch-based monitoring and alerting set up for
the `chicago-invenio` EKS cluster.

## Background

On 2026-08-25, a worker node's kubelet stopped responding while the
underlying EC2 instance continued to report healthy to AWS (all EC2 status
checks passed). Because AWS's own health checks never saw a problem, nothing
auto-remediated it, and the outage (RabbitMQ down, two of three OpenSearch
masters gone) went unnoticed until someone happened to run `kubectl get
pods`. This setup closes that gap: it alerts on the *Kubernetes-level*
signals (node conditions, pod restarts) that AWS's own infrastructure
monitoring doesn't cover.

See also [`../charts/invenio/values-uchicago.yaml`](../../values-uchicago.yaml)
`opensearch.antiAffinity: "hard"`, added at the same time to stop OpenSearch
master pods from being able to land on the same node in the first place.

---

## Container Insights (metrics + log collection)

Installed via the `amazon-cloudwatch-observability` EKS add-on, which
deploys the CloudWatch agent and Fluent Bit as DaemonSets (one pod per
node) and publishes metrics to the `ContainerInsights` CloudWatch namespace.

### 1. Associate an OIDC provider

Required for IAM Roles for Service Accounts (IRSA). Safe to run even if
already associated.

```bash
AWS_PROFILE=<your-profile> eksctl utils associate-iam-oidc-provider \
  --config-file=cluster.yaml --approve
```

### 2. Create the IAM role for the agent

Declared in `cluster.yaml` under `iam.serviceAccounts` (`roleOnly: true` —
this creates only the IAM role, not a Kubernetes ServiceAccount, so the
add-on can create its own ServiceAccount without a naming conflict):

```yaml
iam:
  withOIDC: true
  serviceAccounts:
    - metadata:
        name: cloudwatch-agent
        namespace: amazon-cloudwatch
      attachPolicyARNs:
        - "arn:aws:iam::aws:policy/CloudWatchAgentServerPolicy"
      roleName: chicago-invenio-cloudwatch-agent-role
      roleOnly: true
```

Apply it:

```bash
AWS_PROFILE=<your-profile> eksctl create iamserviceaccount \
  --config-file=cluster.yaml --approve
```

### 3. Install the add-on

This is installed imperatively rather than declared in `cluster.yaml`'s
`addons:` list, so the account ID doesn't end up hardcoded in a committed
file — `AWS_ACCOUNT` is resolved at run time instead.

```bash
AWS_ACCOUNT=$(AWS_PROFILE=<your-profile> aws sts get-caller-identity --query Account --output text)

AWS_PROFILE=<your-profile> aws eks create-addon \
  --addon-name amazon-cloudwatch-observability \
  --cluster-name chicago-invenio \
  --service-account-role-arn arn:aws:iam::${AWS_ACCOUNT}:role/chicago-invenio-cloudwatch-agent-role \
  --region us-east-2
```

Wait for it to become `ACTIVE`:

```bash
AWS_PROFILE=<your-profile> aws eks describe-addon \
  --cluster-name chicago-invenio \
  --addon-name amazon-cloudwatch-observability \
  --region us-east-2 \
  --query "addon.status"
```

### 4. Verify

```bash
kubectl get pods -n amazon-cloudwatch
```

Expect one `cloudwatch-agent-*` and one `fluent-bit-*` pod per node, plus
the `amazon-cloudwatch-observability-controller-manager` pod.

Logs land in CloudWatch Logs under
`/aws/containerinsights/chicago-invenio/{application,dataplane,host}`.
Metrics land in the `ContainerInsights` namespace — see the [full metric
reference](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/Container-Insights-metrics-EKS.html)
for what's available beyond the two alarms below.

### Application Signals is disabled

> **Cost note (November 2026):** until 27 November the add-on ran Container Insights in
> *enhanced observability* mode (~$130/month, untagged); it's now off. Standard mode would
> cost more here (~$285). The proposal in
> [aws-cost-reductions.md](aws-cost-reductions.md#cloudwatch) is to turn
> Container Insights metrics and Application Signals off, keep log collection,
> and replace the two alarms below with an Auto Scaling group alarm and a
> container-starts metric filter (~$10/month).

By default the add-on also enables CloudWatch Application Signals (APM). It
does this by annotating Deployments so that OpenTelemetry is injected into
every Python process (an init container plus a `PYTHONPATH` sitecustomize).
**That is incompatible with our uwsgi setup.** OpenTelemetry starts background
threads in the uwsgi *master*. When the master forks a worker (at startup,
and again whenever one is recycled on `max-requests`/`reload-on-rss`) while one
of those threads holds a lock, the worker inherits the lock but not the thread
that would release it, so it hangs forever in `futex_wait` before loading the
app. Pods gradually lost all their workers. In Nov 2026 two web pods had sat
unready for 2 and 15 days, with `uWSGI listen queue ... full` logged every
second. OpenTelemetry also loaded into every `uwsgi_curl` probe, which cost
about 300m CPU per pod. Turning it off cut web CPU from ~98% to ~14% of
requests.

It is switched off in two places (Nov 2026, Helm rev 52):

- the add-on config, so it no longer auto-annotates anything:

  ```bash
  AWS_PROFILE=<your-profile> aws eks update-addon \
    --cluster-name chicago-invenio \
    --addon-name amazon-cloudwatch-observability \
    --region us-east-2 \
    --configuration-values '{"manager":{"applicationSignals":{"autoMonitor":{"monitorAllServices":false}}}}'
  ```

  **Re-apply this if the add-on is ever recreated**, because `create-addon` above
  doesn't set it.
- `web.podAnnotations` in `values-uchicago.yaml` sets the
  `instrumentation.opentelemetry.io/inject-*` annotations to `"false"`. These
  override the `"true"` values the add-on had already written.

To check that a web pod is clean: its only init container is `copy-web-assets`,
and `ls /proc/1/task | wc -l` in the `web` container prints 1 (it was 12).

**APM comes from Sentry instead.** Sentry initialises inside each worker after
the fork (`lazy-apps = true`), so it doesn't have this problem. Performance
tracing is turned on by `INVENIO_LOGGING_SENTRY_INIT_KWARGS` in
`values-uchicago.yaml` `invenio.extraConfig`. Getting AWS APM back would mean
initialising OpenTelemetry per worker after the fork (e.g. a uwsgi `postfork`
hook in a custom image), not auto-injection.

---

## Alerting

> **Changed 27 November 2026:** Container Insights metrics are now **off**
> (cost: ~$135/month in enhanced mode, ~$285 in standard). The add-on keeps only
> log collection (Fluent Bit). Alarms 2 and 3 below were **deleted** and replaced:
>
> | Alarm | Signal | Fires when |
> |---|---|---|
> | `chicago-invenio-nodes-in-service` | `AWS/AutoScaling` `GroupInServiceInstances` for the node group's ASG (free group metrics) | Fewer than 3 nodes in service for 5 minutes |
> | `chicago-invenio-container-starts` | Metric filter on the application logs → `ChicagoInvenio/ContainerStarts` | More than 12 web/worker starts in 15 minutes (crash loop; normal autoscaling peaks at ~6) |
> | `chicago-invenio-efs-burst-credits-low` | Unchanged (section 4) | |
> | `chicago-invenio-alb-healthy-targets` | `AWS/ApplicationELB` `HealthyHostCount` (section 5) | Fewer than 4 healthy web pods for 5 minutes |
> | `chicago-invenio-alb-5xx-rate` | Target + ALB 5xx as % of requests (section 5) | Above 5% in two consecutive 5-minute windows |
> | `chicago-invenio-alb-latency-p95` | `TargetResponseTime` p95 (section 5) | Above 5 s for 15 minutes |
>
> Commands and reasoning: [aws-cost-reductions.md](aws-cost-reductions.md#cloudwatch).
> A node that's running but NotReady, or web pods stuck Pending, now shows up
> indirectly through `chicago-invenio-alb-healthy-targets` (healthy web pods
> below the HPA minimum). Pending pods for other workloads (OpenSearch, workers)
> aren't covered. The sections below are kept for history and for rollback.

### 1. SNS topic

```bash
AWS_PROFILE=<your-profile> aws sns create-topic \
  --name chicago-invenio-alerts --region us-east-2
```

Subscribe a recipient (each new subscriber must confirm via a link AWS
emails them before they'll receive anything):

```bash
AWS_PROFILE=<your-profile> aws sns subscribe \
  --topic-arn arn:aws:sns:us-east-2:${AWS_ACCOUNT}:chicago-invenio-alerts \
  --protocol email \
  --notification-endpoint sysadmin+chicago@cottagelabs.com \
  --region us-east-2
```

### 2. Node failure alarm

Fires when any node has a failed condition (`NotReady`, `Unreachable`,
etc. — the same signal that would have caught 2026-08-25 immediately
instead of it going unnoticed).

```bash
AWS_PROFILE=<your-profile> aws cloudwatch put-metric-alarm \
  --alarm-name "chicago-invenio-node-failure" \
  --alarm-description "One or more EKS worker nodes in chicago-invenio have a failed condition (e.g. NotReady/Unreachable)" \
  --namespace ContainerInsights \
  --metric-name cluster_failed_node_count \
  --dimensions Name=ClusterName,Value=chicago-invenio \
  --statistic Maximum \
  --period 300 \
  --evaluation-periods 1 \
  --threshold 1 \
  --comparison-operator GreaterThanOrEqualToThreshold \
  --treat-missing-data notBreaching \
  --alarm-actions arn:aws:sns:us-east-2:${AWS_ACCOUNT}:chicago-invenio-alerts \
  --ok-actions arn:aws:sns:us-east-2:${AWS_ACCOUNT}:chicago-invenio-alerts \
  --region us-east-2
```

### 3. Pod crash-loop alarm

`pod_number_of_container_restarts` is reported per pod *name*, which
churns on every redeploy, and is a cumulative counter that never resets —
so a plain threshold alarm on it would either miss pods entirely after a
redeploy or get stuck permanently in ALARM after one crash-loop episode.
Instead this uses a Metrics Insights query to aggregate restarts by
namespace, wrapped in `RATE()` so it alarms on *new* restarts happening
now, not the lifetime total:

```bash
cat > /tmp/pod-restart-metrics.json <<'EOF'
[
  {
    "Id": "q1",
    "Expression": "SELECT SUM(pod_number_of_container_restarts) FROM SCHEMA(\"ContainerInsights\", ClusterName,Namespace) WHERE ClusterName = 'chicago-invenio' AND Namespace = 'invenio'",
    "Period": 300,
    "ReturnData": false
  },
  {
    "Id": "e1",
    "Expression": "RATE(q1)",
    "Label": "invenio namespace pod restart rate",
    "Period": 300,
    "ReturnData": true
  }
]
EOF

AWS_PROFILE=<your-profile> aws cloudwatch put-metric-alarm \
  --alarm-name "chicago-invenio-pod-crashlooping" \
  --alarm-description "Pods in the invenio namespace are restarting repeatedly (proxy for CrashLoopBackOff)" \
  --metrics file:///tmp/pod-restart-metrics.json \
  --evaluation-periods 2 \
  --datapoints-to-alarm 2 \
  --threshold 0 \
  --comparison-operator GreaterThanThreshold \
  --treat-missing-data notBreaching \
  --alarm-actions arn:aws:sns:us-east-2:${AWS_ACCOUNT}:chicago-invenio-alerts \
  --ok-actions arn:aws:sns:us-east-2:${AWS_ACCOUNT}:chicago-invenio-alerts \
  --region us-east-2
```

**Tuning note:** the threshold (any restart activity sustained across two
5-minute periods) is a first guess, not validated against real traffic. A
normal rolling deploy causes a brief one-off restart per pod too, which
could trip this if timed unluckily. If it's noisy in practice, raise
`--threshold` or `--datapoints-to-alarm`, or add more evaluation periods.

### 4. EFS burst credits alarm

The EFS filesystem uses Bursting throughput, whose baseline scales with the
data in the Standard storage class. Since most files are moved to Infrequent
Access (see [aws-cost-reductions.md](aws-cost-reductions.md#efs-infrequent-access-tiering)),
the baseline is low, so this alarm fires if throughput demand starts
drawing down the burst credits (normally full at 2.1 TiB). If it fires,
look at the `MeteredIOBytes` and `BurstCreditBalance` metrics, and consider
switching to Elastic throughput.

```bash
AWS_PROFILE=<your-profile> aws cloudwatch put-metric-alarm \
  --alarm-name "chicago-invenio-efs-burst-credits-low" \
  --alarm-description "EFS fs-0e8f6bacbcc4515bf burst credits below 1 TiB: throughput demand is exceeding the baseline (which scales with data in EFS Standard). See docs/setup/aws-cost-reductions.md" \
  --namespace AWS/EFS \
  --metric-name BurstCreditBalance \
  --dimensions Name=FileSystemId,Value=fs-0e8f6bacbcc4515bf \
  --statistic Minimum \
  --period 3600 \
  --evaluation-periods 1 \
  --threshold 1099511627776 \
  --comparison-operator LessThanThreshold \
  --treat-missing-data notBreaching \
  --alarm-actions arn:aws:sns:us-east-2:${AWS_ACCOUNT}:chicago-invenio-alerts \
  --ok-actions arn:aws:sns:us-east-2:${AWS_ACCOUNT}:chicago-invenio-alerts \
  --tags Key=project,Value=chicago-invenio \
  --region us-east-2
```

The threshold is 1 TiB in bytes.

### 5. ALB health alarms

Added 27 November 2026. ALB metrics are free; each alarm costs ~$0.10/month
(the 5xx alarm uses three metrics, ~$0.30). Thresholds come from 14 days of
data (13–27 Nov 2026):

| Signal | Baseline | Alarm |
|---|---|---|
| Healthy web pods (`HealthyHostCount`, 1-min minimum) | 4–6; below 4 only three times, for 1 minute each, deploys included | < 4 for 5 consecutive minutes |
| 5xx as % of requests (target + ALB), 5-min windows with ≥100 requests | median 0%, p99 0.9%, max 2.65% | > 5% in 2 consecutive windows |
| p95 `TargetResponseTime` (time to the web pods' first response byte), 5-min | median 0.8 s, p99 2.1 s; short spikes to 10–28 s around 03:40 UTC on some nights | > 5 s for 3 consecutive windows (never happened in the 14 days) |

`chicago-invenio-alb-healthy-targets` is the best single "is the site
serving" signal. It also catches web pods that can't be scheduled or keep
failing health checks, which Container Insights used to report.

```bash
export AWS_PROFILE=<your-profile> AWS_DEFAULT_REGION=us-east-2
TOPIC=arn:aws:sns:us-east-2:${AWS_ACCOUNT}:chicago-invenio-alerts
LB=app/k8s-invenio-invenio-045be042be/81d27c95610e7615
TG=targetgroup/k8s-invenio-inveniow-2be01e66e0/e4e8e00f5cd633e0   # changes if the Ingress is recreated

aws cloudwatch put-metric-alarm --alarm-name chicago-invenio-alb-healthy-targets \
  --namespace AWS/ApplicationELB --metric-name HealthyHostCount \
  --dimensions Name=LoadBalancer,Value=$LB Name=TargetGroup,Value=$TG \
  --statistic Minimum --period 60 --evaluation-periods 5 --datapoints-to-alarm 5 \
  --threshold 4 --comparison-operator LessThanThreshold --treat-missing-data breaching \
  --alarm-actions $TOPIC --ok-actions $TOPIC --tags Key=project,Value=chicago-invenio

# 5xx rate: metric math over RequestCount, HTTPCode_Target_5XX_Count, HTTPCode_ELB_5XX_Count
#   rate = IF(req >= 100, 100 * (FILL(t5, 0) + FILL(e5, 0)) / req, 0)
aws cloudwatch put-metric-alarm --alarm-name chicago-invenio-alb-5xx-rate --metrics '[
  {"Id":"req","ReturnData":false,"MetricStat":{"Metric":{"Namespace":"AWS/ApplicationELB","MetricName":"RequestCount","Dimensions":[{"Name":"LoadBalancer","Value":"'$LB'"}]},"Period":300,"Stat":"Sum"}},
  {"Id":"t5","ReturnData":false,"MetricStat":{"Metric":{"Namespace":"AWS/ApplicationELB","MetricName":"HTTPCode_Target_5XX_Count","Dimensions":[{"Name":"LoadBalancer","Value":"'$LB'"}]},"Period":300,"Stat":"Sum"}},
  {"Id":"e5","ReturnData":false,"MetricStat":{"Metric":{"Namespace":"AWS/ApplicationELB","MetricName":"HTTPCode_ELB_5XX_Count","Dimensions":[{"Name":"LoadBalancer","Value":"'$LB'"}]},"Period":300,"Stat":"Sum"}},
  {"Id":"rate","ReturnData":true,"Label":"5xx % of requests","Expression":"IF(req >= 100, 100 * (FILL(t5, 0) + FILL(e5, 0)) / req, 0)"}]' \
  --evaluation-periods 2 --datapoints-to-alarm 2 --threshold 5 --comparison-operator GreaterThanThreshold \
  --treat-missing-data notBreaching --alarm-actions $TOPIC --ok-actions $TOPIC --tags Key=project,Value=chicago-invenio

aws cloudwatch put-metric-alarm --alarm-name chicago-invenio-alb-latency-p95 \
  --namespace AWS/ApplicationELB --metric-name TargetResponseTime --dimensions Name=LoadBalancer,Value=$LB \
  --extended-statistic p95 --period 300 --evaluation-periods 3 --datapoints-to-alarm 3 \
  --threshold 5 --comparison-operator GreaterThanThreshold --treat-missing-data notBreaching \
  --alarm-actions $TOPIC --ok-actions $TOPIC --tags Key=project,Value=chicago-invenio
```

If the HPA minimum changes, change the healthy-targets threshold to match.

### 6. Cluster health metrics (proposed, December 2026)

**Status: proposal, not applied.** Steps 6.1–6.5 change the cluster and the
AWS account. Run them only once approved.

#### Why

On 1 December 2026 node `ip-192-168-85-134` ran out of memory. It had three
web pods, each allowed 6 GiB, on a 16 GB node. Its kubelet stopped
reporting at 16:13 UTC, after ~15 minutes at 99% CPU. The EC2 instance stayed
`running` and passed its status checks, so `chicago-invenio-nodes-in-service`
stayed `OK`. Only `chicago-invenio-alb-healthy-targets` fired, which reports
the effect (3 web pods) but not the cause. Turning Container Insights off on
27 November had removed the three signals that would have shown the cause:
node memory, nodes `NotReady` and pods `Pending`. We also had no history of
web pod memory.

#### Design

There's no Prometheus server and no Container Insights. The CloudWatch
agent from the existing add-on runs as **one** pod. It reads a handful of
metrics in Prometheus format and publishes them as CloudWatch metrics
(embedded metric format):

| Source | Metric | CloudWatch metric (namespace `ChicagoInvenio/Cluster`) |
|---|---|---|
| kubelet `/metrics/resource`, every node, via the API server proxy (the agent's role already allows `nodes/proxy`) | `node_memory_working_set_bytes` | One metric, `ClusterName`. The alarm uses `Maximum`, i.e. the fullest node |
| same | `container_memory_working_set_bytes`, namespace `invenio` | One metric per container name (`web`, `worker`, `opensearch`). `Maximum` = the largest pod |
| kube-state-metrics (new, ~32 MiB, only nodes and pods, two metrics allowlisted) | `kube_node_status_condition{condition="Ready",status="true"}`: 1 per Ready node, 0 per NotReady node | One metric. `Minimum` < 1 means a node is NotReady |
| same | `kube_pod_status_phase{namespace="invenio",phase="Pending"}`: 1 per Pending pod | One metric. `Maximum` ≥ 1 means a pod is Pending |

Dropping the pod and node names from the CloudWatch dimensions keeps the
metric count fixed as pods and nodes come and go. That churn is what made
standard Container Insights expensive here. The full series, with pod and
node names, still go to the log group, so Logs Insights can answer "which
pod?" afterwards.

Config files:

- [`cloudwatch/cluster-health-agent.json`](cloudwatch/cluster-health-agent.json): agent config
- [`cloudwatch/cluster-health-prometheus.json`](cloudwatch/cluster-health-prometheus.json): what to scrape; everything else is dropped at scrape time
- [`cloudwatch/kube-state-metrics-values.yaml`](cloudwatch/kube-state-metrics-values.yaml)

#### Cost

| Item | Per month |
|---|---|
| 6 metrics (node condition, pod phase, node memory, 3 container memory) × $0.30 | $1.80 |
| 4 alarms × $0.10 | $0.40 |
| Log ingestion: ~35 series/minute × ~400 bytes ≈ 0.6 GB × $0.50 | ~$0.30 |
| Log storage at 7 days' retention | < $0.05 |
| **Total** | **~$2.50** |

In-cluster: the agent (one pod, 200 MiB limit) and kube-state-metrics
(128 MiB limit).

#### Things to check while applying

These are assumptions this design rests on that haven't been tested here:

1. The add-on (v6.5.0) accepts `agent.config` and `agent.prometheus.config`.
   Its configuration schema has both, and v8.0.1's schema keeps them, so a
   later add-on upgrade shouldn't drop them. Before applying, also confirm
   that the operator mounts the Prometheus config at the
   `prometheus_config_path` in the agent config
   (`/etc/prometheusconfig/prometheus.yaml`): look at the agent pod's volume
   mounts.
2. The agent adds a `ClusterName` label from `cluster_name`, which the metric
   declarations use as a dimension. If it doesn't, no metrics appear
   (the log group still fills). Change the dimension to `job` in that case.
3. The agent uses the node role (`CloudWatchAgentServerPolicy` is attached,
   and the launch template's metadata hop limit is 2), as Fluent Bit does.

#### 6.1 Install kube-state-metrics

```bash
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm repo update
helm search repo prometheus-community/kube-state-metrics   # note the version; pin it below

helm install kube-state-metrics prometheus-community/kube-state-metrics \
  --kube-context chicago-invenio --namespace kube-system \
  --version <version> \
  --values docs/setup/cloudwatch/kube-state-metrics-values.yaml

kubectl -n kube-system run ksm-check --rm -it --restart=Never --image=curlimages/curl -- \
  -s kube-state-metrics.kube-system.svc:8080/metrics | grep -E '^kube_(node_status_condition|pod_status_phase)' | head
```

#### 6.2 Create the log group with retention

```bash
export AWS_PROFILE=<your-profile> AWS_DEFAULT_REGION=us-east-2
aws logs create-log-group --log-group-name /aws/containerinsights/chicago-invenio/prometheus \
  --tags project=chicago-invenio
aws logs put-retention-policy --log-group-name /aws/containerinsights/chicago-invenio/prometheus \
  --retention-in-days 7
```

#### 6.3 Turn the agent on with the new config

This replaces `"agent":{"mode":"deployment","replicas":0}` and keeps the
rest of the current configuration (Container Insights and Application Signals
off):

```bash
CURRENT=$(aws eks describe-addon --cluster-name chicago-invenio \
  --addon-name amazon-cloudwatch-observability --output json | jq -r '.addon.configurationValues')
echo "$CURRENT" > /tmp/cwo-config-before.json     # for rollback

NEW=$(jq -c \
  --slurpfile agent docs/setup/cloudwatch/cluster-health-agent.json \
  --slurpfile prom  docs/setup/cloudwatch/cluster-health-prometheus.json \
  '.agent = {mode: "deployment", replicas: 1,
             config: $agent[0],
             prometheus: {config: $prom[0]},
             resources: {requests: {cpu: "50m", memory: "128Mi"}, limits: {memory: "200Mi"}}}' \
  <<< "$CURRENT")

aws eks update-addon --cluster-name chicago-invenio \
  --addon-name amazon-cloudwatch-observability \
  --configuration-values "$NEW" --resolve-conflicts OVERWRITE

aws eks describe-addon --cluster-name chicago-invenio --addon-name amazon-cloudwatch-observability \
  --output json | jq '.addon | {status, configurationValues}'
kubectl -n amazon-cloudwatch get pods -l app.kubernetes.io/name=cloudwatch-agent -w
```

Check after a few minutes:

```bash
kubectl -n amazon-cloudwatch logs deploy/cloudwatch-agent --tail=50 | grep -iE 'error|prometheus'
aws logs tail /aws/containerinsights/chicago-invenio/prometheus --since 5m | head -5
aws cloudwatch list-metrics --namespace ChicagoInvenio/Cluster --output json \
  | jq -r '.Metrics[] | [.MetricName, (.Dimensions | map("\(.Name)=\(.Value)") | join(","))] | @tsv'
```

Expect 6 metrics. kube-state-metrics publishes a `Pending` series for every
pod (value 0 unless it's Pending), so `kube_pod_status_phase` appears straight
away. If a metric is missing but its series are in the log group, check the
metric declaration (and the `ClusterName` point above).

#### 6.4 Alarms

Thresholds below are starting points. Recheck them after a week of data.

| Alarm | Metric, statistic | Fires when |
|---|---|---|
| `chicago-invenio-node-not-ready` | `kube_node_status_condition`, Minimum | < 1 for 3 consecutive minutes. Missing data is **breaching**, so it also fires if the agent stops |
| `chicago-invenio-pods-pending` | `kube_pod_status_phase`, Maximum | ≥ 1 for 10 consecutive minutes (a rollout's pods are Pending for seconds) |
| `chicago-invenio-node-memory-high` | `node_memory_working_set_bytes`, Maximum | > 13.5 GiB (of 15.4 GiB) for 5 minutes |
| `chicago-invenio-web-memory-high` | `container_memory_working_set_bytes` `container=web`, Maximum | > 5.5 GiB (limit 6 GiB) for 5 minutes. **Change it if the web memory limit or the uwsgi RSS limits change** |

```bash
TOPIC=arn:aws:sns:us-east-2:${AWS_ACCOUNT}:chicago-invenio-alerts
NS=ChicagoInvenio/Cluster
CL="Name=ClusterName,Value=chicago-invenio"
common=(--period 60 --alarm-actions $TOPIC --ok-actions $TOPIC --tags Key=project,Value=chicago-invenio)

aws cloudwatch put-metric-alarm --alarm-name chicago-invenio-node-not-ready \
  --namespace $NS --metric-name kube_node_status_condition --dimensions $CL \
  --statistic Minimum --evaluation-periods 3 --datapoints-to-alarm 3 \
  --threshold 1 --comparison-operator LessThanThreshold --treat-missing-data breaching "${common[@]}"

aws cloudwatch put-metric-alarm --alarm-name chicago-invenio-pods-pending \
  --namespace $NS --metric-name kube_pod_status_phase --dimensions $CL \
  --statistic Maximum --evaluation-periods 10 --datapoints-to-alarm 10 \
  --threshold 1 --comparison-operator GreaterThanOrEqualToThreshold --treat-missing-data notBreaching "${common[@]}"

aws cloudwatch put-metric-alarm --alarm-name chicago-invenio-node-memory-high \
  --namespace $NS --metric-name node_memory_working_set_bytes --dimensions $CL \
  --statistic Maximum --evaluation-periods 5 --datapoints-to-alarm 5 \
  --threshold 14495514624 --comparison-operator GreaterThanThreshold --treat-missing-data notBreaching "${common[@]}"

aws cloudwatch put-metric-alarm --alarm-name chicago-invenio-web-memory-high \
  --namespace $NS --metric-name container_memory_working_set_bytes --dimensions $CL Name=container,Value=web \
  --statistic Maximum --evaluation-periods 5 --datapoints-to-alarm 5 \
  --threshold 5905580032 --comparison-operator GreaterThanThreshold --treat-missing-data notBreaching "${common[@]}"
```

(13.5 GiB = 14495514624 bytes; 5.5 GiB = 5905580032 bytes.)

#### 6.5 Afterwards

- Add the four alarms to the "Changed 27 November" table at the top of
  [Alerting](#alerting), and to the [cost doc](aws-cost-reductions.md#cloudwatch).
- To see which pod or node triggered an alarm, query the log group:

  ```
  fields @timestamp, pod, container, container_memory_working_set_bytes
  | filter job = "kubelet-resource" and container = "web"
  | sort container_memory_working_set_bytes desc | limit 20
  ```

#### Rollback

```bash
aws eks update-addon --cluster-name chicago-invenio --addon-name amazon-cloudwatch-observability \
  --configuration-values "$(cat /tmp/cwo-config-before.json)" --resolve-conflicts OVERWRITE
helm uninstall kube-state-metrics --kube-context chicago-invenio -n kube-system
aws cloudwatch delete-alarms --alarm-names chicago-invenio-node-not-ready chicago-invenio-pods-pending \
  chicago-invenio-node-memory-high chicago-invenio-web-memory-high
```

The custom metrics stop costing anything once nothing is published to them.

### Verify

```bash
AWS_PROFILE=<your-profile> aws cloudwatch describe-alarms \
  --alarm-names chicago-invenio-node-failure chicago-invenio-pod-crashlooping chicago-invenio-efs-burst-credits-low \
  --region us-east-2 \
  --query "MetricAlarms[].[AlarmName,StateValue]" --output text
```

New alarms start in `INSUFFICIENT_DATA` until the first metric datapoint
arrives (a few minutes), then settle into `OK`.

---

## Known gaps / follow-ups not yet implemented

- **RabbitMQ has no anti-affinity fix** — it runs as a single replica, so
  no node-spread setting protects it; any node it lands on failing takes
  the broker down entirely. A real fix would mean running a multi-node
  RabbitMQ cluster (quorum queues), which is a bigger architectural change.
- **No automated node remediation** — recovering from a node stuck
  `NotReady`/`Unreachable` while AWS reports it healthy still requires a
  human to notice the alarm, diagnose, and terminate the EC2 instance
  manually so the ASG replaces it. Kubernetes 1.28+'s
  `node.kubernetes.io/out-of-service` taint (or a controller that applies
  it automatically once it confirms via the AWS API that an unresponsive
  node's instance is actually gone) would remove the manual step.
