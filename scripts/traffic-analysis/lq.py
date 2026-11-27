"""Run a CloudWatch Logs Insights query against the cluster's application logs (read-only).

Usage: AWS_PROFILE=<profile> python3 lq.py DAYS_AGO_START DAYS_AGO_END 'QUERY' [OUT.json]

Prints the query statistics (including bytes scanned: Logs Insights costs
$0.005/GB scanned, so a 28-day query over the web logs costs about $0.08) and up
to 60 result rows, and saves all rows (max 10,000) to OUT.json if given.
"""
import json, sys, time
import boto3

GROUP = "/aws/containerinsights/chicago-invenio/application"
c = boto3.Session(region_name="us-east-2").client("logs")
now = int(time.time())
start, end = now - int(float(sys.argv[1]) * 86400), now - int(float(sys.argv[2]) * 86400)
q = c.start_query(logGroupName=GROUP, startTime=start, endTime=end, queryString=sys.argv[3], limit=10000)["queryId"]
while True:
    r = c.get_query_results(queryId=q)
    if r["status"] in ("Complete", "Failed", "Cancelled", "Timeout"):
        break
    time.sleep(3)
rows = [{f["field"]: f["value"] for f in row if f["field"] != "@ptr"} for row in r["results"]]
print(r["status"], r["statistics"], file=sys.stderr)
if len(sys.argv) > 4:
    json.dump(rows, open(sys.argv[4], "w"))
for row in rows[:60]:
    print(" | ".join(str(v)[:150] for v in row.values()))
