#!/usr/bin/env bash
# Download the IP ranges that crawler operators and cloud providers publish.
# Usage: fetch-ranges.sh WORKDIR   (writes WORKDIR/ranges/*.json)
set -u
out="${1:?WORKDIR}/ranges"; mkdir -p "$out"
while read -r name url; do
  curl -sfL -m 30 -o "$out/$name.json" "$url" && echo "ok   $name" || echo "FAIL $name ($url)"
done <<'LIST'
google_bot https://developers.google.com/static/search/apis/ipranges/googlebot.json
google_special https://developers.google.com/static/search/apis/ipranges/special-crawlers.json
google_userfetch https://developers.google.com/static/search/apis/ipranges/user-triggered-fetchers.json
google_userfetch2 https://developers.google.com/static/search/apis/ipranges/user-triggered-fetchers-google.json
bing https://www.bing.com/toolbox/bingbot.json
openai_gptbot https://openai.com/gptbot.json
openai_search https://openai.com/searchbot.json
openai_chatgptuser https://openai.com/chatgpt-user.json
perplexity_bot https://www.perplexity.ai/perplexitybot.json
perplexity_user https://www.perplexity.ai/perplexity-user.json
applebot https://search.developer.apple.com/applebot.json
commoncrawl https://index.commoncrawl.org/ccbot.json
aws https://ip-ranges.amazonaws.com/ip-ranges.json
gcp https://www.gstatic.com/ipranges/cloud.json
LIST
