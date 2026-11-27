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

> **Cost note (November 2026):** the add-on still runs Container Insights in
> *enhanced observability* mode (~$130/month, untagged). A switch to standard
> mode with Application Signals fully off is proposed in
> [aws-cost-reductions.md](aws-cost-reductions.md#cloudwatch).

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
