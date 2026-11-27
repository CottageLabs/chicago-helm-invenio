# Bot and AI traffic, November 2026

Asked: has bot or AI traffic to the site increased? Short answer: yes. Traffic
roughly doubled between September and November 2026. Crawlers that identify
themselves are a modest share. Most of the growth is automated traffic that
doesn't identify itself, from cloud addresses and from very large numbers of
home-broadband addresses.

How to re-run the analysis: [scripts/traffic-analysis/](../../scripts/traffic-analysis/README.md).

## Trend

Data sent to visitors per month (AWS billing usage: ALB data transfer out, plus
CloudFront from 25 September):

| Month (2026) | TB |
|---|---|
| June | 1.37 |
| July | 2.41 |
| August | 1.90 |
| September | 1.82 |
| October | 3.25 |
| November | 3.73 in 23 days, ~4.9 projected |

Daily averages per week, from the uwsgi logs:

| Week starting | Requests/day | GB/day | Distinct IPs/day | Campus (128.135/16) requests/day |
|---|---|---|---|---|
| 31 Aug | 149,456 | 126 | 50,757 | 4,797 |
| 14 Sep | 114,823 | 99 | 31,822 | 1,240 |
| 28 Sep | 123,653 | 94 | 35,206 | 2,802 |
| 12 Oct | 232,832 | 167 | 69,902 | 2,792 |
| 26 Oct | 160,856 | 112 | 57,834 | 2,042 |
| 2 Nov | 277,039 | 212 | 90,947 | 4,786 |
| 9 Nov | 234,675 | 166 | 87,491 | 7,603 |
| 16 Nov | 200,643 | 213 | 61,578 | 2,248 |

## Sources, 28 days to 24 November 2026

6.16M requests, 5.06 TB, 1.40M distinct IPs.

| Source | Data | Requests |
|---|---|---|
| Home broadband / ISP, IPs outside the 10,000 heaviest (1.38M IPs) | 37.8% | 59.1% |
| Home broadband / ISP, among the 10,000 heaviest | 25.6% | 13.4% |
| Unidentified cloud/datacenter (AWS 10.2%, Zenlayer 3.7%, Tencent 3.3%, GCP 2.6%, others) | 22.1% | 15.4% |
| Declared AI crawlers (Perplexity 3.4%, Meta 2.6%, OpenAI 0.8%, Anthropic 0.2%, Common Crawl 0.1%) | 7.1% | 4.2% |
| Search engines (Google 3.1%, Bing 2.1%, Apple 1.3%, Yandex, Google user-triggered) | 6.6% | 5.9% |
| University of Chicago campus | 0.8% | 2.0% |

Signs that much of the home-broadband traffic is automated (residential proxy
networks):

- 1.4M distinct IPs in 28 days, most with only a handful of requests each.
- Heavy traffic to `/search` and `/api`, which robots.txt disallows.
- Impossible search parameters (`p=471074907`, `s=474394112`); about 1 in 6
  `/search` requests in a 40-minute sample.
- About 14% of requests use Invenio v1 URLs (`/record/2730?ln=en`); 59% of
  those redirect (301) and 41% return 404.
- In the same sample, about two-thirds of home-broadband IPs fetched HTML pages
  without the follow-up `/api` requests a browser makes. This is indicative only.

Peak per-IP rates (7 days): the busiest campus IPs reach about 225 requests in
5 minutes (staff working in the deposit UI). Only about 10 outside IPs exceed
300, the highest being 1,579. A per-IP rate limit therefore only catches
bursts; it does nothing about the long tail.

## Usage statistics

invenio-stats drops clients on the COUNTER robots list before indexing (`is_robot`
is never `true` in the event indices), so undeclared bots are counted as human
use:

| Month (2026) | Record views | File downloads |
|---|---|---|
| June (InvenioRDM launch) | 160,424 | 150,840 |
| July | 281,715 | 274,040 |
| August | 320,133 | 232,322 |
| September | 470,315 | 267,017 |
| October | 742,919 | 382,639 |
| November (1–24) | 575,209 | 450,524 |

Unique visitors are understated before 25 September (fixed by
`INVENIO_PROXYFIX_CONFIG`, see
[aws-cost-reductions.md](../setup/aws-cost-reductions.md#correct-visitor-ip-addresses)).
Events before June 2026 were migrated (views and downloads are identical).

## Limits

- No user-agent in the uwsgi logs, so undeclared traffic can't be attributed.
  The WAF logs planned in
  [aws-cost-reductions.md](../setup/aws-cost-reductions.md#moving-to-the-pro-plan-and-adding-a-waf)
  include headers, which fixes this.
- Request logs start on 25 August 2026.
- Only the 10,000 heaviest IPs are classified individually.

## Effect on cost

Data transfer is the main way bot traffic costs money: about $0.085/GB on
CloudFront pay-as-you-go beyond the free 1 TB. It also keeps the web
autoscaler at its maximum (6 pods) and adds ALB LCU charges. See
[aws-cost-reductions.md](../setup/aws-cost-reductions.md#november-2026-review).
