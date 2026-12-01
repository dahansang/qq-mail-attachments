import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from email.message import EmailMessage
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

import qq_big_attachments as big
import qq_mail_zip as app

URL = 'https://wx.mail.qq.com/ftn/download?func=3&key=test-file&code=12345678'


def metadata(data):
    return {'head': {'ret': 0}, 'body': {
        'name': '测试.docx', 'size': len(data),
        'url': 'https://wx.mail.qq.com/ftn/download?func=4&key=test-file',
        'md5': hashlib.md5(data).hexdigest(), 'sha': hashlib.sha1(data).hexdigest()}}


def fake_factory(info, payload):
    class Opener:
        def open(self, req, timeout):
            return io.BytesIO(json.dumps(info).encode() if not isinstance(req, str) else payload)
    return lambda *handlers: Opener()


class DownloadTests(unittest.TestCase):
    def test_verified_file_streams_and_temp_is_removed(self):
        payload = b'file-content' * 200000
        with big.download_attachment(URL, opener_factory=fake_factory(metadata(payload), payload)) as got:
            self.assertEqual(got.path.read_bytes(), payload)
            self.assertEqual(got.sha256, hashlib.sha256(payload).hexdigest())
            path = got.path
        self.assertFalse(path.exists())

    def test_corrupt_truncated_and_html_never_return_as_file(self):
        for data in (b'wrong size', b'123456', b'<html>login</html>'):
            with self.subTest(data=data), tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(big.DownloadError):
                    with big.download_attachment(URL, directory=tmp,
                            opener_factory=fake_factory(metadata(b'abcdef'), data)):
                        self.fail('Invalid payload must not be yielded')
                self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_expired_and_invalid_metadata(self):
        for info in ({'head': {'ret': -1}}, {}, {'head': {'ret': 0}, 'body': {'size': 'bad'}}):
            with self.subTest(info=info), self.assertRaises(big.DownloadError):
                with big.download_attachment(URL, opener_factory=fake_factory(info, b'')):
                    self.fail('Invalid info accepted')

    def test_retry_network_failure(self):
        payload = b'attachment'
        calls = []
        valid = fake_factory(metadata(payload), payload)
        class Failing:
            def open(self, *args, **kwargs):
                raise HTTPError(URL, 503, 'Unavailable', {}, None)
        def factory(*handlers):
            calls.append(1)
            return Failing() if len(calls) < 3 else valid(*handlers)
        with patch.object(big.time, 'sleep'), big.download_attachment(URL, opener_factory=factory) as got:
            self.assertEqual(got.path.read_bytes(), payload)
        self.assertEqual(len(calls), 3)

    def test_untrusted_download_target_rejected(self):
        for target in ('https://example.com/file', 'http://wx.mail.qq.com/file',
                       'https://wx.mail.qq.com.evil.test/file', 'https://127.0.0.1/file'):
            with self.subTest(target=target), self.assertRaises(big.DownloadError):
                big.checked_url(target)

    def test_links_and_normal_mail_footer(self):
        self.assertEqual(big.link_identity(URL), big.link_identity(URL + '&from=mail'))
        self.assertIsNone(big.link_identity('https://wx.mail.qq.com/home/index'))

    def test_dedup_and_error_reporting(self):
        m = EmailMessage()
        m['Subject'] = 'Test'
        m.set_content(URL + '\nhttps://wx.mail.qq.com/home/index')
        m.add_alternative(f'<a href="{URL}">file</a><a href="{URL}&from=mail">file</a>', subtype='html')
        report = {'附件': [], '失败': [], '待查看链接': []}
        with patch.object(app, 'download_attachment', side_effect=big.DownloadError('模拟链接过期')) as download:
            with zipfile.ZipFile(io.BytesIO(), 'w') as archive:
                app.save_message(m.as_bytes(), {}, archive, report, set())
                self.assertEqual(archive.namelist(), [])
        self.assertEqual(download.call_count, 1)
        self.assertEqual(len(report['失败']), 1)
        self.assertEqual(len(report['待查看链接'][0]['链接']), 1)
        self.assertEqual(len(report['未提取附件邮件']), 1)

    def test_ordinary_attachment_and_duplicate_filename_preserved(self):
        m = EmailMessage()
        m.set_content('No cloud links')
        m.add_attachment(b'one', maintype='application', subtype='octet-stream', filename='same.docx')
        m.add_attachment(b'two', maintype='application', subtype='octet-stream', filename='same.docx')
        report = {'附件': [], '失败': [], '待查看链接': []}
        with zipfile.ZipFile(io.BytesIO(), 'w') as archive:
            app.save_message(m.as_bytes(), {}, archive, report, set())
            self.assertEqual(set(archive.namelist()), {'附件/same.docx', '附件/same (2).docx'})
            self.assertEqual(archive.read('附件/same (2).docx'), b'two')
        self.assertEqual(len(report['附件']), 2)
        self.assertFalse(report['失败'])


if __name__ == '__main__':
    unittest.main()
