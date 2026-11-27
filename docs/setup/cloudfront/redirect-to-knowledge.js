// CloudFront Function (cloudfront-js-2.0), viewer request, on the small
// distribution that serves uchicago.cottagelabs.com. Redirects every request
// to the same path and query on knowledge.uchicago.edu without contacting the
// origin. 301 for GET/HEAD; 308 for other methods so API clients keep the
// method and body. See docs/setup/aws-cost-reductions.md.
function handler(event) {
  var req = event.request;
  var parts = [];
  for (var key in req.querystring) {
    var q = req.querystring[key];
    var values = q.multiValue ? q.multiValue : [q];
    for (var i = 0; i < values.length; i++) {
      parts.push(values[i].value === '' ? key : key + '=' + values[i].value);
    }
  }
  var location = 'https://knowledge.uchicago.edu' + req.uri + (parts.length ? '?' + parts.join('&') : '');
  var permanent = req.method === 'GET' || req.method === 'HEAD';
  return {
    statusCode: permanent ? 301 : 308,
    statusDescription: permanent ? 'Moved Permanently' : 'Permanent Redirect',
    headers: {
      location: { value: location },
      'cache-control': { value: 'max-age=86400' }
    }
  };
}
