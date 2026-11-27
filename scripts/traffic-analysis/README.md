# Traffic analysis

Scripts used for [docs/investigation/bot-traffic-2026-11.md](../../docs/investigation/bot-traffic-2026-11.md).
They only read data: CloudWatch Logs Insights queries over the uwsgi request logs,
plus public IP range lists.

The uwsgi log lines record the `X-Forwarded-For` chain, path, status and bytes,
but **not the user-agent**:

```
[pid: 30219|app: 0|req: 385/13586] 203.0.113.7, 15.158.229.99 () {60 vars in 1507 bytes} [Tue Nov 24 09:16:07 2026] GET /records/abcd-1234 => generated 78698 bytes in 873 msecs (HTTP/1.1 200) ...
```

The first address is the visitor (the second is CloudFront). Logs start on
25 August 2026, when Container Insights was installed. The log group has no
retention limit unless one has been set since (see
[aws-cost-reductions.md](../../docs/setup/aws-cost-reductions.md#cloudwatch)).

Logs Insights costs $0.005 per GB scanned. 28 days of logs is about 15 GB, so
each 28-day query costs about $0.08.

## Steps

```bash
export AWS_PROFILE=<your-profile>
W=traffic-work; mkdir -p $W     # gitignored
scripts/traffic-analysis/fetch-ranges.sh $W

# The parse/filter prefix shared by the queries below
P='filter kubernetes.container_name="web" and log like /=> generated/
| parse log /\] (?<ip>[0-9a-f\.:]+)[, ].*\] (?<method>[A-Z]+) (?<path>\S+) => generated (?<bytes>\d+) bytes/
| filter ispresent(ip) and ip not like /^192\.168\./'

# Totals for the last 28 days
python3 scripts/traffic-analysis/lq.py 28 0 "$P | stats count(*) as reqs, sum(bytes) as b, count_distinct(ip) as ips" $W/total.json
# The 10,000 heaviest IPs by bytes, and by requests (Logs Insights returns at most 10,000 rows)
python3 scripts/traffic-analysis/lq.py 28 0 "$P | stats count(*) as reqs, sum(bytes) as b by ip | sort b desc | limit 10000" $W/ip_bytes.json
python3 scripts/traffic-analysis/lq.py 28 0 "$P | stats count(*) as reqs, sum(bytes) as b by ip | sort reqs desc | limit 10000" $W/ip_reqs.json
python3 -I scripts/traffic-analysis/classify.py $W

# Daily trend (requests, GB, distinct IPs, campus requests)
python3 scripts/traffic-analysis/lq.py 92 0 "$P | fields ip like /^128\.135\./ as uc
| stats count(*) as reqs, sum(bytes)/1000000000 as gb, count_distinct(ip) as ips, sum(uc) as uc_reqs by bin(1d) as day | sort day asc" $W/daily.json

# Peak requests per IP in 5-minute windows (for choosing WAF rate limits)
python3 scripts/traffic-analysis/lq.py 7 0 "$P | stats count(*) as n by ip, bin(5m) | sort n desc | limit 50"
```

`classify.py` checks the published crawler lists first, then cloud provider
ranges, then a few hosting prefixes found with `whois` for the heaviest IPs in
November 2026. Add to those lists if new heavy sources appear:
`whois <ip> | grep -iE '^(OrgName|org-name|descr|netname):'`.
IPs outside the 10,000 heaviest are reported as one "long tail" row.

Note that some crawlers run on cloud providers: PerplexityBot, for example,
uses AWS addresses (18.97.9.96–103), and GPTBot uses Azure. Those are only
labelled correctly because the published lists are checked first.

## Usage statistics in OpenSearch

invenio-stats drops clients on the COUNTER robots list before indexing (`is_robot`
is never `true`), so these counts are what's left after the user-agent filter:

```bash
kubectl --context chicago-invenio -n invenio exec -i invenio-opensearch-master-0 -c opensearch -- \
  curl -s -H 'Content-Type: application/json' \
  'localhost:9200/chicago-invenio-events-stats-record-view-*/_search?size=0' -d '{
   "aggs":{"m":{"date_histogram":{"field":"timestamp","calendar_interval":"month"},
     "aggs":{"visitors":{"cardinality":{"field":"visitor_id"}}}}}}'
```

Use `events-stats-file-download-*` for downloads. Events before June 2026 were
migrated from the previous system, so views and downloads are identical and
can't be compared with later months.
