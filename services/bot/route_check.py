"""Check the real client transport without a token, redirects or response logging."""

import time

import httpx

from .http_transport import telegram_http
from .telegram_transport import proxy_url


def main():
    start = time.monotonic()
    try:
        mode = "relay" if proxy_url().startswith("unix:") else "socks5h"
        request = httpx.Request("HEAD", "https://api.telegram.org/",
                                extensions={"timeout": httpx.Timeout(8.0, connect=6.0).as_dict()})
        with telegram_http() as transport:
            response = transport.handle_request(request)
            try:
                status = response.status_code
            finally:
                response.close()
        if type(status) is not int or status not in (200, 301, 302, 303, 307, 308):
            print("route=blocked stage=http")
            return 2
        print(f"route={mode} TLS=verified HTTP={status} elapsed_ms={int((time.monotonic()-start)*1000)}")
        return 0
    except (OSError, ValueError, httpx.HTTPError):
        print("route=blocked stage=proxy_or_tls")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
