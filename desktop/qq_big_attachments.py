"""Download QQ shared attachments with an isolated, in-memory cookie session."""
import hashlib
import http.cookiejar
from http.client import HTTPException
import json
import re
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPCookieProcessor, HTTPRedirectHandler, Request, build_opener


class DownloadError(ValueError):
    pass


def link_identity(url):
    """Use the file key, not the full URL, to deduplicate HTML/plain variants."""
    try:
        p = urlsplit(url)
        if p.scheme not in ('http', 'https') or p.hostname not in ('wx.mail.qq.com', 'mail.qq.com'):
            return None
        if p.username or p.password or p.port not in (None, 80, 443):
            return None
        if p.path not in ('/ftn/download', '/cgi-bin/ftnExs_download', '/s'):
            return None
        q = parse_qs(p.query)
        key = q.get('key', q.get('k', ['']))[0]
        code = q.get('code', [''])[0]
        if not key:
            return None
        return key, code
    except ValueError:
        return None


def checked_url(url):
    p = urlsplit(url)
    host = (p.hostname or '').lower()
    if (p.scheme != 'https' or p.username or p.password or p.port not in (None, 443)
            or not (host in ('wx.mail.qq.com', 'mail.qq.com', 'ftn.qq.com')
                    or host.endswith('.ftn.qq.com'))):
        raise DownloadError('服务器返回了不支持的下载地址')
    return url


class QQRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        checked_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@dataclass
class DownloadedFile:
    path: Path
    name: str
    size: int
    sha256: str


def _retrieve(url, path, progress, opener_factory=None):
    identity = link_identity(url)
    if identity is None:
        raise DownloadError('不是支持的 QQ 超大附件链接')
    key, code = identity
    endpoint = '/ftn/download' if code else '/s'
    params = {'f': 'json', 'func': 3, 'key': key, 'code': code} if code else {'f': 'json', 'k': key}
    jar = http.cookiejar.CookieJar()
    # CookieProcessor processes Set-Cookie on 302 responses before redirecting.
    opener = (opener_factory or build_opener)(QQRedirect(), HTTPCookieProcessor(jar))
    opener.addheaders = [('User-Agent', 'Mozilla/5.0'), ('Referer', 'https://wx.mail.qq.com/')]
    req = Request('https://wx.mail.qq.com' + endpoint, data=urlencode(params).encode('ascii'))
    with opener.open(req, timeout=35) as response:
        raw = response.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024:
        raise DownloadError('附件信息响应过大')
    try:
        info = json.loads(raw)
        if info.get('head', {}).get('ret') != 0:
            raise DownloadError('QQ 未提供文件信息，链接可能失效或需要网页验证')
        body = info['body']
        name = body['name']
        size = int(body['size'])
        target = checked_url(body['url'])
        md5_expected = body.get('md5', '').lower()
        sha1_expected = body.get('sha', '').lower()
        if not isinstance(name, str) or not name or size < 0:
            raise DownloadError('附件信息不完整')
        if not re.fullmatch('[a-f0-9]{32}', md5_expected):
            raise DownloadError('服务器未提供有效的文件校验值')
    except DownloadError:
        raise
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise DownloadError('无法解析 QQ 附件信息') from error

    cookie_name, cookie_value = body.get('cookie_name'), body.get('cookie_value')
    if cookie_name and cookie_value:
        jar.set_cookie(http.cookiejar.Cookie(
            0, cookie_name, cookie_value, None, False, urlsplit(target).hostname,
            False, False, '/', True, True, None, True, None, None, {}, False))
    md5 = hashlib.md5()
    sha1 = hashlib.sha1()
    sha256 = hashlib.sha256()
    total = 0
    with opener.open(target, timeout=35) as response, path.open('wb') as output:
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > size:
                raise DownloadError('下载内容大于声明的文件大小')
            output.write(chunk)
            md5.update(chunk)
            sha1.update(chunk)
            sha256.update(chunk)
            progress(f'正在下载超大附件：{name}（{total:,}/{size:,} 字节）')
    if total != size or md5.hexdigest() != md5_expected:
        raise DownloadError('附件大小或 MD5 校验失败，未写入压缩包')
    if re.fullmatch('[a-f0-9]{40}', sha1_expected) and sha1.hexdigest() != sha1_expected:
        raise DownloadError('附件 SHA1 校验失败，未写入压缩包')
    return DownloadedFile(path, name, size, sha256.hexdigest())


@contextmanager
def download_attachment(url, directory=None, progress=lambda text: None, opener_factory=None):
    """Stage and verify first; never add partial downloads or HTML errors to ZIP."""
    with tempfile.TemporaryDirectory(prefix='.qq-download-', dir=directory) as temp:
        path = Path(temp) / 'payload'
        for attempt in range(3):
            try:
                result = _retrieve(url, path, progress, opener_factory)
                break
            except (HTTPError, URLError, TimeoutError, ConnectionError, HTTPException) as error:
                if attempt == 2:
                    code = f' HTTP {error.code}' if isinstance(error, HTTPError) else ''
                    raise DownloadError(f'超大附件下载失败{code}，已重试 2 次') from None
                progress(f'下载连接失败，正在重试（{attempt + 1}/2）…')
                time.sleep(0.5 * (attempt + 1))
        yield result
