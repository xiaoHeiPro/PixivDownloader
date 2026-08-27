# Pixiv 原图下载器

本地部署的 Pixiv 作品原图下载工具。粘贴公开作品链接，自动识别全部页面并展示预览图，可一键下载全部原图或勾选下载，多页作品自动归档到以 `作品编号_作者_标题` 命名的文件夹。

## 快速开始

1. 双击 **`PixivDownloader.exe`** 启动（无需安装 Python）
2. 复制作品链接（如 `https://www.pixiv.net/artworks/148****0`）或纯作品 ID，粘贴到输入框（粘贴按钮 / Ctrl+V / 回车触发识别）
3. 预览区自动显示所有分页缩略图，**点击图片选中**（淡蓝描边 + 对勾角标），可多选
4. 点 **「下载选中」** 只下勾选的页，或 **「下载全部」** 一次性下完
5. 完成后询问是否打开所在文件夹

## 目录结构

```
work02/
├── PixivDownloader.exe    # 主程序（单文件便携版，可移动到任意位置）
├── README.md              # 本使用文档
├── src/                   # 源代码（日常使用无需关心）
│   ├── app/               #   core.py 下载核心 / gui.py 界面
│   ├── main.py            #   入口
│   ├── cli.py             #   命令行入口
│   ├── requirements.txt   #   Python 依赖
│   └── build_app.bat      #   一键重新打包脚本
├── config/                # 配置（自动生成，跟着 exe 走）
│   ├── config.json        #   保存路径、并发数等设置
│   └── pixivCookie.txt    #   登录 Cookie（可选，见下文）
└── logs/                  # 运行日志（按天归档 pixiv_YYYYMMDD.log）
```

> 把 `PixivDownloader.exe` 复制到任意文件夹运行时，`config/` 与 `logs/` 会在 exe 旁边自动创建，互不干扰。

## 支持的功能

- **链接/ID 识别**：`artworks/{id}`、老式 `member_illust.php` 链接、纯数字 ID 均可
- **原图下载**：通过 Pixiv ajax 接口取每页 `original` 地址（原始分辨率，非预览图）
- **多页归档**：保存为 `{保存目录}/pixiv_{作品ID}_{作者}_{标题}/{同名}_p0.jpg / _p1.jpg / …`（不再打包 zip）
- **并发下载**：多页作品多线程并发，网络失败自动指数退避重试
- **预览图选择**：缩略图点击多选，悬停放大，选中带淡蓝描边 + 对勾角标
- **R-18 作品**：配置登录 Cookie 后可识别并下载
- **日志归档**：每次运行日志写入 `logs/`，按天分文件
- **命令行模式**：`python main.py --cli <链接> -o <目录> -w <并发>`（需在 `src/` 下运行）

## R-18 / 仅登录可见作品

Pixiv 对 R-18 作品匿名访问时不返回图片地址。需要登录 Cookie：

**第一步：在浏览器里找到 Cookie 值**

> 以下任选其一（Chrome 与 Edge 均为 Chromium 内核，操作几乎一致）。

**Chrome（Google Chrome）**
1. 用 Chrome 登录 `www.pixiv.net`
2. 在页面任意处按 **`F12`** 打开开发者工具
3. 点击顶部 **Application（应用）** 标签（如果没有该标签，点 `»` 展开更多）
4. 左侧面板展开 **Storage（存储）→ Cookies**，点击 **`https://www.pixiv.net`**
5. 右侧表格中找到 **Name（名称）** 为 **`PHPSESSID`** 的一行
6. **双击该行 Value（值）列**，Ctrl+C 复制（或点右键 → Copy Value）

**Edge（Microsoft Edge）**
1. 用 Edge 登录 `www.pixiv.net`
2. 按 **`F12`** 打开开发者工具
3. 点击顶部 **Application（应用）** 标签（没有则点 `»` 展开）
4. 左侧 **Cookies** → 点击 **`https://www.pixiv.net`**
5. 找到 **Name** 为 **`PHPSESSID`** 的行
6. **双击 Value 列**，Ctrl+C 复制该值

> 提示：也可以直接在开发者工具 **Network（网络）** 标签里，刷新页面后点击任意 `ajax` 请求，在 **Request Headers** 里复制完整的 `Cookie` 整段（包含 `PHPSESSID=...`），两种格式软件都能识别。

**第二步：保存到软件**

1. 打开软件 → 底部设置行点 **「Cookie 设置」**
2. 把复制的值粘贴进输入框 → 点 **「保存」**（会自动写入 `config/pixivCookie.txt`）
3. 重新粘贴作品链接即可识别 R-18 作品

> Cookie 即登录凭证，请勿泄露；重登后失效需重新填写。

## 网络说明

Pixiv 主站与图片服务器在国内被墙，需要能访问 Pixiv 的代理。软件会自动走系统代理（Clash / v2rayN 的“系统代理”模式即可），无需额外设置。

## 常见问题

| 现象 | 原因 / 处理 |
| --- | --- |
| 识别失败：网络错误 | 代理未开或未生效，检查系统代理 |
| 识别失败：仅登录后可见 | R-18 作品未配 Cookie，见上文 |
| 识别失败：作品不存在 404 | 作品已删除，或确实仅登录可见（可补 Cookie 后重试） |
| 下载部分失败 | 触发限流，程序已自动重试；可把并发调低到 1~2 |

## 开发 / 重新打包

在 `src/` 目录：

```bat
pip install -r requirements.txt
build_app.bat
```

打包产物输出到项目根目录 `PixivDownloader.exe`。