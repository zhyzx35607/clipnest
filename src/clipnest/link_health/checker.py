from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


def check_url_accessibility(url: str, timeout: float = 5.0) -> dict[str, object]:
    """Check an HTTP(S) URL without downloading its response body."""
    try:
        parsed_url = urlsplit(url)
        if parsed_url.scheme.lower() not in {"http", "https"} or not parsed_url.netloc:
            return {
                "accessible": False,
                "status_code": None,
                "error": "仅支持有效的 HTTP 或 HTTPS 链接",
            }

        request = Request(url, method="GET")
        with urlopen(request, timeout=timeout) as response:
            status_code = response.status
        return {
            "accessible": 200 <= status_code < 400,
            "status_code": status_code,
            "error": None if 200 <= status_code < 400 else f"HTTP 请求失败（状态码 {status_code}）",
        }
    except HTTPError as error:
        accessible = 200 <= error.code < 400
        return {
            "accessible": accessible,
            "status_code": error.code,
            "error": None if accessible else f"HTTP 请求失败（状态码 {error.code}）",
        }
    except (URLError, TimeoutError, OSError, ValueError):
        return {
            "accessible": False,
            "status_code": None,
            "error": "无法连接到该链接，请检查网络或稍后重试",
        }
