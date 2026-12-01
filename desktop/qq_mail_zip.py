import base64
import html
import imaplib
import json
import os
import queue
import re
import ssl
import tempfile
import threading
import tkinter as tk
import zipfile
from datetime import date, datetime, timedelta, timezone
from email import policy
from email.parser import BytesParser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from urllib.parse import urlsplit
from qq_big_attachments import download_attachment, link_identity, DownloadError

BEIJING = timezone(timedelta(hours=8))
MONTHS = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()
LIST_LINE = re.compile(rb'^\(([^)]*)\) (?:NIL|"[^"]*") (.+)$')
INTERNAL_DATE = re.compile(rb'INTERNALDATE " *(\d{1,2})-([A-Za-z]{3})-(\d{4}) (\d\d):(\d\d):(\d\d) ([+-])(\d\d)(\d\d)"')
QQ_LINK = re.compile(r'https?://[^\s<>"\']+', re.I)


def imap_date(day):
    return f'{day.day:02d}-{MONTHS[day.month - 1]}-{day.year:04d}'


def received_at(metadata):
    match = INTERNAL_DATE.search(metadata)
    if not match:
        raise ValueError('服务器未返回有效的收件时间')
    day, month, year, hour, minute, second, sign, tz_hour, tz_minute = match.groups()
    offset = timedelta(hours=int(tz_hour), minutes=int(tz_minute))
    if sign == b'-':
        offset = -offset
    return datetime(int(year), MONTHS.index(month.decode().title()) + 1, int(day),
                    int(hour), int(minute), int(second), tzinfo=timezone(offset)).astimezone(BEIJING)


def require_ok(response, action):
    status, data = response
    if status != 'OK':
        raise ValueError(f'{action}失败（{status}）')
    return data


def folders(client, all_folders):
    if not all_folders:
        yield b'INBOX'
        return
    seen = {b'INBOX'}
    yield b'INBOX'
    for entry in require_ok(client.list(), '读取文件夹列表'):
        if entry is None:
            continue
        if isinstance(entry, tuple):
            line, literal = entry
            match = LIST_LINE.fullmatch(line)
            if not match or not re.fullmatch(rb'\{\d+\}', match[2]):
                raise ValueError('无法解析邮箱文件夹列表')
            name = b'"' + literal.replace(b'\\', b'\\\\').replace(b'"', b'\\"') + b'"'
        else:
            if not entry:
                continue
            match = LIST_LINE.fullmatch(entry)
            if not match:
                raise ValueError('无法解析邮箱文件夹列表')
            name = match[2]
        flags = set(match[1].lower().split())
        if flags & {b'\\noselect', b'\\nonexistent', b'\\sent', b'\\drafts', b'\\trash', b'\\junk'}:
            continue
        if name.strip(b'"').upper() == b'INBOX' or name in seen:
            continue
        seen.add(name)
        yield name


def folder_label(name):
    label = name.strip(b'"').decode('ascii', 'replace')
    return re.sub(r'&([A-Za-z0-9+,]*)-', lambda m: (
        base64.b64decode(m[1].replace(',', '/') + '=' * (-len(m[1]) % 4))
        .decode('utf-16-be', errors='replace') if m[1] else '&'), label)


def unique_name(original, used):
    name = original.replace('\\', '/').rsplit('/', 1)[-1]
    name = re.sub(r'[<>:"|?*\x00-\x1f]', '_', name).strip(' .') or '附件'
    if re.match(r'^(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)', name, re.I):
        name = '_' + name
    stem, ext = os.path.splitext(name)
    stem = stem.encode('utf-8', 'replace')[:160].decode('utf-8', 'ignore')
    ext = ext.encode('utf-8', 'replace')[:40].decode('utf-8', 'ignore')
    name = stem + ext
    number = 2
    while name.casefold() in used:
        name = f'{stem} ({number}){ext}'
        number += 1
    used.add(name.casefold())
    return '附件/' + name


