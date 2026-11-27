"""Group client IPs by source: published crawler ranges, cloud ranges, and prefixes found with whois.

Usage: python3 -I classify.py WORKDIR
Reads WORKDIR/ranges/*.json (from fetch-ranges.sh), WORKDIR/total.json, and the per-IP
results WORKDIR/ip_bytes.json and WORKDIR/ip_reqs.json (see README.md). Writes WORKDIR/classified.json.
"""
import ipaddress, json, os, sys
from collections import defaultdict

D = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
R = os.path.join(D, "ranges")


def prefixes(fn):
    d = json.load(open(os.path.join(R, fn)))
    out = []
    for p in d.get("prefixes", []):
        for k in ("ipv4Prefix", "ipv6Prefix", "ip_prefix", "ipv6_prefix"):
            if k in p:
                out.append(ipaddress.ip_network(p[k], strict=False))
    return out


# Order matters: specific crawler lists before generic clouds.
NETS = []
def add(label, nets):
    NETS.extend((n, label) for n in nets)

add("Search: Google (Googlebot etc.)", prefixes("google_bot.json") + prefixes("google_special.json"))
add("Google user-triggered fetchers", prefixes("google_userfetch.json") + prefixes("google_userfetch2.json"))
add("Search: Bing", prefixes("bing.json"))
add("AI: OpenAI GPTBot (training)", prefixes("openai_gptbot.json"))
add("AI: OpenAI search/ChatGPT-User", prefixes("openai_search.json") + prefixes("openai_chatgptuser.json"))
add("AI: Perplexity", prefixes("perplexity_bot.json") + prefixes("perplexity_user.json"))
add("Search: Applebot", prefixes("applebot.json"))
add("AI dataset: Common Crawl (CCBot)", prefixes("commoncrawl.json"))
manual = {
    "AI: Anthropic ClaudeBot": ["216.73.216.0/22"],
    "AI/Social: Meta crawlers": ["2a03:2880::/32", "57.141.0.0/16", "31.13.64.0/18", "66.220.144.0/20", "69.63.176.0/20", "69.171.224.0/19", "173.252.64.0/18"],
    "Search: Yandex": ["77.88.0.0/18", "5.255.192.0/18", "213.180.192.0/19", "87.250.224.0/19", "95.108.128.0/17"],
    "University of Chicago": ["128.135.0.0/16", "205.208.0.0/17"],
}
for k, v in manual.items():
    add(k, [ipaddress.ip_network(x) for x in v])

# Hosting / cloud providers (not a published crawler): treat as automated.
cloud = []
for p in json.load(open(os.path.join(R, "aws.json")))["prefixes"]:
    cloud.append((ipaddress.ip_network(p["ip_prefix"]), "Cloud/hosting: AWS (unidentified)"))
for p in json.load(open(os.path.join(R, "aws.json")))["ipv6_prefixes"]:
    cloud.append((ipaddress.ip_network(p["ipv6_prefix"]), "Cloud/hosting: AWS (unidentified)"))
for p in json.load(open(os.path.join(R, "gcp.json")))["prefixes"]:
    n = p.get("ipv4Prefix") or p.get("ipv6Prefix")
    cloud.append((ipaddress.ip_network(n), "Cloud/hosting: Google Cloud (unidentified)"))
# From whois of the heaviest IPs.
hosting = {
    "Cloud/hosting: Zenlayer": ["2602:ffe4::/32", "156.59.0.0/16"],
    "Cloud/hosting: Tencent/Aceville (SG)": ["43.128.0.0/10"],
    "Cloud/hosting: Alibaba": ["43.96.0.0/11", "8.208.0.0/12", "47.74.0.0/15", "47.235.0.0/16", "47.236.0.0/14"],
    "Cloud/hosting: Microsoft Azure": ["20.0.0.0/8", "4.0.0.0/9", "40.64.0.0/10", "52.224.0.0/11", "172.160.0.0/11"],
    "Cloud/hosting: Hetzner": ["136.243.0.0/16", "88.198.0.0/16", "78.46.0.0/15", "5.9.0.0/16", "65.21.0.0/16", "95.216.0.0/16", "2a01:4f8::/32", "2a01:4f9::/32"],
    "Cloud/hosting: other datacenter": ["74.7.0.0/16", "66.97.112.0/20", "64.70.112.0/20", "149.51.0.0/16", "38.124.0.0/16", "152.236.0.0/16", "179.253.0.0/16", "94.26.0.0/16"],
}
for k, v in hosting.items():
    cloud.extend((ipaddress.ip_network(x), k) for x in v)
NETS.extend(cloud)


def classify(ip):
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return "unparseable"
    for n, label in NETS:
        if a.version == n.version and a in n:
            return label
    return "Other (residential/ISP/unknown)"


if __name__ == "__main__":
    total = json.load(open(os.path.join(D, "total.json")))[0]
    TR, TB = int(total["reqs"]), int(total["b"])
    agg = defaultdict(lambda: [0, 0, 0])
    seen = {}
    for fn in ("ip_bytes.json", "ip_reqs.json"):
        for r in json.load(open(os.path.join(D, fn))):
            seen[r["ip"]] = (int(r["reqs"]), int(r["b"]))
    for ip, (q, b) in seen.items():
        a = agg[classify(ip)]
        a[0] += q; a[1] += b; a[2] += 1
    cr = sum(v[0] for v in agg.values()); cb = sum(v[1] for v in agg.values())
    agg["Long tail (IPs outside top ~10k; mostly 1-20 reqs each)"] = [TR - cr, TB - cb, int(total["ips"]) - len(seen)]
    out = []
    print(f"{'category':58} {'reqs%':>6} {'bytes%':>7} {'GB':>7} {'IPs':>8}")
    for k, (q, b, n) in sorted(agg.items(), key=lambda kv: -kv[1][1]):
        print(f"{k:58} {q/TR:6.1%} {b/TB:7.1%} {b/1e9:7.0f} {n:8}")
        out.append({"cat": k, "reqs": q, "bytes": b, "ips": n})
    json.dump({"total_reqs": TR, "total_bytes": TB, "total_ips": int(total["ips"]), "cats": out}, open(os.path.join(D, "classified.json"), "w"))
