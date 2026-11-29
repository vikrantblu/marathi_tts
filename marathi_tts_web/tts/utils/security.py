"""
Security utilities — URL validation, DNS-pinned safe HTTP fetch, path sanitization, upload checks.
"""
import ipaddress
import logging
import os
import re
import socket
import ssl
from urllib.parse import urljoin, urlparse, urlunsplit

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# URL validation & SSRF-safe HTTP fetch
# ---------------------------------------------------------------------------

# Blocked IP ranges: private, loopback, link-local, reserved, metadata
_BLOCKED_RANGES = [
    ipaddress.ip_network('10.0.0.0/8'),
    ipaddress.ip_network('172.16.0.0/12'),
    ipaddress.ip_network('192.168.0.0/16'),
    ipaddress.ip_network('127.0.0.0/8'),
    ipaddress.ip_network('169.254.0.0/16'),  # AWS/Azure/GCP metadata
    ipaddress.ip_network('::1/128'),
    ipaddress.ip_network('fc00::/7'),
    ipaddress.ip_network('fe80::/10'),
    ipaddress.ip_network('0.0.0.0/8'),
]


def _is_public_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True only if ip_obj is globally routable and not in any blocked range."""
    if not ip_obj.is_global:
        return False
    if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_reserved or ip_obj.is_link_local or ip_obj.is_multicast:
        return False
    for blocked in _BLOCKED_RANGES:
        if ip_obj in blocked:
            return False
    return True


def _resolve_public_ips(url: str) -> tuple[str, str, int, str, list[str]]:
    """Validate URL scheme/host and return (scheme, hostname, port, path_query, public_ips).

    Raises ValueError if the URL is invalid or resolves to any non-public IP.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ('http', 'https'):
        raise ValueError(f"Blocked URL scheme: {parsed.scheme}")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("URL credentials are not allowed")

    hostname = parsed.hostname
    if not hostname:
        raise ValueError("Missing hostname")

    port = parsed.port
    if port is None:
        port = 443 if parsed.scheme == 'https' else 80
    elif not (1 <= port <= 65535):
        raise ValueError("Invalid port")

    try:
        addr_info = socket.getaddrinfo(hostname, port, socket.AF_UNSPEC, socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError(f"DNS resolution failed for {hostname}: {exc}") from exc

    public_ips: list[str] = []
    for _fam, _type, _proto, _canon, sockaddr in addr_info:
        ip = ipaddress.ip_address(sockaddr[0])
        if not _is_public_ip(ip):
            raise ValueError(f"Blocked non-public IP {ip} for host {hostname}")
        ip_str = str(ip)
        if ip_str not in public_ips:
            public_ips.append(ip_str)

    if not public_ips:
        raise ValueError(f"No public IPs resolved for {hostname}")

    scheme = 'https' if parsed.scheme == 'https' else 'http'
    path = parsed.path or '/'
    request_uri = urlunsplit(('', '', path, parsed.query, ''))
    return scheme, hostname, port, request_uri, public_ips


def is_safe_url(url: str) -> bool:
    """Validate URL is safe for server-side fetch (anti-SSRF)."""
    try:
        _resolve_public_ips(url)
        return True
    except Exception as exc:
        logger.warning("Blocked or invalid URL %s: %s", url[:120], exc)
        return False


def is_abhyaskosh_host(url: str) -> bool:
    """Return True only when the parsed URL hostname is abhyaskosh.org or a subdomain."""
    try:
        host = (urlparse(url).hostname or '').lower().rstrip('.')
        return host == 'abhyaskosh.org' or host.endswith('.abhyaskosh.org')
    except Exception:
        return False


def extract_js_json_object(html: str, var_name: str) -> str | None:
    """Extract a JS `var <var_name> = {...};` JSON object in O(n) without backtracking."""
    marker = re.search(rf'\bvar\s+{re.escape(var_name)}\s*=\s*\{{', html)
    if not marker:
        return None
    start = marker.end() - 1
    depth = 0
    in_string = False
    quote_char = ''
    escaped = False
    n = len(html)

    for idx in range(start, n):
        ch = html[idx]
        if in_string:
            if escaped:
                escaped = False
            elif ch == '\\':
                escaped = True
            elif ch == quote_char:
                in_string = False
        else:
            if ch in ('"', "'"):
                in_string = True
                quote_char = ch
            elif ch == '{':
                depth += 1
            elif ch == '}':
                depth -= 1
                if depth == 0:
                    return html[start:idx + 1]
    return None


class _SafeHTTPResponse:
    """Minimal requests.Response-compatible wrapper over a DNS-pinned urllib3 response."""

    def __init__(self, status_code: int, headers: dict, content: bytes, url: str):
        self.status_code = status_code
        self.headers = headers
        self.content = content
        self.url = url
        self.encoding = self._detect_header_encoding()

    def _detect_header_encoding(self) -> str | None:
        ctype = self.headers.get('content-type') or self.headers.get('Content-Type') or ''
        match = re.search(r'charset=([^\s;]+)', ctype, flags=re.IGNORECASE)
        return match.group(1).strip('"\'') if match else None

    @property
    def apparent_encoding(self) -> str:
        return 'utf-8'

    @property
    def text(self) -> str:
        enc = self.encoding or 'utf-8'
        try:
            return self.content.decode(enc, errors='replace')
        except LookupError:
            return self.content.decode('utf-8', errors='replace')

    def raise_for_status(self) -> None:
        if 400 <= self.status_code < 600:
            import requests
            raise requests.HTTPError(f"HTTP {self.status_code} for {self.url}", response=self)


def safe_http_get(
    url: str,
    headers: dict | None = None,
    timeout: int = 20,
    max_redirects: int = 5,
) -> _SafeHTTPResponse:
    """Fetch a public HTTP/HTTPS URL via DNS-pinned urllib3 pools with verified redirects."""
    import certifi
    import requests
    import urllib3

    current_url = url
    for _ in range(max_redirects + 1):
        try:
            scheme, hostname, port, request_uri, public_ips = _resolve_public_ips(current_url)
        except ValueError as exc:
            raise requests.RequestException(str(exc)) from exc

        target_ip = public_ips[0]
        default_port = 443 if scheme == 'https' else 80
        host_header = hostname if port == default_port else f"{hostname}:{port}"

        req_headers = dict(headers or {})
        req_headers['Host'] = host_header

        if scheme == 'https':
            pool = urllib3.HTTPSConnectionPool(
                target_ip,
                port=port,
                timeout=timeout,
                retries=False,
                server_hostname=hostname,
                assert_hostname=hostname,
                cert_reqs='CERT_REQUIRED',
                ca_certs=certifi.where(),
                ssl_minimum_version=ssl.TLSVersion.TLSv1_2,
            )
        else:
            pool = urllib3.HTTPConnectionPool(
                target_ip,
                port=port,
                timeout=timeout,
                retries=False,
            )

        try:
            resp = pool.request('GET', request_uri, headers=req_headers, redirect=False)
            if resp.status in (301, 302, 303, 307, 308):
                location = resp.headers.get('location') or resp.headers.get('Location')
                if not location:
                    break
                current_url = urljoin(current_url, location)
                continue
            return _SafeHTTPResponse(
                status_code=resp.status,
                headers=dict(resp.headers),
                content=resp.data,
                url=current_url,
            )
        except urllib3.exceptions.HTTPError as exc:
            raise requests.RequestException(str(exc)) from exc
        finally:
            pool.close()

    raise requests.TooManyRedirects(f"Exceeded {max_redirects} redirects")


# ---------------------------------------------------------------------------
# Path sanitization
# ---------------------------------------------------------------------------

_UUID_RE = re.compile(r'^[a-f0-9\-]{1,64}$')
_SAFE_FILENAME_RE = re.compile(r'^[a-zA-Z0-9_\-\.]+$')


def is_safe_session_id(session_id: str) -> bool:
    """Validate session_id is a safe identifier (alphanumeric/UUID)."""
    return bool(_UUID_RE.match(session_id))


def is_safe_filename(name: str) -> bool:
    """Validate filename has no path traversal characters."""
    return bool(_SAFE_FILENAME_RE.match(name)) and '..' not in name


def is_path_within(filepath: str, base_dir: str) -> bool:
    """Check that resolved filepath stays within base_dir."""
    real_file = os.path.realpath(filepath)
    real_base = os.path.realpath(base_dir)
    return real_file.startswith(real_base + os.sep) or real_file == real_base


# ---------------------------------------------------------------------------
# Upload validation
# ---------------------------------------------------------------------------

# Magic byte signatures for allowed image formats
_IMAGE_SIGNATURES = {
    b'\xff\xd8\xff': 'image/jpeg',
    b'\x89PNG': 'image/png',
    b'BM': 'image/bmp',
}

MAX_IMAGE_UPLOAD_SIZE = 10 * 1024 * 1024  # 10 MB
MAX_PDF_UPLOAD_SIZE = 50 * 1024 * 1024    # 50 MB
MAX_AUDIO_UPLOAD_SIZE = 100 * 1024 * 1024  # 100 MB
MAX_TEXT_INPUT_LENGTH = 100_000            # characters


def validate_image_upload(file_obj) -> tuple[bool, str | None]:
    """Validate uploaded image. Returns (is_valid, error_message)."""
    if file_obj.size > MAX_IMAGE_UPLOAD_SIZE:
        return False, f'File too large (max {MAX_IMAGE_UPLOAD_SIZE // (1024*1024)} MB)'

    # Check magic bytes
    header = file_obj.read(4)
    file_obj.seek(0)
    for sig in _IMAGE_SIGNATURES:
        if header[:len(sig)] == sig:
            return True, None

    return False, 'Invalid image format — only JPEG, PNG, and BMP accepted'


def validate_pdf_upload(file_obj) -> tuple[bool, str | None]:
    """Validate uploaded PDF. Returns (is_valid, error_message)."""
    if file_obj.size > MAX_PDF_UPLOAD_SIZE:
        return False, f'File too large (max {MAX_PDF_UPLOAD_SIZE // (1024*1024)} MB)'

    header = file_obj.read(5)
    file_obj.seek(0)
    if not header.startswith(b'%PDF-'):
        return False, 'Invalid PDF file'

    return True, None


def validate_audio_upload(file_obj) -> tuple[bool, str | None]:
    """Validate uploaded audio. Returns (is_valid, error_message)."""
    if file_obj.size > MAX_AUDIO_UPLOAD_SIZE:
        return False, f'File too large (max {MAX_AUDIO_UPLOAD_SIZE // (1024*1024)} MB)'
    return True, None