def save_message(raw, source, archive, report, used, progress=lambda text: None):
    message = BytesParser(policy=policy.default).parsebytes(raw)
    source.update(主题=str(message.get('Subject', '')), 发件人=str(message.get('From', '')))
    audit = dict(source, 附件数=0, MIME部件=[])
    report.setdefault('邮件核对', []).append(audit)
    pending_links = set()
    automatic_links = {}
    parts = [message]
    while parts:
        part = parts.pop()
        original = part.get_filename()
        audit['MIME部件'].append({'类型': part.get_content_type(), '文件名': original, '处置': part.get_content_disposition(), '缺陷': [type(d).__name__ for d in part.defects]})
        if original is not None or part.get_content_disposition() == 'attachment':
            original = original or ('邮件.eml' if part.get_content_type() == 'message/rfc822' else '未命名附件')
            payload = part.get_payload(decode=True)
            if payload is None and part.get_content_type() == 'message/rfc822' and part.is_multipart():
                payload = part.get_payload(0).as_bytes(policy=policy.SMTP)
            if payload is None and part.is_multipart():
                payload = part.as_bytes(policy=policy.SMTP)
            if payload is None or any(type(defect).__name__.startswith('InvalidBase64') for defect in part.defects):
                report['失败'].append(dict(source, 附件=original, 原因='无法解码附件'))
                continue
            path = unique_name(original, used)
            archive.writestr(path, payload)
            audit['附件数'] += 1
            report['附件'].append(dict(source, 原文件名=original, 压缩包路径=path, 字节数=len(payload), 来源='普通附件'))
        elif part.is_multipart():
            parts.extend(reversed(list(part.iter_parts())))
        elif part.get_content_type() in ('text/plain', 'text/html'):
            body = part.get_payload(decode=True) or b''
            try:
                text = body.decode(part.get_content_charset() or 'utf-8', 'replace')
            except LookupError:
                text = body.decode('utf-8', 'replace')
            for url in QQ_LINK.findall(html.unescape(text)):
                try:
                    parsed = urlsplit(url)
                    host = (parsed.hostname or '').lower()
                except ValueError:
                    continue
                identity = link_identity(url)
                if identity is not None:
                    automatic_links.setdefault(identity, url)
                elif host == 'ftn.qq.com' or host.endswith('.ftn.qq.com') or host in {
                    'pan.baidu.com', 'pan.quark.cn',
                    'www.aliyundrive.com', 'www.alipan.com', 'share.weiyun.com', 'url.cn'
                } or (host in {'wx.mail.qq.com', 'mail.qq.com', 'exmail.qq.com'}
                      and (parsed.path.startswith('/ftn/') or parsed.path.startswith('/cgi-bin/ftn')
                           or parsed.path == '/s')):
                    pending_links.add(url)
    audit['识别超大附件数'] = len(automatic_links)
    for url in automatic_links.values():
        progress(f'正在获取超大附件：{source.get("主题", "")}')
        try:
            with download_attachment(url, directory=Path(archive.filename).parent if archive.filename else None,
                                     progress=progress) as downloaded:
                path = unique_name(downloaded.name, used)
                archive.write(downloaded.path, path)
                audit['附件数'] += 1
                report['附件'].append(dict(source, 原文件名=downloaded.name, 压缩包路径=path,
                                           字节数=downloaded.size, SHA256=downloaded.sha256, 来源='QQ超大附件'))
        except DownloadError as error:
            report['失败'].append(dict(source, 类型='QQ超大附件', 原因=str(error)))
            pending_links.add(url)
    if audit['附件数'] == 0:
        report.setdefault('未提取附件邮件', []).append(dict(source))
    if pending_links:
        report['待查看链接'].append(dict(source, 链接=sorted(pending_links)))


def archive_stem(name, first, last):
    name = name.strip()
    if not name:
        dates = first.isoformat() if first == last else f'{first.isoformat()}至{last.isoformat()}'
        return f'QQ邮箱附件_{dates}'
    if name.lower().endswith('.zip'):
        name = name[:-4]
    if (not name or name.endswith((' ', '.')) or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
            or re.match(r'^(CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)', name, re.I)
            or len(name.encode('utf-16-le')) > 480):
        raise ValueError('请输入有效的压缩包文件名，不能包含路径或 Windows 保留字符。')
    return name


