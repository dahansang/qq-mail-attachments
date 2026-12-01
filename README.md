# QQ 邮箱附件打包

<p align="center">
  <img src="docs/assets/icon.svg" width="112" alt="QQ 邮箱附件打包图标" />
</p>

按北京时间选择日期范围，一键收集 QQ 邮箱里的普通附件和 QQ 超大附件，生成一个带核对清单的 ZIP。

[下载 Windows 最新版](https://github.com/dahansang/qq-mail-attachments/releases/latest) · [使用指南](docs/usage.md) · [更新记录](CHANGELOG.md) · [反馈问题](https://github.com/dahansang/qq-mail-attachments/issues)

> 个人开发项目，非腾讯或 QQ 邮箱官方软件。当前可用版本为 **Windows V4**；Android 尚未实现。

## 核心能力

- 按开始日期和结束日期收集邮件，包含首尾两天，按北京时间的服务器收件时间判断
- 自动提取普通附件，并自动下载支持的 QQ 超大附件分享链接
- 下载时保留 QQ 跳转所需的 Cookie，校验大小、MD5 和可用的 SHA1，再写入 ZIP
- 支持默认日期命名或自定义压缩包名称，同名附件和 ZIP 自动追加序号
- 默认扫描收件箱，可选择同时扫描归档等可读文件夹
- 输出每封邮件的提取结果、失败项和未自动处理的链接，便于核对
- 后台执行并显示进度；授权码不写入配置文件

## 快速开始

1. 到 [Releases](https://github.com/dahansang/qq-mail-attachments/releases/latest) 下载 `QQMailAttachments-v4.exe`。
2. 双击运行，无需安装 Python。
3. 在 QQ 邮箱中开启 IMAP，生成客户端授权码。
4. 输入邮箱地址和授权码，选择起止日期与保存目录。
5. 点击 **下载并打包**，完成后查看附件数量及 `收集清单.json`。

发布的 EXE 未做代码签名。首次使用时请核对下载来源和 Release 提供的 SHA256。

## 工作方式

```mermaid
flowchart LR
    A[选择日期范围] --> B[通过 IMAP 读取邮件]
    B --> C[提取普通附件]
    B --> D[识别 QQ 超大附件链接]
    D --> E[保留 Cookie 下载并校验文件]
    C --> F[写入同一个 ZIP]
    E --> F
    F --> G[生成收集清单和核对结果]
```

日期按服务器收件时间判断，不按发件人填写的日期判断。邮件数与附件数不是固定一一对应：一封邮件可以有零个、一个或多个附件。

## 环境要求

| 使用方式 | 要求 |
| --- | --- |
| Windows 成品 | 64 位 Windows；已在 Windows 11 验证启动；可访问 QQ IMAP 和文件下载服务 |
| 源码运行 | Python 3.10+，带 Tkinter；建议 Python 3.12 |
| Windows 打包 | Windows、Python 3.12、PyInstaller |
| Android | 尚未提供 APK，见 [移动端计划](mobile/README.md) |

## 开发与构建

```powershell
git clone https://github.com/dahansang/qq-mail-attachments.git
cd qq-mail-attachments
py desktop/qq_mail_zip.py
```

运行离线回归测试（无需邮箱账号、无需网络）：

```powershell
py scripts/check.py
```

构建 Windows EXE：

```powershell
py -m pip install -r requirements-build.txt
py scripts/build.py
```

输出：`dist/QQMailAttachments-v4.exe`。GitHub Actions 在推送版本标签时运行测试、构建 EXE 并发布 Release。

## 能力边界

- QQ 超大附件需要分享链接仍然有效；过期、删除或需要额外网页验证的文件会明确记入失败项。
- 百度网盘、夸克等第三方链接只记入待查看清单，不绕过登录或提取码。
- “其他文件夹”不包括已发送、草稿、垃圾箱和已删除等被跳过的系统文件夹。
- 当前版本不提供暂停、取消或断点续传；网络错误最多重试两次。
- QQ 下载页面接口可能变化，遇到错误请提交脱敏后的失败原因，不要公开邮箱授权码或带访问参数的下载链接。

## 验证情况

V4 发布前通过 8 项离线回归测试。另以本地邮件样本和有效链接进行了集成验证：模拟读取 19 封邮件，真实下载 4 个 QQ 超大附件，与 15 个普通附件共同打包为 19 个文件；文件校验及 ZIP 完整性检查通过。该测试不代表所有账号和全部邮件格式都已覆盖。真实邮件、链接和附件不随仓库发布。

## 项目结构

```text
desktop/              Tkinter 桌面程序、QQ 下载模块和离线测试
docs/                 使用说明与隐私说明
mobile/               Android 状态说明（尚未实现）
scripts/              测试与 Windows 构建入口
.github/workflows/    自动测试、构建和发布
```

目录划分和说明文档组织参考 [codex-pocket](https://github.com/1XUDA/codex-pocket)，程序实现独立维护。
