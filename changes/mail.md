---
core: minor
app: minor
---
Mail in one step: Gmail signs in with your Google account in the browser, and another mailbox (QQ Mail, 163, iCloud and the like) is added with its app password. The agent searches the mailbox, reads a message, lists the folders and writes a draft; it sends nothing, and reading leaves a message unread. MCP servers can now sign in as an OAuth client registered for The Harness where the authorization server registers none itself (Google: `HARNESS_GOOGLE_CLIENT_ID`, `HARNESS_GOOGLE_CLIENT_SECRET`).
<!-- zh -->
一步接入邮件：Gmail 在浏览器里用 Google 账号登录；其他邮箱（QQ 邮箱、163、iCloud 等）用授权码添加。agent 可以搜索邮箱、阅读邮件、列出文件夹和写草稿；不会发送任何邮件，阅读也不会把邮件标为已读。授权服务器不允许客户端自行注册时（比如 Google），MCP 服务器现在可以用为 The Harness 注册的 OAuth 客户端登录（Google：`HARNESS_GOOGLE_CLIENT_ID`、`HARNESS_GOOGLE_CLIENT_SECRET`）。