def collect(client, first, last, destination, all_folders, stem, progress):
    report = {'开始日期（北京时间）': first.isoformat(), '结束日期（北京时间）': last.isoformat(),
              '附件': [], '待查看链接': [], '失败': [], '匹配邮件数': 0}
    used = set()
    # SEARCH compares server calendar dates. Include adjacent dates and filter by exact time below.
    start = imap_date(first - timedelta(days=1))
    stop = imap_date(last + timedelta(days=2))
    with tempfile.TemporaryDirectory(prefix='.qq-mail-', dir=destination) as staging:
        temporary = Path(staging) / 'attachments.zip'
        with zipfile.ZipFile(temporary, 'w', zipfile.ZIP_DEFLATED) as archive:
            for folder in folders(client, all_folders):
                label = folder_label(folder)
                progress(f'正在检查 {label}…')
                response = client.select(folder, readonly=True)
                if response[0] != 'OK':
                    report['失败'].append({'文件夹': label, '原因': '无法打开文件夹'})
                    continue
                response = client.uid('SEARCH', None, 'SINCE', start, 'BEFORE', stop, 'UNDELETED')
                if response[0] != 'OK':
                    report['失败'].append({'文件夹': label, '原因': '无法搜索邮件'})
                    continue
                for uid in (response[1][0] or b'').split():
                    source = {'文件夹': label, '邮件 UID': uid.decode('ascii')}
                    try:
                        metadata = require_ok(client.uid('FETCH', uid, '(INTERNALDATE)'), '读取收件时间')
                        arrived = received_at(b' '.join(item for item in metadata if isinstance(item, bytes)))
                        if not first <= arrived.date() <= last:
                            continue
                        report['匹配邮件数'] += 1
                        source['收件时间'] = arrived.isoformat()
                        data = require_ok(client.uid('FETCH', uid, '(BODY.PEEK[])'), '下载邮件')
                        raw = next((item[1] for item in data if isinstance(item, tuple)), None)
                        if raw is None:
                            raise ValueError('服务器未返回邮件内容')
                    except ValueError as error:
                        report['失败'].append(dict(source, 原因=str(error)))
                        continue
                    save_message(raw, source, archive, report, used, progress)
                    progress(f'{label} · 已收集 {len(report["附件"])} 个附件')
            report['附件数'] = len(report['附件'])
            report['自动下载超大附件数'] = sum(x.get('来源') == 'QQ超大附件' for x in report['附件'])
            if report['待查看链接']:
                rows = ['<!doctype html><meta charset="utf-8"><title>待下载附件</title><h1>待下载附件或分享链接</h1><p>以下文件尚未加入压缩包，请打开链接下载。请勿公开分享此清单。</p>']
                for item in report['待查看链接']:
                    rows.append('<h2>' + html.escape(item.get('主题', '邮件')) + '</h2>')
                    rows.append('<p>' + html.escape(item.get('发件人', '')) + '</p>')
                    for link in item['链接']:
                        rows.append('<p><a rel="noreferrer" href="' + html.escape(link, quote=True) + '">打开下载页面</a></p>')
                archive.writestr('待下载附件.html', '\n'.join(rows).encode('utf-8'))
            archive.writestr('收集清单.json', json.dumps(report, ensure_ascii=False, indent=2))
        for index in range(1, 10001):
            name = stem if index == 1 else f'{stem}_{index}'
            output = destination / f'{name}.zip'
            try:
                with output.open('xb'):
                    pass
            except FileExistsError:
                continue
            try:
                os.replace(temporary, output)
            except OSError:
                output.unlink()
                raise
            return output, report
        raise OSError('同名压缩包太多，请更换输出文件夹或文件名')


def run_export(address, password, first, last, destination, all_folders, stem, events):
    try:
        events.put(('progress', '正在连接 QQ 邮箱…'))
        with imaplib.IMAP4_SSL('imap.qq.com', 993, ssl_context=ssl.create_default_context(), timeout=35) as client:
            try:
                client.login(address, password)
            except imaplib.IMAP4.abort:
                raise
            except imaplib.IMAP4.error as error:
                raise ValueError('QQ 邮箱登录失败。请确认已开启 IMAP，并输入客户端授权码。') from error
            result = collect(client, first, last, destination, all_folders, stem,
                             lambda status: events.put(('progress', status)))
        events.put(('done', result))
    except (OSError, imaplib.IMAP4.error) as error:
        events.put(('error', f'连接或写入失败（{type(error).__name__}）。请检查网络和输出文件夹后重试。'))
    except ValueError as error:
        events.put(('error', str(error)))
    except Exception as error:
        events.put(('error', f'打包失败（{type(error).__name__}）。'))


