# AWS cost reductions

Changes made (or planned) to reduce the AWS bill for the UChicago InvenioRDM
deployment, with the measurements behind each decision so they can be
revisited if usage changes.

When reporting costs for this project, filter Cost Explorer by the
`project=chicago-invenio` tag: the AWS account is shared with another project.
The tag filter misses some costs: see
[Costs the tag filter misses](#costs-the-tag-filter-misses).

## Where the money goes

August 2026, from Cost Explorer (tagged `project=chicago-invenio`):

| Item | Monthly cost | Notes |
|---|---|---|
| EC2 nodes (3× t3.xlarge) | ~$370 | On-demand; no Savings Plan or reserved instances |
| EFS storage | ~$216 | 776 GB, all in Standard at $0.30/GB-month — addressed below |
| Data transfer out (via ALB) | ~$166 | 1.4–2.4 TB/month, June–September; see [CloudFront](#cloudfront) |
| NAT gateway, ALB hours and LCUs | ~$67 | |
| RDS, ElastiCache, EBS, ECR, other | ~$80 | |

### Costs the tag filter misses

Some of this project's costs carry no `project` tag, so the tag filter leaves
them out. Checked 27 November 2026 (Cost Explorer, `project` tag absent):

| Untagged cost | ~Monthly | Why it's untagged |
|---|---|---|
| CloudWatch (us-east-2): Container Insights, logs, alarms | $135–195 | CloudWatch usage isn't allocated by resource tag. See [CloudWatch](#cloudwatch). |
| AWS X-Ray (us-east-2) | $17–34 in Sep–Oct, $0 since 10 Nov | Application Signals traces; stopped by the 9 Nov 2026 monitoring change |
| Public IPv4 addresses (VPC, us-east-2) | ~$15 | 3 node IPs and 3 ALB IPs (the NAT gateway's IP until 27 Nov 2026), at $0.005/hour each. Not taggable for cost allocation. |
| ~~EBS volumes for the OpenSearch and RabbitMQ PVCs~~ | ~$5.50 | **Fixed:** existing volumes tagged 27 Nov 2026; the EBS CSI driver tags new ones since 30 Nov 2026 (below) |
| RDS backup storage beyond the free allowance | ~$2 | Not allocated by tag |
| Route 53 hosted zone `uchicago.cottagelabs.com` | ~$0.60 | Not allocated by tag |

CloudFront (including the redirect distribution), WAF and AWS Backup **are**
tagged. Checked 30 Nov 2026: the Pro plan fee (service "CloudFront Flat-Rate Plans",
usage type `Global-CloudFrontPlan-Pro`) **is** tagged; WAF costs $0 under Pro; WAF
log storage in us-east-1 is negligible (~1 GB after 3 days).

Everything untagged in **us-east-2** is this project's, except the small
`cl-passbolt` S3 bucket. The other project's untagged costs are in EU regions
and in two us-east-1 S3 buckets (`cl-elasticsearch-backups`,
`doaj-misc-backups`). So the full monthly cost is the tag filter plus
untagged us-east-2, plus Route 53:

```bash
AWS_PROFILE=<your-profile> aws ce get-cost-and-usage --time-period Start=2026-11-01,End=2026-12-01 \
  --granularity MONTHLY --metrics UnblendedCost --group-by Type=DIMENSION,Key=SERVICE \
  --filter '{"And":[{"Tags":{"Key":"project","MatchOptions":["ABSENT"]}},
    {"Or":[{"Dimensions":{"Key":"REGION","Values":["us-east-2"]}},
           {"Dimensions":{"Key":"SERVICE","Values":["Amazon Route 53"]}}]}]}'
```

**PVC volume tags (fixed).** Volumes created by the EBS CSI driver for
Kubernetes PersistentVolumeClaims were untagged. The four existing ones
(OpenSearch masters 0–2, RabbitMQ) were tagged by hand on 27 November 2026. On
30 November 2026 the driver itself was set to tag every volume it creates,
through the EBS CSI add-on's `controller.extraVolumeTags`. That avoids
recreating the default `gp3` StorageClass (whose parameters can't be edited)
and covers any future StorageClass too. The add-on had no custom configuration
before, so this only rolled the driver's controller pods. Existing mounted
volumes and the site weren't affected. It's also declared in `cluster.yaml`.

```bash
# Driver-wide tag for new volumes
AWS_PROFILE=<your-profile> aws eks update-addon --region us-east-2 --cluster-name chicago-invenio \
  --addon-name aws-ebs-csi-driver --resolve-conflicts PRESERVE \
  --configuration-values '{"controller":{"extraVolumeTags":{"project":"chicago-invenio"}}}'

# Any existing PVC volumes still missing the tag
AWS_PROFILE=<your-profile> aws ec2 create-tags --region us-east-2 --tags Key=project,Value=chicago-invenio \
  --resources $(AWS_PROFILE=<your-profile> aws ec2 describe-volumes --region us-east-2 \
     --output text --query 'Volumes[?Tags[?Key==`kubernetes.io/created-for/pvc/name`] && !(Tags[?Key==`project`])].VolumeId')
```

Tested with a throwaway 1 GiB claim in a temporary namespace: the new volume
carried `project=chicago-invenio`, and it was deleted with the namespace.

## November 2026 review

The September changes worked, but the bill barely moved, because traffic grew
and monitoring was added at the same time. Monthly totals, including the
[untagged costs](#costs-the-tag-filter-misses):

| | Aug | Sep | Oct | Nov (projected) |
|---|---|---|---|---|
| Tagged `project=chicago-invenio` | $1,010 | $949 | $978 | ~$1,073 |
| CloudWatch (untagged) | $37 | $197 | $185 | ~$135 |
| X-Ray (untagged; stopped 10 Nov) | $0 | $17 | $34 | $9 |
| Public IPv4, PVC volumes, RDS backup, Route 53 (untagged) | $19 | $18 | $21 | ~$22 |
| **Total** | **~$1,066** | **~$1,181** | **~$1,218** | **~$1,239** |

Tagged costs for November are projected from 1–23 Nov; untagged from 1–27 Nov.

| Line | Aug | Nov (projected) | Why |
|---|---|---|---|
| EFS | $216 | ~$74 | IA tiering saved ~$140, a little short of the $45–70 estimate: ~200 GB is still in Standard against the ~75 GB assumed (see [Expected cost](#expected-cost)) |
| ALB | $204 | ~$60 | Data transfer moved to CloudFront |
| CloudFront | $0 | ~$300 | Still pay-as-you-go, and data out grew from 1.8–1.9 TB/month (Aug–Sep) to 3.25 TB (Oct) and ~4.9 TB (Nov). At August's traffic it would be ~$75. |
| CloudWatch | $37 | ~$135 | 95% `CW:ObservationUsage`, i.e. Container Insights enhanced observability, ~$4.30/day |
| AWS Backup | $0 | ~$36 | Planned (EFS and RDS weekly backups) |
| EC2-Other | $53 | ~$80 | Includes t3 unlimited CPU credits (Oct $24) |

The traffic growth is mostly automated, much of it undeclared: see
[investigation/bot-traffic-2026-11.md](../investigation/bot-traffic-2026-11.md).
The Pro plan step below was never carried out: as of 24 November 2026 the
distribution has no web ACL.

## Summary

| Change | Status | Estimated saving |
|---|---|---|
| [EFS Infrequent Access tiering](#efs-infrequent-access-tiering) | Done, 25 Sep 2026 | Measured: $216 → ~$74/month (estimate was $45–70) |
| [Correct visitor IP addresses](#correct-visitor-ip-addresses) | Done, 25 Sep 2026 | None directly; fixes rate limiting and stats, and is needed before CloudFront |
| [CloudFront in front of the ALB](#cloudfront) | Done, 25 Sep 2026 (pay-as-you-go) | ALB: $204 → ~$60/month, but CloudFront ~$300/month at November's traffic |
| [Pro plan and WAF](#moving-to-the-pro-plan-and-adding-a-waf) | Done 27 Nov 2026 (WAF rules in Count) | Confirmed: CloudFront per-GB charges $0 from 28 Nov; $15/month fee, billed as "CloudFront Flat-Rate Plans" and tagged `project=chicago-invenio`. At late-November traffic, pay-as-you-go would have been ~$460/month. | ~$285/month at November's traffic (CloudFront ~$300 → $15) |
| [CloudWatch: Container Insights metrics off (logs kept), replacement alarms, log retention](#cloudwatch) | Done 27 Nov 2026 | Confirmed: $4.50/day → $0.25/day (~$128/month) |
| [Delete the import S3 bucket](#import-bucket) | **Proposed, awaiting decision** | ~$9/month |
| [Remove the unused NAT gateway](#unused-nat-gateway) | Done 27 Nov 2026 | ~$36/month |
| [Tag the PVC volumes](#costs-the-tag-filter-misses) | Done: existing volumes 27 Nov 2026; new volumes via the EBS CSI add-on's `extraVolumeTags` 30 Nov 2026 | None; makes ~$5.50/month visible to the tag filter |
| [Compute Savings Plan](#compute-savings-plan-not-pursued) | Not pursued | ~25–30% of EC2 on-demand spend |

---

## EFS Infrequent Access tiering

### What was done

A lifecycle policy moves files not read for 30 days from EFS Standard
($0.30/GB-month) to EFS Infrequent Access. Files stay in IA when read; they
don't move back to Standard. The command is in
[aws-setup.md, EFS step 5](aws-setup.md#5-move-rarely-read-files-to-infrequent-access).

### Why it's safe: throughput

The filesystem uses **Bursting** throughput. Its baseline throughput is
50 KiB/s per GiB of data **in the Standard storage class only** (reads are
metered at a third of the rate), with a minimum of 1 MiB/s, and burst credits
allow up to 100 MiB/s. Moving most data to IA therefore lowers the baseline:
from about 38 MiB/s with 776 GB in Standard, to about 4 MiB/s if ~75 GB stays
there.

Measured over the 30 days to 25 September 2026 (CloudWatch, `AWS/EFS`):

| Metric | Value |
|---|---|
| Data read | 2.7 TB (~88 GB/day) |
| Data written | 1.9 GB |
| Metered throughput | median 0.25 MiB/s, busiest hour 3.05 MiB/s |
| Burst credit balance | never below the 2.1 TiB maximum |

The site's usage is well under even the reduced baseline, so credits should
stay full. The `chicago-invenio-efs-burst-credits-low` alarm (see
[aws-monitoring-and-alerting.md](aws-monitoring-and-alerting.md#4-efs-burst-credits-alarm))
fires if they drop below 1 TiB.

### Decisions

- **Stay on Bursting throughput rather than Elastic.** Elastic has cheaper IA
  storage ($0.016 vs $0.025/GB-month) but charges $0.03/GB for every read —
  about $80/month at 2.7 TB of reads.
- **Don't move files back to Standard on access**
  (`TransitionToPrimaryStorageClass` is left unset). With it set, a single
  download of a 5 GB file would move it back to Standard for at least 30 days
  (~$1.50) instead of costing a $0.05 IA read.
- **30 days**, the default. Files smaller than 128 KiB, and metadata, always
  stay in Standard.
- **Not the Archive storage class.** It requires Elastic throughput.

### Expected cost

us-east-2 prices from the AWS Pricing API, September 2026, Bursting mode:

| | Price | Before | After (if ~90% of data isn't read for 30 days) |
|---|---|---|---|
| Standard storage | $0.30/GB-month | 776 GB → $216 | ~75 GB → ~$23 |
| IA storage | $0.025/GB-month | — | ~700 GB → ~$18 |
| IA reads | $0.01/GB | — | up to ~$27 (if all reads came from IA) |
| Tiering into IA | $0.01/GB | — | ~$7, once |
| **Total** | | **~$216/month** | **~$45–70/month** |

**Actual (November 2026):** EFS itself costs ~$74/month: Standard ~$61 for ~200 GB
and IA ~$13 for ~530 GB, with no IA read charges. About 200 GB stays in Standard,
against the ~75 GB assumed above. A likely reason, unproven, is that crawlers
re-read files often enough that they never go 30 days unread. EFS backups are
billed separately under AWS Backup (`WarmStorage-ByteHrs-EFS`, ~$36/month).

### Checking progress

Files start moving once they've gone 30 days without being read. To see how
much has moved:

```bash
AWS_PROFILE=<your-profile> aws efs describe-file-systems --region us-east-2 \
  --file-system-id fs-0e8f6bacbcc4515bf \
  --query 'FileSystems[0].SizeInBytes.{Standard:ValueInStandard,IA:ValueInIA}'
```

### Reverting

To move files back to Standard as they're read:

```bash
AWS_PROFILE=<your-profile> aws efs put-lifecycle-configuration --region us-east-2 \
  --file-system-id fs-0e8f6bacbcc4515bf \
  --lifecycle-policies '[{"TransitionToIA":"AFTER_30_DAYS"},{"TransitionToPrimaryStorageClass":"AFTER_1_ACCESS"}]'
```

Or pass `--lifecycle-policies '[]'` to stop tiering (files already in IA stay
there until read with `AFTER_1_ACCESS` set).

---

## Correct visitor IP addresses

Not a saving in itself, but a prerequisite for CloudFront and a bug in its
own right. Fixed 25 September 2026 (Helm revision 47).

**Problem.** Invenio saw the ALB's private IPs (`192.168.20.25`,
`192.168.36.255`, `192.168.64.9`) as every visitor's address, because it only
honours `X-Forwarded-For` when `PROXYFIX_CONFIG` (or the deprecated
`WSGI_PROXIES`) is set, and neither was. Confirmed from the rate limiter's
keys in Redis, which contained the user agent plus an ALB IP.

**Effect, before the fix.**

- *Rate limiting*: anonymous visitors were limited per user agent and ALB
  node, so everyone using the same browser version shared one
  500-requests-a-minute limit per ALB node.
- *Statistics*: invenio-stats identifies visitors by IP address plus user
  agent, so different people using the same browser were merged and unique
  visitor counts were understated. **Expect a step up in unique-visitor
  figures from 25 September 2026**; download and view counts shouldn't change
  much.

**Fix.** In `values-uchicago.yaml`, under `invenio.extraConfig` (rendered into
the `invenio-config` ConfigMap, which web and worker pods load as
environment variables):

```yaml
INVENIO_PROXYFIX_CONFIG: '{"x_for": 1, "x_proto": 0}'
```

Invenio parses `INVENIO_*` variables with `ast.literal_eval`, so this becomes
a dict and `invenio_base.wsgi.wsgi_proxyfix` wraps the app in
`werkzeug.middleware.proxy_fix.ProxyFix(x_for=1, x_proto=0)`. No change to
the application image or `settings.py` is needed. Deployment topology belongs
in the Helm values.

**Why `x_for: 1`.** `x_for` is the number of trusted proxies that append to the
`X-Forwarded-For` header the app receives, and the app uses the entry that
many places from the right.

- The ALB is in `append` mode (`routing.http.xff_header_processing.mode`), so
  it adds the connecting client's IP to whatever the client sent.
- nginx's `uwsgi_param X-Forwarded-For $proxy_add_x_forwarded_for` sets a
  separate uwsgi variable, not the `HTTP_X_FORWARDED_FOR` header the app
  reads, so it adds nothing.
- Measured in the uwsgi logs (which log `X-Forwarded-For`), 6 hours before
  the change: 25,218 requests with one entry (the client) and 272 with two,
  such as `127.0.0.1, 203.0.113.18` — clients spoofing a first entry, with
  their real IP appended by the ALB. `x_for: 1` uses the ALB's entry, so
  spoofed values are ignored; `x_for: 2` would let those clients choose their
  address.

**Why `x_proto: 0`.** `ProxyFix` trusts `X-Forwarded-Proto` by default, which
would change the URL scheme the app sees from `http` to `https`. That's a
separate change with its own risks, so it's left off.

**Use `PROXYFIX_CONFIG`, not `WSGI_PROXIES`.** `WSGI_PROXIES` is deprecated
and also trusts `X-Forwarded-Proto`. (`invenio_base`'s `WERKZEUG_GTE_014`
flag reads backwards — it's `False` on modern Werkzeug — so both settings do
work.)

**Tested before deploying** by building the app in a web pod with the new
variable and passing production-shaped headers through the wrapped app:
`X-Forwarded-For: 198.51.100.20` (standing in for a real campus address) → `remote_addr` `198.51.100.20`;
`127.0.0.1, 203.0.113.18` → `203.0.113.18`; scheme unchanged. (Addresses here are
documentation examples; the tests used real ones.)

**Verified after deploying:** new rate-limiter keys in Redis contain public
IPs.

**With CloudFront**, the chain becomes CloudFront → ALB → nginx: CloudFront
appends the viewer's IP, then the ALB appends CloudFront's, so `x_for` must
become 2 when the DNS switch happens. Requests still reaching the ALB
directly during the switch have only one entry; `ProxyFix` leaves the address
unchanged when there are fewer entries than `x_for`, so those fall back to
the ALB IP rather than being spoofable.

---

## CloudFront

The saving comes from pricing, not caching. Data transfer from the ALB to
CloudFront is free, and CloudFront's own data transfer out is cheaper,
with a large free allowance.

*The estimates in this section are from September 2026, before traffic grew; see the
[November 2026 review](#november-2026-review) for actual figures.*

Measured, June–September 2026: 1.4–2.4 TB/month out via the ALB (average
~$150/month at $0.09/GB), and 6–11M requests/month.

| Option (prices as of September 2026) | Estimated monthly cost | Saving |
|---|---|---|
| Today (ALB direct) | ~$150 | — |
| Pay-as-you-go: first 1 TB and 10M requests free, then $0.085/GB (US/EU) | ~$65 | ~$85/month |
| Pro flat-rate plan: $15/month, 50 TB and 10M requests | $15 | ~$135/month |

The Pro plan's allowances aren't hard limits (AWS only adjusts delivery for
sustained, substantial excess, after notifications), but 6–11M requests is
close to its 10M; requests blocked by the plan's WAF don't count. It requires
a WAF web ACL on the distribution. Start on pay-as-you-go and move to Pro once
real CloudFront request numbers are known.

Set up 25 September 2026, on pay-as-you-go. See
[aws-cloudfront.md](aws-cloudfront.md) for the configuration, the tests run
before the switch, and rollback. In short:

- **No caching** (`CachingDisabled`), so there's no risk of serving a
  restricted file from a cache.
- **Both hostnames on one distribution**, with a us-east-1 certificate. It
  validated using the records UChicago already publish for the ALB's
  certificate, so no DNS changes were needed at UChicago.
  `knowledge.uchicago.edu` is a CNAME to `uchicago.cottagelabs.com`, so
  switching that Route 53 record moved both.
- **`PROXYFIX_CONFIG` `x_for` raised to 2** (see
  [above](#correct-visitor-ip-addresses)).

### Moving to the Pro plan and adding a WAF

**Status: proposed, not yet done (24 November 2026).** It was planned for
2 October 2026 but never carried out.

**Why Pro.** Pay-as-you-go now costs ~$300/month (3.25 TB in October, ~4.9 TB
projected for November), against a flat $15 (prices as of September 2026). Our
distribution needs no changes: it only uses AWS-managed cache and origin
request policies and a single behaviour, all allowed on Pro. The plan also
covers the Route 53 hosted zone, CloudFront and WAF logs in CloudWatch, and
gives 50 GB of S3 storage credit (the OpenSearch snapshot bucket is ~7 GB).
There's no commitment: a cancelled plan reverts to pay-as-you-go at the next
billing cycle. The only distribution in the account is this one, so the
always-free 1 TB and 10M requests aren't shared with the other project.

**Request allowance.** Pro includes 50 TB and 10M requests a month. The site
now gets about 12–14M requests a month (ALB `RequestCount`, November 2026).
AWS says allowances aren't hard limits: a first spike up to 3× is tolerated,
and only sustained, substantial excess over 2–3 months can lead to reduced
delivery performance, after notification emails at 50%, 80% and 100%.
Requests blocked by the WAF don't count, so the bot rules below are also what
keeps us inside the allowance.

**The WAF is the risk.** Pro requires a WAF web ACL on the distribution, and
AWS's standard managed rules would block legitimate traffic on this site:
the Core rule set blocks request bodies over 8 KB (every file upload), and
its injection rules can match search queries containing quotes and brackets.
So we create our own web ACL with **no Core rule set**, and every rule in
**Count** mode (log, never block) for the first week.

#### First: one root domain per distribution

**Done 27 November 2026** (see the implementation record). The redirect
distribution is `EVOIYNKF3SEPB` (`d2jftwg9qifi9x.cloudfront.net`).

On 27 November 2026 the console refused to switch to Pro: *"You're using
configuration not available in this tier: multiple root domains
(cottagelabs.com, uchicago.edu)"*. So `uchicago.cottagelabs.com` comes off the
main distribution, which keeps only `knowledge.uchicago.edu`, the production
hostname that every link, SSO and DOI uses. A second, pay-as-you-go
distribution takes `uchicago.cottagelabs.com` and redirects it with a
CloudFront Function. Its cost is effectively nil: responses are a few hundred
bytes, and CloudFront Functions get 2M free invocations a month.

**DNS doesn't change, and `knowledge.uchicago.edu` keeps working.** Its CNAME
points at `uchicago.cottagelabs.com`, whose Route 53 alias resolves to
`dfiqzt5vs9rwd.cloudfront.net`. DNS only hands out an IP. The browser then sends
`knowledge.uchicago.edu` as SNI and `Host`, and CloudFront picks the distribution
by that name, whichever edge IP the request reached. Both halves were tested on
27 November 2026:

- **Routing by name:** `curl --connect-to` sent each hostname to an edge IP
  that DNS had given out for an unrelated website (`d1.awsstatic.com`). Both
  hostnames returned our site.
- **The alias record still resolves once the name is off the distribution.**
  AWS documents that a Route 53 alias name should be an alternate domain name
  on the distribution. A temporary record `alias-test.uchicago.cottagelabs.com`
  (A/AAAA alias to `dfiqzt5vs9rwd.cloudfront.net`, a name not on the
  distribution) resolved normally on Route 53, 1.1.1.1 and 8.8.8.8, and
  `knowledge.uchicago.edu` served through its IPs. The record was deleted
  afterwards.

The apex alias keeps pointing at the main distribution, so the
`knowledge.uchicago.edu` path is the standard one. Requests for
`uchicago.cottagelabs.com` reach the redirect distribution by name. A later,
optional tidy-up: UChicago could point `knowledge.uchicago.edu` straight at
`dfiqzt5vs9rwd.cloudfront.net`, which takes `uchicago.cottagelabs.com` out of
the chain entirely.

Files: [cloudfront/redirect-to-knowledge.js](cloudfront/redirect-to-knowledge.js)
(301 for GET/HEAD, 308 otherwise, keeping the path and query) and
[cloudfront/redirect-distribution.json](cloudfront/redirect-distribution.json).
The redirect distribution keeps the ALB as its origin only because CloudFront
requires one; the function answers every request first.

```bash
export AWS_PROFILE=<your-profile>
CERT_ARN=$(aws acm list-certificates --region us-east-1 \
  --query "CertificateSummaryList[?DomainName=='knowledge.uchicago.edu' || DomainName=='uchicago.cottagelabs.com'].CertificateArn | [0]" --output text)

# a. Create the function, test it on the DEVELOPMENT stage, then publish
aws cloudfront create-function --name chicago-invenio-redirect-to-knowledge \
  --function-config Comment="uchicago.cottagelabs.com -> knowledge.uchicago.edu",Runtime=cloudfront-js-2.0 \
  --function-code fileb://docs/setup/cloudfront/redirect-to-knowledge.js
ETAG=$(aws cloudfront describe-function --name chicago-invenio-redirect-to-knowledge --query ETag --output text)
cat > /tmp/cf-test.json <<'JSON'
{"version":"1.0","context":{"eventType":"viewer-request"},"viewer":{"ip":"192.0.2.1"},
 "request":{"method":"GET","uri":"/search","headers":{"host":{"value":"uchicago.cottagelabs.com"}},
  "querystring":{"q":{"value":"metadata.title%3A%22x%22"},"l":{"value":"list"}},"cookies":{}}}
JSON
aws cloudfront test-function --name chicago-invenio-redirect-to-knowledge --if-match $ETAG \
  --stage DEVELOPMENT --event-object fileb:///tmp/cf-test.json \
  --query 'TestResult.FunctionOutput' --output text
#   expect statusCode 301 and location https://knowledge.uchicago.edu/search?q=metadata.title%3A%22x%22&l=list
#   (the query must not come back double-encoded, e.g. %253A)
aws cloudfront publish-function --name chicago-invenio-redirect-to-knowledge --if-match $ETAG
export FUNCTION_ARN=$(aws cloudfront describe-function --name chicago-invenio-redirect-to-knowledge \
  --stage LIVE --query FunctionSummary.FunctionMetadata.FunctionARN --output text)

# b. Create the redirect distribution, with no alias yet, and test it on its own domain
export CERT_ARN
envsubst < docs/setup/cloudfront/redirect-distribution.json > /tmp/redirect-distribution.json
jq -n --slurpfile c /tmp/redirect-distribution.json \
  '{DistributionConfig:$c[0],Tags:{Items:[{Key:"project",Value:"chicago-invenio"}]}}' > /tmp/redirect-with-tags.json
REDIRECT_ID=$(aws cloudfront create-distribution-with-tags \
  --distribution-config-with-tags file:///tmp/redirect-with-tags.json --query Distribution.Id --output text)
aws cloudfront wait distribution-deployed --id $REDIRECT_ID
REDIRECT_DOMAIN=$(aws cloudfront get-distribution --id $REDIRECT_ID --query Distribution.DomainName --output text)
curl -sI "https://$REDIRECT_DOMAIN/records/abcd-1234?preview=1" | grep -iE '^(HTTP|location)'

# c. Move the alias: remove it from the main distribution, then add it to the
#    redirect one. Only uchicago.cottagelabs.com is unavailable in between
#    (a few minutes while the first change deploys); knowledge.uchicago.edu is untouched.
aws cloudfront get-distribution-config --id E240LA3XOMZ4VT --output json > /tmp/main.json   # keep as the rollback copy
diff <(jq -S .DistributionConfig /tmp/main.json) <(jq -S '.DistributionConfig | .Aliases = {"Quantity":1,"Items":["knowledge.uchicago.edu"]}' /tmp/main.json)   # only Aliases should differ
jq '.DistributionConfig | .Aliases = {"Quantity":1,"Items":["knowledge.uchicago.edu"]}' /tmp/main.json > /tmp/main-new.json
aws cloudfront update-distribution --id E240LA3XOMZ4VT \
  --if-match $(jq -r .ETag /tmp/main.json) --distribution-config file:///tmp/main-new.json
aws cloudfront wait distribution-deployed --id E240LA3XOMZ4VT

aws cloudfront get-distribution-config --id $REDIRECT_ID --output json > /tmp/redirect.json
jq '.DistributionConfig | .Aliases = {"Quantity":1,"Items":["uchicago.cottagelabs.com"]}' /tmp/redirect.json > /tmp/redirect-new.json
aws cloudfront update-distribution --id $REDIRECT_ID \
  --if-match $(jq -r .ETag /tmp/redirect.json) --distribution-config file:///tmp/redirect-new.json
aws cloudfront wait distribution-deployed --id $REDIRECT_ID

# d. Check
curl -sI https://uchicago.cottagelabs.com/records/abcd-1234 | grep -iE '^(HTTP|location)'   # 301 → knowledge
curl -s -o /dev/null -w '%{http_code}\n' -X POST https://uchicago.cottagelabs.com/api/records  # 308
curl -s -o /dev/null -w '%{http_code}\n' https://knowledge.uchicago.edu/ping                    # 200
```

**Rollback:** remove the alias from the redirect distribution, then put both
aliases back on `E240LA3XOMZ4VT` (same `jq` pattern). The redirect distribution
can then be disabled and deleted.

After this, `uchicago.cottagelabs.com` can be dropped from
`INVENIO_TRUSTED_HOSTS` and the ingress `extraHosts` in `values-uchicago.yaml`.
That's optional: no request with that host reaches the app any more.

#### The rules

[waf/web-acl-rules.json](waf/web-acl-rules.json): 134 WCU plus the rate rule, added to
the plan's 925 (1,075 in total after the 8 Dec 2026 additions). The web ACL limit is 1,500. The rules were chosen from the November 2026 traffic
analysis ([investigation/bot-traffic-2026-11.md](../investigation/bot-traffic-2026-11.md)):

| Rule | Matches | Evidence |
|---|---|---|
| `rate-limit-per-ip` | More than 1,000 requests in 5 minutes from one IP, excluding campus (128.135.0.0/16, 205.208.0.0/17) | Busiest campus users reach ~225 per 5 minutes; about 10 outside IPs exceeded 300 in a week, the highest being 1,579. This catches bursts only. |
| `impossible-search-params` | Query parameter `p`/`page` longer than 4 characters, or `s`/`size` longer than 3 (length checks, because Pro has no regex rules) | Bots request `p=471074907`, `s=474394112`. Real paging is below `p=1000` (OpenSearch's 10,000-result window). |
| *(plan's own)* | `AWSManagedRulesAmazonIpReputationList`, `CommonRuleSet`, `KnownBadInputsRuleSet` | Added by the Pro subscription. The Common rule set must not block as a whole (uploads). |
| `aws-anonymous-and-hosting-ips` | `AWSManagedRulesAnonymousIpList`: VPNs, Tor, and hosting providers | ~22% of data goes to unidentified cloud/datacenter IPs |
| `harvester-ja4-chrome120-aria2` | TLS fingerprint (JA4) `t12d650700_0dd215169a35_4446390ac224` | Added 8 Dec 2026. A bulk PDF harvest, 00:00–01:30 UTC that day: ~85,000 range requests over ~10,000 files from ~30,000 residential IPs (no IP made more than 140, so the per-IP rate limit can't see it), p95 latency ~17 s. User-agent claims Chrome 120, but the handshake is TLS 1.2 with no ALPN. Of 90,262 requests with this JA4 from 27 Nov to 8 Dec, all but 75 came from this client. |
| `want-digest-file-downloads` | A `Want-Digest` header on a path containing `/files/` | Added 8 Dec 2026. Download tools such as aria2 send it; browsers don't. It matches the harvest above and a second one (JA4 `t13d291300_723694b0fccc_*`, posing as Chrome 135 on a Mac, ~5,000 requests), so it still works if the fingerprint changes. |

Copying open-access content in bulk is allowed. These two rules are there because of
*how* it was done: thousands of proxy IPs, a fake browser identity, and enough concurrency
to slow the site for everyone else. Throttling (a rate limit keyed on the fingerprint)
may be a better fit than blocking. Pointing harvesters at OAI-PMH (`/oai2d`) is the polite route.

Before switching `aws-anonymous-and-hosting-ips` to Block, decide about crawlers
that run on clouds: PerplexityBot uses AWS addresses and GPTBot uses Azure, so
the hosting-provider rule will match them. Search engines generally aren't on
hosting ranges, but check the logs for them. Options: an IP set of the published
crawler ranges (see [scripts/traffic-analysis](../../scripts/traffic-analysis/README.md))
as an exception, or Bot Control's verified-bot labels if the plan includes them.
How to treat declared AI crawlers is a policy decision for UChicago; robots.txt
is the polite route for those.

The old Invenio v1 URLs (`/record/N`, ~14% of requests) are deliberately not
blocked: 59% of them redirect to a real record, and some come from people
following old links.

#### Steps

**Steps 1–4 done 27 November 2026** (see the implementation record). **Pro plan subscribed 27 November 2026** (in the console). The subscription
created and attached its own web ACL, `CreatedByCloudFront-8411d104`: default
Allow, with `AWSManagedRulesAmazonIpReputationList`, `AWSManagedRulesCommonRuleSet`
and `AWSManagedRulesKnownBadInputsRuleSet`, all in **Count** (925 WCU, no
logging, no tags). We add our rules to that ACL rather than replacing it, so
the plan's association isn't disturbed. **Never switch the Common rule set to
Block as a whole**: its `SizeRestrictions_BODY` rule blocks every upload over
8 KB. If it's ever used, override that rule to Count.

What Pro allows (AWS docs, November 2026): 25 WAF rules (custom and managed
together); request body inspection up to 16 KB; rate limiting, geo and header
rules, CAPTCHA. **No regex-based filtering**, which is why
`impossible-search-params` uses length checks; no Bot Control.

All WAF resources for CloudFront live in **us-east-1** with scope `CLOUDFRONT`.

```bash
# AWS CLI v1 ignores AWS_REGION; use AWS_DEFAULT_REGION (or --region on every call)
export AWS_PROFILE=<your-profile> AWS_DEFAULT_REGION=us-east-1
ACL_NAME=CreatedByCloudFront-8411d104 ACL_ID=5184a453-470d-4035-9c0f-f023777ff200

# 1. Tag the ACL so it shows in cost reports
ACL_ARN=$(aws wafv2 get-web-acl --scope CLOUDFRONT --name $ACL_NAME --id $ACL_ID --query WebACL.ARN --output text)
aws wafv2 tag-resource --resource-arn $ACL_ARN --tags Key=project,Value=chicago-invenio

# 2. Campus IP set (used to exempt campus from the rate limit)
export CAMPUS_IP_SET_ARN=$(aws wafv2 create-ip-set --scope CLOUDFRONT --name uchicago-campus \
  --ip-address-version IPV4 --addresses 128.135.0.0/16 205.208.0.0/17 \
  --description "University of Chicago networks, exempt from the per-IP rate limit" \
  --tags Key=project,Value=chicago-invenio --query Summary.ARN --output text)
#   (descriptions can't contain brackets)

# 3. Append our rules (all Count) to the plan's ACL. update-web-acl replaces the
#    whole ACL, so start from the current one and keep every other field.
aws wafv2 get-web-acl --scope CLOUDFRONT --name $ACL_NAME --id $ACL_ID --output json > /tmp/acl.json   # rollback copy
envsubst < docs/setup/waf/web-acl-rules.json > /tmp/our-rules.json
jq -s '.[0].WebACL.Rules + .[1]' /tmp/acl.json /tmp/our-rules.json > /tmp/rules-new.json
aws wafv2 check-capacity --scope CLOUDFRONT --rules file:///tmp/rules-new.json     # must be < 1500
aws wafv2 update-web-acl --scope CLOUDFRONT --name $ACL_NAME --id $ACL_ID \
  --lock-token $(jq -r .LockToken /tmp/acl.json) \
  --default-action "$(jq -c .WebACL.DefaultAction /tmp/acl.json)" \
  --visibility-config "$(jq -c .WebACL.VisibilityConfig /tmp/acl.json)" \
  --on-source-d-do-s-protection-config "$(jq -c .WebACL.OnSourceDDoSProtectionConfig /tmp/acl.json)" \
  --rules file:///tmp/rules-new.json
#   update-web-acl resets any setting it isn't given, so pass through everything
#   set in /tmp/acl.json. On 27 Nov 2026 that was only on-source DDoS protection
#   (ALBLowReputationMode ACTIVE_UNDER_DDOS); the description was empty.

# 4. Logging to CloudWatch. The plan covers CloudWatch Logs *ingestion* for this
#    ACL's logs; storage (~$1–2/month at 90 days) and Logs Insights queries are
#    billed. Delivery to S3 or Firehose isn't covered. The log group name must
#    start with aws-waf-logs-. WAF logs include request headers, so we finally get
#    user-agents. Cookies and Authorization headers are redacted.
aws logs create-log-group --log-group-name aws-waf-logs-chicago-invenio --tags project=chicago-invenio
aws logs put-retention-policy --log-group-name aws-waf-logs-chicago-invenio --retention-in-days 90
LOG_ARN=$(aws logs describe-log-groups --log-group-name-prefix aws-waf-logs-chicago-invenio \
  --query 'logGroups[0].arn' --output text | sed 's/:\*$//')
aws wafv2 put-logging-configuration --logging-configuration \
  "{\"ResourceArn\":\"$ACL_ARN\",\"LogDestinationConfigs\":[\"$LOG_ARN\"],
    \"RedactedFields\":[{\"SingleHeader\":{\"Name\":\"cookie\"}},{\"SingleHeader\":{\"Name\":\"authorization\"}}]}"
```

**Rollback** for step 3: `update-web-acl` with the rules from `/tmp/acl.json`
(and a fresh lock token).

5. **Re-run the upload tests through CloudFront** (see
   [aws-cloudfront.md, step 3](aws-cloudfront.md#3-test-before-switching-dns))
   with a new personal access token. Also check login, search and a file download.
6. **After a week**, review what each rule would have blocked:

   ```bash
   # In CloudWatch Logs Insights, log group aws-waf-logs-chicago-invenio (us-east-1)
   fields @timestamp, httpRequest.clientIp, httpRequest.uri, httpRequest.args
   | parse @message /"name":"user-agent","value":"(?<ua>[^"]*)"/
   | filter ispresent(nonTerminatingMatchingRules.0.ruleId)
   | stats count(*) by nonTerminatingMatchingRules.0.ruleId, ua
   | sort count(*) desc | limit 100
   ```

   Look for campus IPs, real browsers on login or upload pages, and search
   engines among the matches. **First [restrict the ALB to CloudFront](#before-blocking-anything-accept-traffic-only-from-cloudfront)**,
   or blocked clients can go round the WAF. Then switch the chosen rules to Block, one at a
   time (`aws wafv2 update-web-acl`, which needs the `LockToken` from
   `get-web-acl`).

#### Before blocking anything: accept traffic only from CloudFront

**Status: done 27 November 2026** (Helm revisions 55–58; see the implementation
record). Do this before any WAF rule is switched to Block.

Before this, the ALB's security group allowed `0.0.0.0/0` on ports 80 and 443,
and `knowledge.uchicago.edu` loaded if you connected straight to the ALB. Its
DNS name is in this public repository. Anyone using it skipped CloudFront, so
they skipped the WAF and were billed at ALB data-out rates. Their requests also
reached the app with a single `X-Forwarded-For` entry, so with `x_for: 2` they
were recorded under the ALB's IP.

Now there are two layers, because each covers the other's gap:

1. **Network: only CloudFront's addresses can connect.** The ALB's managed
   security group allows only the AWS-managed prefix list
   `com.amazonaws.global.cloudfront.origin-facing` (`pl-b6a144df` in us-east-2;
   AWS's own ID, not account-specific), on 443 only. The prefix list counts as
   55 rules against the 60-rule security group quota, so only one port fits.
   That's why the ALB is HTTPS-only: the distribution's origin protocol is
   `https-only`, and CloudFront itself redirects visitors from HTTP.
2. **A secret header: only *our* distribution is accepted.** The prefix list
   admits every CloudFront distribution, including one anybody could create
   with our ALB as its origin. `E240LA3XOMZ4VT` sends a custom origin header,
   `X-Origin-Verify`, with a secret value. The ALB forwards to the app only
   when that header matches; anything else gets the listener's default
   response, a fixed 404.

**Where the secret lives.** The source of truth is the Kubernetes Secret
`invenio/invenio-origin-verify` (key `header-value`; one value per line). It
also has to be in the CloudFront distribution's origin config. The chart reads
it with `lookup` (`ingress.originVerify.secretName` in `values-uchicago.yaml`;
template `charts/invenio/templates/ingress.yaml`) and renders the
`alb.ingress.kubernetes.io/conditions.invenio-web` annotation. The AWS Load
Balancer Controller can only take condition values from annotations, so the
value is necessarily visible in plain text on the Ingress, in Helm's release
record, on the ALB listener rule and in the CloudFront config. Keeping one
source of truth means nobody needs a copy in their own values file. A deploy
from a copy without it would silently drop the check; one with a stale value
would return 404 for everything.

If the Secret is missing, the chart **fails** rather than render the Ingress
without the condition. As a result `helm template` (no cluster access) fails
for this release. Use `--dry-run=server`, as the upgrade procedure already
requires.

**Rotating the secret** (no downtime):

1. Put the new value **and** the old one in the Secret, one per line, and deploy.
   The ALB then accepts either.
2. Change the CloudFront custom origin header to the new value and wait for
   `distribution-deployed`.
3. Remove the old value from the Secret and deploy again.

```bash
# How it was set up (for reference / disaster recovery)
umask 077; openssl rand -hex 32 | tr -d '\n' > /tmp/ov
kubectl -n invenio create secret generic invenio-origin-verify --from-file=header-value=/tmp/ov
kubectl -n invenio label secret invenio-origin-verify project=chicago-invenio app.kubernetes.io/part-of=invenio

aws cloudfront get-distribution-config --id E240LA3XOMZ4VT --output json > /tmp/main.json
jq --rawfile s /tmp/ov '.DistributionConfig | .Origins.Items[0].CustomHeaders =
  {"Quantity":1,"Items":[{"HeaderName":"X-Origin-Verify","HeaderValue":$s}]}' /tmp/main.json > /tmp/main-new.json
aws cloudfront update-distribution --id E240LA3XOMZ4VT --if-match $(jq -r .ETag /tmp/main.json) \
  --distribution-config file:///tmp/main-new.json
shred -u /tmp/ov /tmp/main-new.json
```

**The order it was done in**, keeping `knowledge.uchicago.edu` up throughout.
Each step was checked with a 5-second probe, set to run `helm rollback`
automatically after 3 failures; none were needed:

| Step | Change | Check |
|---|---|---|
| 1 | CloudFront sends `X-Origin-Verify` (the ALB ignores it) | Probe 200; the uwsgi request size grew by exactly the header's size |
| 2 | Ingress condition (revision 55; moved to the Secret `lookup` in revision 56) | Through CloudFront 200; direct to the ALB 404, also with a wrong value |
| 3a | `listen-ports` HTTPS only, `ssl-redirect` removed (revision 56) | One listener (443); security group 443 only |
| 3b | `security-group-prefix-lists: pl-b6a144df` **plus** explicit `inbound-cidrs: 0.0.0.0/0` (revision 57) | Security group has both on 443, so CloudFront was allowed before anything was taken away |
| 3c | `inbound-cidrs` removed (revision 58) | Security group: only the prefix list; direct to the ALB doesn't connect; target health all healthy |

Checks to re-run at any time:

```bash
ALB=k8s-invenio-invenio-045be042be-95786982.us-east-2.elb.amazonaws.com
curl -s -o /dev/null -w '%{http_code}\n' https://knowledge.uchicago.edu/ping       # 200
curl -s -o /dev/null -w '%{http_code}\n' -m 10 \
  --connect-to knowledge.uchicago.edu:443:$ALB:443 https://knowledge.uchicago.edu/ping   # 000 (no connection)
aws ec2 describe-security-groups --region us-east-2 --filters Name=group-name,Values='k8s-invenio-invenio-*' \
  --query 'SecurityGroups[].IpPermissions[].{port:FromPort,cidr:IpRanges[].CidrIp,pl:PrefixListIds[].PrefixListId}'
```

**Unaffected:** ALB health checks (the ALB connects to the pods directly), the
web pods' own probes, and the `uchicago.cottagelabs.com` redirect (it never
reaches the ALB). The Ingress rule for `uchicago.cottagelabs.com` (via
`ingress.extraHosts`) and its `INVENIO_TRUSTED_HOSTS` entry can be removed;
they no longer receive traffic.

**Rollback**, in reverse order. Restore `HTTP: 80` in `listen-ports` and the
`ssl-redirect` annotation, and replace `security-group-prefix-lists` with
nothing (the controller then reopens `0.0.0.0/0`). Then set
`ingress.originVerify.secretName: ""`. Then remove the CloudFront header.
Rolling back the ALB side without removing the CloudFront header is harmless.

**Checks after the change** (a week later):

- CloudFront usage (CloudWatch `AWS/CloudFront` `Requests` and
  `BytesDownloaded`, region us-east-1, dimensions `DistributionId=E240LA3XOMZ4VT`,
  `Region=Global`) against Pro's 10M requests and 50 TB.
- Cost Explorer: CloudFront `*-DataTransfer-Out-Bytes` should stop appearing.
- Rate-limiter keys and stats still show real visitor IPs (see
  [Correct visitor IP addresses](#correct-visitor-ip-addresses)).
- No errors reported by users (uploads, logins, downloads).

**Rollback.** To stop the WAF acting on traffic, set the rule back to Count, or
remove the web ACL from the distribution. A cancelled Pro plan reverts to
pay-as-you-go at the next billing cycle.

### Why not Cloudflare

`cottagelabs.com` is on Cloudflare, but that doesn't cover this site.
`uchicago.cottagelabs.com` is **delegated** from the Cloudflare zone to Route
53 with NS records, and Cloudflare only proxies A/AAAA/CNAME records in its
own zone. The hostname resolves straight to the ALB (no `cf-ray` header), so
none of this traffic goes through Cloudflare today.

Moving it onto Cloudflare's proxy instead of adding CloudFront wouldn't save
the money:

- **The saving depends on free origin transfer, which only CloudFront gets.**
  AWS waives data transfer from the ALB to CloudFront. Cloudflare is just
  another internet client to AWS, so every uncached byte would still be
  billed at $0.09/GB. Cloudflare would only save money by *caching* file
  downloads, with the restricted-file risk above.
- **`knowledge.uchicago.edu` wouldn't work** without Cloudflare for SaaS
  (custom hostnames, a paid add-on) or UChicago moving its own DNS to
  Cloudflare. It's a CNAME into another Cloudflare account's zone, which
  Cloudflare rejects.
- **Upload size**: Cloudflare's Free and Pro plans cap request bodies at
  100 MB.
- **Terms**: Cloudflare's self-serve plans restrict using the CDN mainly to
  serve large volumes of non-HTML files, which is what this site's traffic
  is.

---

## CloudWatch

**Status: done 27 November 2026** (see the implementation record). The first version of this
section proposed switching to *standard* Container Insights. Checked against the
cluster and AWS pricing, that would cost **more**, so the plan is now to turn
Container Insights metrics off, keep log collection, and replace the two alarms.

CloudWatch costs ~$4.50/day (~$135/month), untagged. About $4.30 of that is
`CW:ObservationUsage`: Container Insights **enhanced observability**, which the
`amazon-cloudwatch-observability` add-on (v6.5.0) enables by default. It
currently publishes ~4,550 active metrics in the `ContainerInsights` namespace.
APM now comes from Sentry ([aws-monitoring-and-alerting.md](aws-monitoring-and-alerting.md)).

### Options compared

Cluster size, 27 November 2026: 3 nodes, 54 pods (30 in `kube-system`), 27
services, 5 namespaces. The performance logs that Container Insights builds its
metrics from run at 4.5 GB/day; application logs at 0.5 GB/day.

| Option | ~Monthly | Keeps | Loses |
|---|---|---|---|
| Today: enhanced observability | ~$135 | Per-container dashboards, both alarms | Nothing |
| Standard Container Insights | ~$285 | Node/pod/service dashboards | Per-container detail; the crash-loop alarm's `[ClusterName, Namespace]` dimension set isn't in the standard metric list |
| **Metrics off, logs kept** (recommended) | **~$10** | Application, host and dataplane logs (Fluent Bit); replacement alarms; `kubectl top` and the autoscaler (metrics-server, unaffected) | Container Insights dashboards; the NotReady-node signal |
| OpenTelemetry-based Container Insights (`otelContainerInsights`) | unknown, perhaps ~$10–20 | Metrics and dashboards | Billed at $0.08/GB ingested. New in this add-on version, and the alarms would need rebuilding. Evaluate later if the dashboards are missed. |

How the standard figure was reached: standard mode bills metrics as custom
metrics ($0.30 each per month). AWS's pricing example counts ~24 per cluster,
8 per node, 9 per pod, 6 per service and 6 per namespace, so here
24 + 3×8 + 54×9 + 27×6 + 5×6 ≈ 730 metrics, about $220. Standard mode also bills
the performance log ingestion (4.5 GB/day × $0.50/GB, ~$67), which enhanced
mode doesn't. The web autoscaler's churn (below) creates new pod metrics all
day, which would add to that.

The recommended option costs: application logs 0.5 GB/day × $0.50/GB ≈ $7.50,
plus log storage (with the retention below) and two alarms, under $1. The
saving is **~$125/month**.

### 1. Create the replacement alarms first

Both notify the existing `chicago-invenio-alerts` SNS topic.

**Nodes:** the node group's Auto Scaling group (`eks-workers-4acecc46-f73a-b429-bbea-7e0d4ec7d2b7`)
already publishes its group metrics, at no charge. This catches an instance
that's terminated or failing to launch. It doesn't catch a node that is
running but NotReady, which the Container Insights alarm did.

```bash
export AWS_PROFILE=<your-profile> AWS_DEFAULT_REGION=us-east-2
TOPIC=arn:aws:sns:us-east-2:${AWS_ACCOUNT}:chicago-invenio-alerts
aws cloudwatch put-metric-alarm --alarm-name chicago-invenio-nodes-in-service \
  --alarm-description "Fewer than 3 worker nodes in service in the chicago-invenio node group (ASG)" \
  --namespace AWS/AutoScaling --metric-name GroupInServiceInstances \
  --dimensions Name=AutoScalingGroupName,Value=eks-workers-4acecc46-f73a-b429-bbea-7e0d4ec7d2b7 \
  --statistic Minimum --period 60 --evaluation-periods 5 --datapoints-to-alarm 5 \
  --threshold 3 --comparison-operator LessThanThreshold --treat-missing-data breaching \
  --alarm-actions $TOPIC --ok-actions $TOPIC --tags Key=project,Value=chicago-invenio
```

**Container starts (crash-loop proxy):** a metric filter on the application
logs counts web (`*** Starting uWSGI`) and worker (`celery@… ready`) starts. The
autoscaler alone causes ~110 starts a day, at most 6 in any 15 minutes
(9–27 Nov 2026), so the alarm fires above 12 in 15 minutes. That's the
signature of containers restarting repeatedly. The pattern was checked with
`aws logs test-metric-filter` against real log lines (matches both start
lines, ignores worker respawns).

```bash
aws logs put-metric-filter --log-group-name /aws/containerinsights/chicago-invenio/application \
  --filter-name chicago-invenio-container-starts \
  --filter-pattern '{ ($.kubernetes.container_name = "web" && $.log = "*** Starting uWSGI*") || ($.kubernetes.container_name = "worker" && $.log = "*celery@* ready*") }' \
  --metric-transformations metricName=ContainerStarts,metricNamespace=ChicagoInvenio,metricValue=1,defaultValue=0
aws cloudwatch put-metric-alarm --alarm-name chicago-invenio-container-starts \
  --alarm-description "More than 12 web/worker container starts in 15 minutes: containers restarting repeatedly (crash loop), or very heavy autoscaling" \
  --namespace ChicagoInvenio --metric-name ContainerStarts --statistic Sum \
  --period 900 --evaluation-periods 1 --threshold 12 --comparison-operator GreaterThanThreshold \
  --treat-missing-data notBreaching --alarm-actions $TOPIC --tags Key=project,Value=chicago-invenio
```

Wait until both alarms show `OK` (the container-starts one needs a start to
publish its first datapoint; with ~110 a day that's within minutes).

### 2. Turn off Container Insights metrics and Application Signals

`containerLogs` (Fluent Bit) stays on, so application logs keep flowing to
`/aws/containerinsights/chicago-invenio/application`. The traffic analysis and
the container-starts alarm depend on them. `--resolve-conflicts PRESERVE` keeps
manual changes to the add-on's resources.

```bash
aws eks describe-addon --cluster-name chicago-invenio --addon-name amazon-cloudwatch-observability \
  --query addon.configurationValues --output text      # save as the rollback value
aws eks update-addon --cluster-name chicago-invenio --addon-name amazon-cloudwatch-observability \
  --resolve-conflicts PRESERVE --configuration-values '{
    "containerInsights": {"enabled": false},
    "applicationSignals": {"enabled": false},
    "manager": {"applicationSignals": {"autoMonitor": {"monitorAllServices": false}}},
    "agent": {"mode": "deployment", "replicas": 0}
  }'
aws eks wait addon-active --cluster-name chicago-invenio --addon-name amazon-cloudwatch-observability
```

The `agent` setting matters. With Container Insights and Application Signals
off, the CloudWatch agent DaemonSet is left with an empty config
(`{"agent":{"region":"us-east-2"}}`) and crash-loops (*cannot retrieve the
configuration*). Running it as a Deployment with 0 replicas stops it cleanly.
Fluent Bit is a separate DaemonSet and is unaffected.

**Check afterwards:**

- `kubectl -n amazon-cloudwatch get pods,ds,deploy`: `fluent-bit` 3/3,
  `cloudwatch-agent` 0/0.
- New events still arriving in the application log group (`aws logs tail
  /aws/containerinsights/chicago-invenio/application --since 5m | head`).
- The `/aws/containerinsights/chicago-invenio/performance` log group stops
  receiving data (CloudWatch `AWS/Logs` `IncomingBytes`).
- Web pods aren't instrumented again: no `OTEL_*` variables in `invenio-web`'s
  environment (see the uwsgi deadlock notes in
  [aws-monitoring-and-alerting.md](aws-monitoring-and-alerting.md)).
- `kubectl top pods -n invenio` and the web HPA still work (they use
  metrics-server).
- The next day: `CW:ObservationUsage` in the daily CloudWatch cost (query in
  [Costs the tag filter misses](#costs-the-tag-filter-misses)) is ~$0.

Then delete the two old alarms, which will sit in `INSUFFICIENT_DATA`:
`aws cloudwatch delete-alarms --alarm-names chicago-invenio-node-failure chicago-invenio-pod-crashlooping`.

**Rollback:** `update-addon` with the saved configuration value (re-enables
enhanced observability), then recreate the two alarms from
[aws-monitoring-and-alerting.md](aws-monitoring-and-alerting.md#alerting).

### 3. Log retention

No log group has a retention period, so logs are kept and billed forever
(~44 GB stored by November 2026, at $0.03/GB-month). The saving is small today,
but it grows every month. Proposed retention:

| Log group | Retention | Why |
|---|---|---|
| `/aws/containerinsights/chicago-invenio/application` | 180 days | Request logs for traffic analysis and incident review |
| `/aws/containerinsights/chicago-invenio/performance`, `/dataplane`, `/host` | 30 days | Metrics source data and node logs |
| `/aws/service-events/*` | 30 days | |
| `/aws/application-signals/data` | 7 days, or delete | No longer written |

```bash
for g in /aws/containerinsights/chicago-invenio/application:180 \
         /aws/containerinsights/chicago-invenio/performance:30 \
         /aws/containerinsights/chicago-invenio/dataplane:30 \
         /aws/containerinsights/chicago-invenio/host:30 \
         /aws/service-events/invenio-web:30 \
         /aws/service-events/invenio-opensearch-master:30 \
         /aws/application-signals/data:7; do
  AWS_PROFILE=<your-profile> aws logs put-retention-policy --region us-east-2 \
    --log-group-name "${g%:*}" --retention-in-days "${g##*:}"
done
```

Retention deletes older events irreversibly. The application logs currently go
back to 25 August 2026.

---

## Import bucket

**Decision (1 December 2026): keep the bucket.** It isn't backed up (see
[aws-backups.md](aws-backups.md#what-needs-backing-up)). The notes below
remain in case that changes.

The `chicago-invenio-import-data` S3 bucket held the data for the go-live
import, which is complete. It costs ~$9/month. Before deleting it, confirm that
nothing in it is the only copy (the records' files are on EFS and in the EFS
backups), and that UChicago doesn't need it kept. It's still mounted in the
cluster: `k8s/storageclasses.yaml` defines the `s3` storage class and the
static PV `import-data-s3` (claim `import-data-s3`, bound as of November 2026).
Remove the claim, PV and storage class first, then the
`aws-mountpoint-s3-csi-driver` add-on and the node role's
`s3-import-data-access` inline policy if nothing else uses them.

---

## Unused NAT gateway

**Status: removed 27 November 2026** (see the implementation record).

eksctl created a NAT gateway (`nat-09bb14bfff348e27c`) for the cluster's
private subnets. Nothing uses it:

- The worker nodes are in the **public** subnets (default route to the
  internet gateway) and have public IPs.
- The private subnets hold only things that don't make outbound internet
  connections: the EFS mount targets, the EKS control-plane interfaces, RDS and
  ElastiCache.
- CloudWatch `AWS/NATGateway` `BytesOutToDestination` has been **0** every
  month since August 2026.

It cost ~$33/month in hours plus ~$3.65/month for its public IP.

**Why it existed:** `cluster.yaml` had no `vpc:` section, so eksctl created
its default VPC: public and private subnets in three AZs, with a single NAT
gateway for the private subnets. The managed node group doesn't set
`privateNetworking: true`, so eksctl put the nodes in the public subnets, and
nothing needing the internet ever ran behind the NAT.

**How it was removed:** eksctl can't change the NAT mode of an existing cluster,
and deleting the NAT by hand would leave eksctl's CloudFormation stack
(`eksctl-chicago-invenio-cluster`, which also holds the EKS cluster) out of
step. So the stack's template was edited instead. The five NAT resources
(`NATGateway`, `NATIP`, `NATPrivateSubnetRouteUSEAST2A/B/C`), which nothing else
referenced, were removed, and the `FeatureNATMode` output that eksctl reads was
changed from `Single` to `Disable`. A change set was reviewed first: exactly 5
`Remove` actions, nothing else. `cluster.yaml` now says
`vpc.nat.gateway: Disable`, to match.

```bash
aws cloudformation get-template --stack-name eksctl-chicago-invenio-cluster --template-stage Original \
  --query TemplateBody > template.json          # keep as the rollback copy
# edit: delete the 5 resources; Outputs.FeatureNATMode.Value = "Disable"
aws cloudformation create-change-set --stack-name eksctl-chicago-invenio-cluster \
  --change-set-name remove-unused-nat-gateway --template-body file://template-nonat.json \
  --capabilities CAPABILITY_IAM --tags <the stack's existing tags>
aws cloudformation describe-change-set ...       # review: only the 5 Remove actions
aws cloudformation execute-change-set --stack-name eksctl-chicago-invenio-cluster \
  --change-set-name remove-unused-nat-gateway
```

**If nodes are ever moved into the private subnets**, they'll need a NAT gateway
again: set `vpc.nat.gateway: Single` and add the resources back to the stack
the same way.

---

## Compute Savings Plan (not pursued)

The three t3.xlarge nodes (~$370/month) run on-demand, with no Savings Plan
or reserved instances. A 1-year Compute Savings Plan typically saves 25–30%.
It's a financial commitment rather than an engineering change, and a Savings
Plan applies across the whole AWS account, including the other project that
shares it.

---

## Implementation record

| Date | Change |
|---|---|
| 25 Sep 2026 | EFS lifecycle policy `TransitionToIA: AFTER_30_DAYS` on `fs-0e8f6bacbcc4515bf`. CloudWatch alarm `chicago-invenio-efs-burst-credits-low` created. |
| 25 Sep 2026 | `INVENIO_PROXYFIX_CONFIG` set (Helm revision 47). During the rollout, three new web pods were restarted by their startup probe before the app finished loading — fixed in revision 48 (next row). |
| 25 Sep 2026 | Web `startupProbe.failureThreshold` 5 → 20 (Helm revision 48); see [maintenance/upgrades.md](../maintenance/upgrades.md#web-pod-startup-time). |
| 27 Nov 2026 | Pro plan refused (multiple root domains). DNS test: temporary Route 53 alias `alias-test.uchicago.cottagelabs.com` → `dfiqzt5vs9rwd.cloudfront.net` created (change `C08088833EBR50A4JYA85`), resolved and served `knowledge.uchicago.edu`; deleted (change `C011940017U2I2NLE5FZV`). Zone left as before. |
| 27 Nov 2026 | Root-domain split for the Pro plan. CloudFront Function `chicago-invenio-redirect-to-knowledge` created and published (tested on DEVELOPMENT: 301 with path and query intact, 308 for POST). Redirect distribution `EVOIYNKF3SEPB` (`d2jftwg9qifi9x.cloudfront.net`, tagged `project=chicago-invenio`) created. `uchicago.cottagelabs.com` removed from `E240LA3XOMZ4VT` (deployed 10:56:04 UTC), then added to `EVOIYNKF3SEPB` (deployed 10:57:18 UTC). A 5-second probe throughout showed `knowledge.uchicago.edu` 200 on all 29 checks; `uchicago.cottagelabs.com` was unreachable for about 80 s between the two deploys, then 301. No DNS changes. Verified afterwards: home, search, API, OAI-PMH 200 on `knowledge.uchicago.edu`; `uchicago.cottagelabs.com` 301 (GET, HTTP and HTTPS) and 308 (POST) to the same path on `knowledge.uchicago.edu`. |
| 27 Nov 2026 | Pro plan subscribed in the console (~12:31 UTC). It created and attached web ACL `CreatedByCloudFront-8411d104` (IP reputation, Common rule set, Known Bad Inputs, all Count) and changed the price class to All. We then tagged the ACL `project=chicago-invenio`, created IP set `uchicago-campus` (128.135.0.0/16, 205.208.0.0/17), and appended `rate-limit-per-ip`, `impossible-search-params` and `aws-anonymous-and-hosting-ips`, all Count (capacity 925 → 1062; on-source DDoS setting kept). Logging of every request to `aws-waf-logs-chicago-invenio` (us-east-1, 90-day retention, cookie and authorization redacted) started; first events arrived within 30 s, with user-agents. `knowledge.uchicago.edu` returned 200 throughout. |
| 27 Nov 2026 | Tagged the PVC volumes `project=chicago-invenio`: `vol-00102829355555391`, `vol-0b07f8aec51efb1ac`, `vol-05846b1a944dfcd2c` (OpenSearch masters 0–2, 20 GB each) and `vol-03b488bcb75eceb1f` (RabbitMQ, 10 GB). |
| 27 Nov 2026 | Tests through CloudFront with the Pro plan's WAF attached (all rules Count), using a personal access token on a restricted draft (`e7b07-bt495`, deleted afterwards): 1 MB single upload and 150 MB multipart upload (3 × 50 MB parts, ~14 s each), both downloaded back with matching SHA-256; a 230 MB public file download; the restricted draft's file refused without a token (403); login page 200. The WAF logs show the Common rule set's `SizeRestrictions_BODY` matched every upload `PUT` with action `BLOCK`, overridden to Count by the rule group's setting. **This confirms that switching that group to Block would break uploads.** |
| 27 Nov 2026 | ALB restriction, step 1: custom origin header `X-Origin-Verify` (64-hex secret, kept outside the repo) added to `E240LA3XOMZ4VT` (deployed 13:09:01 UTC; 15 probe checks all 200). Confirmed it reaches the origin: an identical request's uwsgi variables grew by exactly 88 bytes (20-character name + 64-character value + 4 bytes framing). |
| 27 Nov 2026 | ALB restriction, step 2: Helm revision 55 (13:20:13 UTC) added `alb.ingress.kubernetes.io/conditions.invenio-web` (in `values-uchicago-private.yaml`). Dry-run diff against revision 54 showed only that annotation, **after** `values-uchicago.yaml`'s image tag was corrected from `b1f6b065…` (pushed 12 Oct) to the deployed `f1246395…` (pushed 20 Nov). The repo had been behind production, so a plain upgrade would have rolled the app back. The listener rules gained the header condition within 5 s; default action fixed 404. Through CloudFront 200; direct to the ALB 404 (also with a wrong header value). The probe, with automatic rollback armed, saw no failures. |
| 27 Nov 2026 | The secret moved to Kubernetes Secret `invenio-origin-verify`, read by a chart `lookup` (`ingress.originVerify`), so it isn't in anyone's values file. Revision 56 (13:27:03 UTC) rendered an identical condition annotation and also made the ALB HTTPS-only (step 3a). |
| 27 Nov 2026 | Step 3b, revision 57 (13:28:17 UTC): `security-group-prefix-lists: pl-b6a144df` plus a temporary `inbound-cidrs: 0.0.0.0/0`; security group showed both within 5 s. Step 3c, revision 58 (13:29:29 UTC): `inbound-cidrs` removed; security group = prefix list on 443 only. Direct connections to the ALB now fail; home, search, API and OAI 200 through CloudFront; ALB target health all healthy; no probe failures or rollbacks across revisions 56–58. |
| 27 Nov 2026 | CloudWatch: created alarms `chicago-invenio-nodes-in-service` (ASG `GroupInServiceInstances` < 3 for 5 min) and `chicago-invenio-container-starts` (metric filter on application logs → `ChicagoInvenio/ContainerStarts`, > 12 in 15 min); both `OK` before anything was removed. 14:41 UTC: add-on `amazon-cloudwatch-observability` updated to turn off Container Insights and Application Signals (previous config: `{"manager":{"applicationSignals":{"autoMonitor":{"monitorAllServices":false}}}}`). The agent then crash-looped on an empty config, so at 14:43 UTC it was set to `{"mode":"deployment","replicas":0}`. Fluent Bit 3/3, application logs still arriving, no `OTEL_*` on web pods, `kubectl top` and the HPA working, site 200 throughout. Deleted alarms `chicago-invenio-node-failure` and `chicago-invenio-pod-crashlooping`. Log retention set: application 180 days, performance/dataplane/host/service-events 30, application-signals 7. |
| 27 Nov 2026 | NAT gateway `nat-09bb14bfff348e27c` removed via CloudFormation change set `remove-unused-nat-gateway` on `eksctl-chicago-invenio-cluster` (15:27:03–15:28:38 UTC). It removed the 3 private routes, the NAT gateway and EIP `eipalloc-0869ad08dde43250d`; `FeatureNATMode` output set to `Disable`. 18 probe checks all 200. Afterwards: cluster ACTIVE, 3 nodes Ready, all pods Running, celery ping, DB and Redis checks from a worker OK, all alarms OK; private route tables have only the local route. `cluster.yaml` updated with `vpc.nat.gateway: Disable`. |
| 30 Nov 2026 | Results checked in Cost Explorer. CloudWatch $4.50/day → $0.25/day from 28 Nov. CloudFront per-GB $16–18/day → $0 from 28 Nov (Pro fee $1.74 prorated for November, tagged). `EC2 - Other` down ~$33/month (NAT gateway hours). Daily total (tagged + untagged us-east-2 + Route 53): ~$46/day for 20–26 Nov → ~$19–25/day on 28–29 Nov; allowing for billing lag on the latest day and weekly backup timing, the run rate is ~$755/month. CloudFront traffic 23–29 Nov: ~11.8M requests and 5.1 TB/month projected. |
| 30 Nov 2026 | EBS CSI driver add-on (`aws-ebs-csi-driver` v1.58.0) configured with `controller.extraVolumeTags: {project: chicago-invenio}` (active 10:41:30 UTC; controller pods rolled, now running with `--extra-tags=project=chicago-invenio`; site 200). Verified with a throwaway PVC: the new volume was tagged; the test namespace, PVC and volume were deleted afterwards. |

Follow-ups:

- ~~Late October 2026: check the EFS IA figures.~~ Done in the
  [November 2026 review](#november-2026-review): EFS fell from $216 to ~$74/month.
- ~~28–29 Nov 2026: confirm `CW:ObservationUsage` has dropped.~~ Confirmed 30 Nov: CloudWatch $4.50/day → $0.25/day from 28 Nov (~$135 → ~$8/month).
- CloudFront requests are running at ~11.8M/month against Pro's 10M allowance (23–29 Nov). WAF-blocked requests don't count, so the Block decision after the ~4 Dec log review also keeps us inside it.
- Pending: WAF rules to Block (after reviewing a week of logs, from about 4 December 2026);
  the stray `default/import-data-s3` PVC.
- ~~Decision on the [import bucket](#import-bucket).~~ 1 Dec 2026: kept.
- About a month after the WAF starts blocking, re-run the
  [traffic analysis](../../scripts/traffic-analysis/README.md) and compare.
