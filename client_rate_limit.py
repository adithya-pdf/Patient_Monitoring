"""Bounded, process-local sliding-window limits for the demo API."""
import ipaddress
import math
import os
import threading
import time
from collections import deque


def parse_address(value):
    """Parse a single IP literal, including IPv4-mapped IPv6 addresses."""
    if not value or "%" in value:
        raise ValueError("Invalid client address")
    address = ipaddress.ip_address(value.strip())
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        return address.ipv4_mapped
    return address


def client_address(peer, forwarded_headers, trusted_proxies):
    """Trust one forwarded IP only from an explicitly trusted socket peer."""
    address = parse_address(peer)
    if not any(address in network for network in trusted_proxies):
        return str(address)
    if not forwarded_headers:
        # Local requests without a proxy share the peer's bucket.
        return str(address)
    if len(forwarded_headers) != 1 or "," in forwarded_headers[0]:
        raise ValueError("Expected one forwarded client IP")
    return str(parse_address(forwarded_headers[0]))


def positive_setting(name, default):
    value = int(os.getenv(name, str(default)))
    if value < 1:
        raise ValueError(f"{name} must be positive")
    return value


class ClientRateLimiter:
    def __init__(self, limit, window, max_clients, trusted_proxies, clock=time.monotonic):
        if min(limit, window, max_clients) < 1:
            raise ValueError("Rate limit settings must be positive")
        self.limit = limit
        self.window = window
        self.max_clients = max_clients
        self.trusted_proxies = tuple(ipaddress.ip_network(n) for n in trusted_proxies)
        self.clock = clock
        self.clients = {}
        self.lock = threading.Lock()

    @classmethod
    def from_environment(cls):
        proxies = os.getenv("TRUSTED_PROXY_CIDRS", "127.0.0.1/32,::1/128")
        return cls(
            positive_setting("CLIENT_RATE_LIMIT", 6),
            positive_setting("CLIENT_RATE_WINDOW_SECONDS", 60),
            positive_setting("CLIENT_RATE_MAX_CLIENTS", 4096),
            [item.strip() for item in proxies.split(",") if item.strip()],
        )

    def check(self, address):
        """Return None when allowed, or seconds until a retry may succeed."""
        with self.lock:
            now = self.clock()
            cutoff = now - self.window
            if address not in self.clients:
                if len(self.clients) >= self.max_clients:
                    # Keep active buckets intact to prevent churn bypasses.
                    expired = [key for key, times in self.clients.items()
                               if times[-1] <= cutoff]
                    for key in expired:
                        del self.clients[key]
                if len(self.clients) >= self.max_clients:
                    return self.window
                self.clients[address] = deque()
            times = self.clients[address]
            while times and times[0] <= cutoff:
                times.popleft()
            if len(times) >= self.limit:
                return max(1, math.ceil(times[0] + self.window - now))
            times.append(now)
            return None