def main():
    root = tk.Tk()
    root.title('QQ 邮箱附件打包 V4 · 自动下载超大附件')
    root.minsize(570, 0)
    frame = ttk.Frame(root, padding=22)
    frame.grid(sticky='nsew')
    root.columnconfigure(0, weight=1)
    frame.columnconfigure(1, weight=1)
    ttk.Label(frame, text='QQ 邮箱附件打包', font=('TkDefaultFont', 17, 'bold')).grid(
        row=0, columnspan=3, sticky='w', pady=(0, 16))
    address = tk.StringVar()
    password = tk.StringVar()
    today = datetime.now(BEIJING).date().isoformat()
    first_date = tk.StringVar(value=today)
    last_date = tk.StringVar(value=today)
    archive_name = tk.StringVar()
    desktop = Path.home() / 'Desktop'
    directory = tk.StringVar(value=str(desktop if desktop.is_dir() else Path.home()))
    all_folders = tk.BooleanVar()
    status = tk.StringVar(value='支持普通附件及 QQ 超大附件自动下载。首次使用请开启 IMAP 并生成授权码。')
    for row, (label, var) in enumerate((
        ('QQ 邮箱地址', address), ('客户端授权码', password),
        ('开始日期（北京时间）', first_date), ('结束日期（北京时间）', last_date),
        ('保存到', directory), ('压缩包名称（可选）', archive_name)
    ), 1):
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky='w', padx=(0, 12), pady=6)
        ttk.Entry(frame, textvariable=var, show='•' if row == 2 else '').grid(
            row=row, column=1, sticky='ew', pady=6)
    def shift_date(selected, days):
        try:
            new_date = date.fromisoformat(selected.get().strip()) + timedelta(days=days)
        except (ValueError, OverflowError):
            new_date = datetime.now(BEIJING).date() + timedelta(days=days)
        selected.set(new_date.isoformat())

    def add_date_buttons(row, selected):
        date_buttons = ttk.Frame(frame)
        date_buttons.grid(row=row, column=2, padx=(8, 0))
        ttk.Button(date_buttons, text='前一天', width=7,
                   command=lambda: shift_date(selected, -1)).pack(side='left')
        ttk.Button(date_buttons, text='后一天', width=7,
                   command=lambda: shift_date(selected, 1)).pack(side='left')

    add_date_buttons(3, first_date)
    add_date_buttons(4, last_date)

    def choose_directory():
        choice = filedialog.askdirectory(parent=root, initialdir=directory.get())
        if choice:
            directory.set(choice)

    ttk.Button(frame, text='浏览…', command=choose_directory).grid(row=5, column=2, padx=(8, 0))
    ttk.Checkbutton(frame, text='同时扫描归档和其他可读文件夹', variable=all_folders).grid(
        row=7, columnspan=3, sticky='w', pady=(7, 0))
    ttk.Label(frame, text='日期格式 YYYY-MM-DD，包含首尾两天。压缩包名称留空时按日期命名。').grid(
        row=8, columnspan=3, sticky='w', pady=(5, 12))
    events = queue.Queue()
    busy = False

    def poll():
        nonlocal busy
        while not events.empty():
            kind, value = events.get_nowait()
            if kind == 'progress':
                status.set(value)
                continue
            busy = False
            button.state(['!disabled'])
            if kind == 'error':
                status.set('打包失败，请检查后重试。')
                messagebox.showerror('打包失败', value, parent=root)
            else:
                path, report = value
                summary = (f'已匹配 {report["匹配邮件数"]} 封邮件，打包 {len(report["附件"])} 个附件。\n'
                           f'其中自动下载 QQ 超大附件 {report.get("自动下载超大附件数", 0)} 个。\n'
                           f'待查看链接邮件 {len(report["待查看链接"])} 封，失败 {len(report["失败"])} 项。')
                status.set(f'已保存 {path.name}')
                needs_review = bool(report['失败'] or report['待查看链接'] or report.get('未提取附件邮件'))
                summary += f'\n未提取到附件的邮件 {len(report.get("未提取附件邮件", []))} 封，请查看收集清单核对。'
                dialog = messagebox.showwarning if needs_review else messagebox.showinfo
                dialog('需要核对' if needs_review else '打包完成', f'{summary}\n\n{path}', parent=root)
        root.after(125, poll)

    def start():
        nonlocal busy
        try:
            addr = address.get().strip()
            secret = password.get().strip()
            if not re.fullmatch(r'[A-Za-z0-9._-]+@qq\.com', addr, re.I) or not re.fullmatch(r'[A-Za-z0-9]+', secret):
                raise ValueError('请输入完整的 @qq.com 邮箱地址和客户端授权码。')
            try:
                first = date.fromisoformat(first_date.get().strip())
                last = date.fromisoformat(last_date.get().strip())
                if (first.isoformat() != first_date.get().strip()
                        or last.isoformat() != last_date.get().strip()):
                    raise ValueError
                first - timedelta(days=1)
                last + timedelta(days=2)
            except (ValueError, OverflowError) as error:
                raise ValueError('请输入 YYYY-MM-DD 格式的有效起止日期。') from error
            if first > last:
                raise ValueError('开始日期不能晚于结束日期。')
            stem = archive_stem(archive_name.get(), first, last)
            destination = Path(directory.get().strip()).expanduser()
            if not directory.get().strip() or not destination.is_dir():
                raise ValueError('请选择已有的输出文件夹。')
        except (ValueError, OSError, RuntimeError) as error:
            messagebox.showerror('请检查输入', str(error), parent=root)
            return
        busy = True
        button.state(['disabled'])
        threading.Thread(target=run_export,
                         args=(addr, secret, first, last, destination, all_folders.get(), stem, events),
                         daemon=True).start()

    button = ttk.Button(frame, text='下载并打包', command=start)
    button.grid(row=9, columnspan=3, sticky='ew', pady=(4, 10))
    ttk.Label(frame, textvariable=status, wraplength=510).grid(row=10, columnspan=3, sticky='w')

    def close():
        if not busy:
            root.destroy()
        else:
            messagebox.showinfo('正在打包', '打包结束后即可关闭窗口。', parent=root)

    root.protocol('WM_DELETE_WINDOW', close)
    root.after(125, poll)
    root.mainloop()


if __name__ == '__main__':
    main()
