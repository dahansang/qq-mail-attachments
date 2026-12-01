## QQ 邮箱附件打包 V4

下载 `QQMailAttachments-v4.exe` 后双击运行，无需安装 Python。当前提供 Windows 64 位版本，尚无 Android APK。

本版支持按日期范围一键打包普通附件及 QQ 超大附件，修复下载跳转丢失 Cookie 引发的 HTTP 400。超大附件验证大小与哈希后才加入 ZIP；失败项会明确记录。

支持自定义 ZIP 名称、同名文件自动改名、逐邮件核对清单和后台进度显示。

EXE 未做代码签名，可使用 `SHA256SUMS.txt` 校验下载完整性。请使用 QQ 邮箱的 IMAP 客户端授权码登录，不要在 Issue 中公开授权码或真实邮件。
