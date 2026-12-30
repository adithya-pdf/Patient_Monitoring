# Live demo API rate limits

All POST requests to `/investigate`, `/handoff` and `/decision` share a
per-client sliding window. The default is 6 requests per 60 seconds. A limit
breach returns HTTP 429 with a `Retry-After` value in seconds. Health checks
remain available without a client bucket.

The existing generation limit remains 30 requests per hour across all clients,
with one generation at a time. A request must pass both limits to generate a
summary. A busy generation slot also returns 429. The per-client limiter can
count requests that later fail validation or encounter the shared limit.

## Configuration

Set these environment variables before starting the API. Values must be
positive integers except for the comma-separated proxy CIDRs.

| Variable | Default | Meaning |
| --- | --- | --- |
| `CLIENT_RATE_LIMIT` | 6 | Allowed POST requests per client per window |
| `CLIENT_RATE_WINDOW_SECONDS` | 60 | Sliding window in seconds |
| `CLIENT_RATE_MAX_CLIENTS` | 4096 | Maximum number of tracked client buckets |
| `TRUSTED_PROXY_CIDRS` | `127.0.0.1/32,::1/128` | Socket peers allowed to supply a forwarded IP |

The limiter stores timestamps and IP addresses in process memory. When the
bucket table is full, new clients receive 429 until expired buckets can be
reclaimed. Active buckets are not evicted to make space.

## Proxy trust and private backend

Bind Uvicorn to loopback and disable its own proxy-header rewriting so the
application receives the actual socket peer. The intended command is

```sh
python -m uvicorn live_api:app --host 127.0.0.1 --port 8502 --workers 1 --no-proxy-headers
```

Caddy should be the direct public TLS endpoint with its default
`reverse_proxy 127.0.0.1:8502` behavior. The app accepts a single
`X-Forwarded-For` IP literal only from a trusted socket peer. Untrusted
peers' headers are ignored. Malformed or multiple forwarded addresses from
trusted peers return 400. Requests from trusted peers without that header
share the peer's bucket. Do not expose port 8502 publicly or trust broad
networks. Local processes able to connect to the backend are trusted by this
loopback configuration.

If another proxy is placed in front of Caddy, review its trust configuration
and header handling before deployment. This implementation deliberately
rejects forwarded chains. See the
[Caddy reverse proxy documentation](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy).

## Limitations

IP addresses identify network peers, not individual users. People behind a
shared NAT share a bucket, and distributed clients can use multiple IPs.
The shared generation quota still bounds requests within one process.
Counters reset on restart and are not shared across workers or replicas.
Use a single worker for this demo. CORS controls browser access to responses
and does not authenticate callers. These limits do not replace authentication,
proxy-level body limits or protection against network floods.

## Local tests

From the repository root, using the existing project environment with FastAPI
and its test client dependencies available

```sh
python -m unittest discover -s tests
```

The tests use synthetic requests and do not call Gemini.
