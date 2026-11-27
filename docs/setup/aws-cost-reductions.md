# AWS cost reductions

Changes made (or planned) to reduce the AWS bill for the UChicago InvenioRDM
deployment, with the measurements behind each decision so they can be
revisited if usage changes.

When reporting costs for this project, filter Cost Explorer by the
`project=chicago-invenio` tag: the AWS account is shared with another project.

## Where the money goes

August 2026, from Cost Explorer (tagged `project=chicago-invenio`):

| Item | Monthly cost | Notes |
|---|---|---|
| EC2 nodes (3× t3.xlarge) | ~$370 | On-demand; no Savings Plan or reserved instances |
| EFS storage | ~$216 | 776 GB, all in Standard at $0.30/GB-month — addressed below |
| Data transfer out (via ALB) | ~$166 | 1.4–2.4 TB/month, June–September; see [CloudFront](#cloudfront) |
| NAT gateway, ALB hours and LCUs | ~$67 | |
| RDS, ElastiCache, EBS, ECR, other | ~$80 | |

CloudWatch is **not tagged**, so the tag filter leaves it out. Query it
separately. Everything in us-east-2 belongs to this project; the other
project's costs are in EU regions:

```bash
AWS_PROFILE=<your-profile> aws ce get-cost-and-usage --time-period Start=2026-11-01,End=2026-12-01 \
  --granularity MONTHLY --metrics UnblendedCost \
  --filter '{"Dimensions":{"Key":"SERVICE","Values":["AmazonCloudWatch"]}}' \
  --group-by Type=DIMENSION,Key=USAGE_TYPE
```

## November 2026 review

The September changes worked, but the bill barely moved, because traffic grew
and monitoring was added at the same time. Monthly totals, including CloudWatch:

| | Aug | Sep | Oct | Nov (projected from 1–23 Nov) |
|---|---|---|---|---|
| Tagged `project=chicago-invenio` | $1,010 | $949 | $978 | ~$1,073 |
| CloudWatch (untagged) | $37 | $197 | $185 | ~$135 |
| **Total** | **~$1,047** | **~$1,146** | **~$1,163** | **~$1,208** |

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
| [Pro plan and WAF](#moving-to-the-pro-plan-and-adding-a-waf) | Root-domain split done 27 Nov 2026; Pro subscription and WAF next | ~$285/month at November's traffic (CloudFront ~$300 → $15) |
| [CloudWatch: turn off enhanced observability, set log retention](#cloudwatch) | **Proposed, awaiting approval** | ~$75–105/month (to be measured) |
| [Delete the import S3 bucket](#import-bucket) | **Proposed, awaiting decision** | ~$9/month |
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

[waf/web-acl-rules.json](waf/web-acl-rules.json) (88 WCU plus the rate rule; the
web ACL limit is 1,500). The rules were chosen from the November 2026 traffic
analysis ([investigation/bot-traffic-2026-11.md](../investigation/bot-traffic-2026-11.md)):

| Rule | Matches | Evidence |
|---|---|---|
| `rate-limit-per-ip` | More than 1,000 requests in 5 minutes from one IP, excluding campus (128.135.0.0/16, 205.208.0.0/17) | Busiest campus users reach ~225 per 5 minutes; about 10 outside IPs exceeded 300 in a week, the highest being 1,579. This catches bursts only. |
| `impossible-search-params` | Query string with `p`/`page` of 5+ digits or `s`/`size` of 4+ digits | Bots request `p=471074907`, `s=474394112`. Real paging is below `p=1000` (OpenSearch's 10,000-result window). |
| `aws-ip-reputation` | `AWSManagedRulesAmazonIpReputationList` | AWS threat intelligence; low false-positive rate |
| `aws-anonymous-and-hosting-ips` | `AWSManagedRulesAnonymousIpList`: VPNs, Tor, and hosting providers | ~22% of data goes to unidentified cloud/datacenter IPs |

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

All WAF resources for CloudFront live in **us-east-1** with scope `CLOUDFRONT`.

```bash
export AWS_PROFILE=<your-profile> AWS_REGION=us-east-1

# 1. Campus IP set (used to exempt campus from the rate limit)
CAMPUS_IP_SET_ARN=$(aws wafv2 create-ip-set --scope CLOUDFRONT --name uchicago-campus \
  --ip-address-version IPV4 --addresses 128.135.0.0/16 205.208.0.0/17 \
  --query Summary.ARN --output text)

# 2. Web ACL: default Allow, every rule in Count
export CAMPUS_IP_SET_ARN
envsubst < docs/setup/waf/web-acl-rules.json > /tmp/web-acl-rules.json
WEB_ACL_ARN=$(aws wafv2 create-web-acl --scope CLOUDFRONT --name chicago-invenio \
  --default-action Allow={} \
  --visibility-config SampledRequestsEnabled=true,CloudWatchMetricsEnabled=true,MetricName=chicago-invenio \
  --rules file:///tmp/web-acl-rules.json \
  --tags Key=project,Value=chicago-invenio \
  --query Summary.ARN --output text)

# 3. Logging to CloudWatch (the log group name must start with aws-waf-logs-).
#    WAF logs include request headers, so we finally get user-agents.
#    Cookies and Authorization headers are redacted.
aws logs create-log-group --log-group-name aws-waf-logs-chicago-invenio --tags project=chicago-invenio
aws logs put-retention-policy --log-group-name aws-waf-logs-chicago-invenio --retention-in-days 90
LOG_ARN=$(aws logs describe-log-groups --log-group-name-prefix aws-waf-logs-chicago-invenio \
  --query 'logGroups[0].arn' --output text | sed 's/:\*$//')
aws wafv2 put-logging-configuration --logging-configuration \
  "{\"ResourceArn\":\"$WEB_ACL_ARN\",\"LogDestinationConfigs\":[\"$LOG_ARN\"],
    \"RedactedFields\":[{\"SingleHeader\":{\"Name\":\"cookie\"}},{\"SingleHeader\":{\"Name\":\"authorization\"}}]}"
```

4. **Subscribe the distribution to Pro and attach the web ACL** (after the
   [root-domain split](#first-one-root-domain-per-distribution)) in the
   CloudFront console (distribution `E240LA3XOMZ4VT` → pricing plan). Choose the
   existing `chicago-invenio` web ACL. If the console offers "recommended
   protections", don't accept any blocking rules. Check that the plan accepts
   our ACL's rules as they are; if it doesn't, stop and review.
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

**Status: proposed (27 November 2026).** Do this before any WAF rule is
switched to Block.

The ALB's security group allows `0.0.0.0/0` on ports 80 and 443, and
`knowledge.uchicago.edu` loads if you connect straight to the ALB (tested on
27 November 2026 with `curl --connect-to`). Its DNS name is in this public
repository. Anyone using it skips CloudFront, which means skipping the WAF and
paying ALB data-out rates. Requests that arrive directly also reach the app
with a single `X-Forwarded-For` entry, so with `x_for: 2` they're recorded
under the ALB's IP. Very little traffic goes this way today (no ALB data-out
charge in October or November 2026), but once the WAF blocks, a published
way around it will get used.

Two layers, because each covers the other's gap:

1. **Network: only CloudFront's addresses can connect.** Use the AWS-managed
   prefix list `com.amazonaws.global.cloudfront.origin-facing` (`pl-b6a144df`
   in us-east-2; AWS's own ID, not account-specific). It counts as ~55 rules
   against the default quota of 60 inbound rules per security group, so only
   **one** port fits. The ALB therefore becomes HTTPS-only. That's fine: the
   distribution's origin protocol policy is `https-only`, and the HTTP-to-HTTPS
   redirect for visitors already happens at CloudFront.
2. **A secret header: only *our* distribution is accepted.** The prefix list
   admits every CloudFront distribution, including one anybody could create
   with our ALB as its origin. CloudFront adds a custom origin header with a
   secret value; an ALB listener rule forwards to the app only when it's
   present. Anything else gets the listener's default response (the controller
   creates a fixed 404 when no default backend is set; step 3 checks this).

The ALB is managed by the AWS Load Balancer Controller (v3.2.1) from Ingress
annotations. Its security group (`k8s-invenio-invenio-…`) would be reverted
if edited by hand, so every change goes through the Helm values. The secret
goes in `values-uchicago-private.yaml` (gitignored), never in this repo.

**Order matters.** Each step is harmless on its own, and `knowledge.uchicago.edu`
keeps working throughout as long as they're done in this order.

```bash
export AWS_PROFILE=<your-profile>
SECRET=$(openssl rand -hex 32)   # keep it: it goes in the private values file too

# 1. CloudFront sends the header (the ALB ignores it for now)
aws cloudfront get-distribution-config --id E240LA3XOMZ4VT --output json > /tmp/main.json
jq --arg s "$SECRET" '.DistributionConfig | .Origins.Items[0].CustomHeaders =
  {"Quantity":1,"Items":[{"HeaderName":"X-Origin-Verify","HeaderValue":$s}]}' /tmp/main.json > /tmp/main-new.json
diff <(jq -S .DistributionConfig /tmp/main.json) <(jq -S . /tmp/main-new.json)   # only CustomHeaders should differ
aws cloudfront update-distribution --id E240LA3XOMZ4VT --if-match $(jq -r .ETag /tmp/main.json) \
  --distribution-config file:///tmp/main-new.json --output json --query Distribution.Status
aws cloudfront wait distribution-deployed --id E240LA3XOMZ4VT
curl -s -o /dev/null -w '%{http_code}\n' https://knowledge.uchicago.edu/ping   # 200
```

2. **The ALB requires the header.** In `values-uchicago-private.yaml` (the
   condition is keyed by the backend service name, `invenio-web`):

   ```yaml
   ingress:
     annotations:
       alb.ingress.kubernetes.io/conditions.invenio-web: >-
         [{"field":"http-header","httpHeaderConfig":{"httpHeaderName":"X-Origin-Verify","values":["<SECRET>"]}}]
   ```

   Deploy with Helm. As always, diff `--dry-run=server` against
   `helm get manifest invenio` first; the release can differ from the repo. The
   only change should be this annotation on the Ingress. Then check:

   ```bash
   ALB=k8s-invenio-invenio-045be042be-95786982.us-east-2.elb.amazonaws.com
   curl -s -o /dev/null -w 'via CloudFront: %{http_code}\n' https://knowledge.uchicago.edu/ping            # 200
   curl -s -o /dev/null -w 'direct to ALB: %{http_code}\n' \
     --connect-to knowledge.uchicago.edu:443:$ALB:443 https://knowledge.uchicago.edu/ping                  # 404
   ```

   If the direct request still returns 200, look at the listener rules
   (`aws elbv2 describe-rules --listener-arn …`). The host rule must now carry
   the header condition.

3. **Only CloudFront can connect, HTTPS only.** In `values-uchicago.yaml`:

   ```yaml
   ingress:
     annotations:
       alb.ingress.kubernetes.io/listen-ports: '[{"HTTPS": 443}]'
       alb.ingress.kubernetes.io/security-group-prefix-lists: pl-b6a144df
       # remove alb.ingress.kubernetes.io/ssl-redirect (there's no HTTP listener any more)
   ```

   Deploy with Helm (same diff check first), then confirm that the managed
   security group has **only** the prefix list on 443, and no `0.0.0.0/0` or
   `::/0`. The controller docs say the `inbound-cidrs` defaults are dropped when
   prefix lists are set, but check it rather than trusting that:

   ```bash
   aws ec2 describe-security-groups --region us-east-2 \
     --filters Name=group-name,Values='k8s-invenio-invenio-*' \
     --query 'SecurityGroups[].IpPermissions[].{port:FromPort,cidr:IpRanges[].CidrIp,v6:Ipv6Ranges[].CidrIpv6,pl:PrefixListIds[].PrefixListId}'
   curl -s -o /dev/null -w '%{http_code}\n' https://knowledge.uchicago.edu/ping   # 200
   curl -s -o /dev/null -w '%{http_code}\n' -m 10 \
     --connect-to knowledge.uchicago.edu:443:$ALB:443 https://knowledge.uchicago.edu/ping   # 000 (timeout)
   ```

   If the rollout fails with a rule-quota error, the security group is still
   trying to hold both ports: check that the HTTP listener is gone.

Also re-run a test upload, a login and a file download through CloudFront.

**Unaffected:** ALB health checks (the ALB connects to the pods directly; the
pods' security group isn't changed), the web pods' own `/ping` probe
(in-pod), and the `uchicago.cottagelabs.com` redirect (it never reaches the
ALB). The Ingress rule for `uchicago.cottagelabs.com` and its
`INVENIO_TRUSTED_HOSTS` entry can be removed at the same time.

**Rotating the secret.** CloudFront allows only one value per header, but an
ALB condition accepts several. Add the new value to the condition's `values`
and deploy, switch CloudFront to the new value, then remove the old one.

**Rollback**, in reverse order: restore the HTTP listener and `ssl-redirect`,
and remove `security-group-prefix-lists`. Then remove the condition
annotation. Then remove the CloudFront header. Rolling back step 2 or 3
without step 1 is harmless.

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

**Status: proposed, not yet done (24 November 2026).**

CloudWatch costs ~$4.50/day (~$135/month). About $4.30 of that is
`CW:ObservationUsage`: the price of Container Insights **enhanced
observability**, which the `amazon-cloudwatch-observability` add-on turns on by
default. The agent's config in the cluster confirms it
(`kubectl -n amazon-cloudwatch get amazoncloudwatchagents cloudwatch-agent -o jsonpath='{.spec.config}'`
shows `"enhanced_container_insights":true`), and it also still collects
Application Signals. The `/aws/application-signals/data` log group stopped
receiving data after the 9 November 2026 change, but the agent is still set
up for it. APM now comes from Sentry
([aws-monitoring-and-alerting.md](aws-monitoring-and-alerting.md)).

### 1. Switch to standard Container Insights and turn off Application Signals

Standard Container Insights keeps the node, pod and namespace metrics and the
`ContainerInsights` namespace the alarms use. It drops the per-container
detail and the observation pricing. Its metrics are billed as custom metrics
instead, so the saving needs measuring. The estimate is ~$135 → ~$30–60/month.

The add-on's `agent.config` replaces the agent's whole config, so it has to
restate the cluster name. `--resolve-conflicts PRESERVE` keeps any manual
changes to the add-on's resources.

```bash
AWS_PROFILE=<your-profile> aws eks update-addon --region us-east-2 \
  --cluster-name chicago-invenio --addon-name amazon-cloudwatch-observability \
  --resolve-conflicts PRESERVE \
  --configuration-values '{
    "applicationSignals": {"enabled": false},
    "manager": {"applicationSignals": {"autoMonitor": {"monitorAllServices": false}}},
    "agent": {"config": {"logs": {"metrics_collected": {"kubernetes": {
      "cluster_name": "chicago-invenio", "enhanced_container_insights": false}}}}}
  }'
```

`containerLogs` (Fluent Bit) is left on, so application logs keep flowing to
`/aws/containerinsights/chicago-invenio/application`. The traffic analysis
depends on those logs.

**Check afterwards:**

- The agent config shows `"enhanced_container_insights":false` (command above),
  and the `cloudwatch-agent` pods restarted cleanly.
- Both Container Insights alarms still get data. `chicago-invenio-node-failure`
  uses `cluster_failed_node_count`, which standard mode publishes.
  `chicago-invenio-pod-crashlooping` queries `pod_number_of_container_restarts`
  by `ClusterName, Namespace`. Confirm it isn't stuck in `INSUFFICIENT_DATA`
  after an hour; if it is, rewrite the query against the dimensions standard
  mode does publish (`aws cloudwatch list-metrics --namespace ContainerInsights --metric-name pod_number_of_container_restarts`).
- Web pods aren't instrumented again (no `OTEL_*` env vars on `invenio-web`;
  see the uwsgi deadlock notes in [aws-monitoring-and-alerting.md](aws-monitoring-and-alerting.md)).
- After 7 days, compare the daily CloudWatch cost (query above, `DAILY`
  granularity). If `MetricMonitorUsage` comes back larger than expected, the
  fallback is to keep only Fluent Bit (`"containerInsights": {"enabled": false}`)
  and replace the node-failure alarm with EC2 status-check alarms.

**Rollback:** run the same command with `"enhanced_container_insights": true`.

### 2. Log retention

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

Follow-ups:

- ~~Late October 2026: check the EFS IA figures.~~ Done in the
  [November 2026 review](#november-2026-review): EFS fell from $216 to ~$74/month.
- Pending approval: [Pro plan and WAF](#moving-to-the-pro-plan-and-adding-a-waf),
  [restrict the ALB to CloudFront](#before-blocking-anything-accept-traffic-only-from-cloudfront) (before any Block rule),
  [CloudWatch changes](#cloudwatch), [import bucket](#import-bucket).
- About a month after the WAF starts blocking, re-run the
  [traffic analysis](../../scripts/traffic-analysis/README.md) and compare.
