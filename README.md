# CS2 工坊地图管理器

一个只在本机运行的 CS2 创意工坊地图清理工具。用来管理：

- `steamapps/workshop/content/730/` 下的工坊地图
- `appworkshop_730.acf` 里的安装记录
- 各账号 `userdata/<账号>/ugc/730_subscriptions.vdf` 里的订阅记录
- `game/csgo/maps/` 下手动放入的 `.vpk` / `.bsp` 地图

界面是本地网页（`127.0.0.1`），不会上传 Steam 账号、密码或地图文件。

## 为什么有些地图删不掉？

Steam 工坊地图的安装记录里有一个 `subscribedby` 字段，记录“哪些账号订阅了这张地图”。如果某张地图是以前用另一个账号下载的，而那个账号的 `userdata` 已经从本机删除，Steam 界面就会认为仍有账号订阅它，于是无法正常取消订阅/删除。

本工具会读取 ACF 和所有本地账号的订阅文件，把这类情况标记为：

| 标记 | 含义 |
| --- | --- |
| 他人账号 | `subscribedby` 里的账号在本机 `userdata` 中不存在 |
| 无本地订阅 | 有地图文件，但本机没有任何账号订阅它 |
| 残留记录 | ACF 里有安装记录，但地图文件夹已经不存在 |
| 未登记 | 有地图文件夹，但 ACF 里没有对应记录 |

勾选后删除，会同时清理地图文件夹、ACF 安装记录和本地订阅记录，解决“Steam 里删不掉”的问题。

## 功能

- 自动检测 Steam 根目录、`userdata` 和 `libraryfolders.vdf` 中的多个游戏库
- 工坊地图卡片列表：封面、标题、工坊 ID、体积、更新时间、订阅账号
- 筛选：全部 / 建议清理 / 他人账号 / 无本地订阅 / 已订阅 / 残留记录
- 搜索、按体积/更新时间/名称排序、多选批量删除
- 详情页：简介、订阅账号、安装路径、文件数量、来源文件夹、工坊链接
- 删除方式：默认移入 Windows 回收站，也可永久删除
- 删除前自动备份 ACF / VDF 到 `backups/<时间>/`，并写入 `operation.json` 操作清单
- “清理残留”：只清理文件已不存在的 ACF 记录，不动仍然存在的地图
- 本地地图页：管理 `game/csgo/maps` 下的自定义地图文件，并按文件名自动分类
- 本地地图保护：官方地图、系统/预览地图禁止通过本工具删除（前端禁用 + 后端拒绝）
- 本地地图清理候选：1v1/单挑地图单独标记，方便清理不再使用的社区服地图
- 可选联网获取 Steam 工坊封面和简介，结果缓存到本机，离线仍可用
- 全程只监听 `127.0.0.1`，带 CSRF 校验和 Host 校验

## 本地地图分类

本地地图页会读取 `game/csgo/maps` 下每个 `.vpk` / `.bsp` 的文件名，给出分类、保护状态和清理建议。分类只依据文件名，不会读取或修改地图内容。

| 分类 | 说明 | 处理建议 |
| --- | --- | --- |
| 官方地图 | `de_dust2`、`de_mirage`、`cs_office` 等 Valve 官方地图 | 受保护，不能删除 |
| 系统/预览 | `workshop_preview*`、`lobby_mapveto`、`graphics_settings` | 受保护，不能删除 |
| 1v1/单挑 | 文件名含 `1v1`、`1vs1`、`duel`、`arena`，常见于 5E / 社区单挑服 | 可清理候选 |
| 训练/练习 | `aim`、`yprac`、`prefire`、`nade`、`recoil` 等 | 按需保留 |
| 狙击/对枪 | `awp`、`sniper`、`scout` | 按需保留 |
| 跳跃/娱乐 | `kz_`、`bhop`、`surf`、`deathrun` 等 | 按需保留 |
| 社区对战 | 其他 `de_` / `cs_` / `ar_` 地图及官方改版 | 按需保留 |
| 经典复刻 | `*_classic`、`dust1`、`dust` | 按需保留 |
| 娱乐/混战 | `fy_`、`gg_`、`dm_`、`iceworld`、`bloodstrike` 等 | 按需保留 |
| 其他/未知 | 无法从文件名判断 | 建议先确认，不要批量删除 |

`de_dust2_classic`、`de_mirage_vanity` 这类社区改版不会被当成官方地图，仍可按需删除。受保护判断同时存在于页面和后端：即使手动构造请求，删除接口也会拒绝官方/系统地图。


## 运行

需要 Windows + Python 3.10 或更高版本。

最简单的方式：双击 **`启动.bat`**。脚本会检查 Python 和 Flask，缺少 Flask 时会自动安装，然后启动程序并打开浏览器。

也可以手动运行：

```bat
pip install -r requirements.txt
python app.py
```

启动后终端会显示地址，通常是 `http://127.0.0.1:5000/`。如果端口被占用，会自动往后找可用端口。

常用参数：

```bat
python app.py --no-browser          :: 不自动打开浏览器
python app.py --port 5055           :: 指定起始端口
python app.py --host 127.0.0.1      :: 指定监听地址（不建议改成 0.0.0.0）
```

## 使用建议

1. **先退出 Steam 和 CS2**，再执行删除。程序检测到 Steam/CS2 正在运行时会要求二次确认；强制继续可能让 Steam 把订阅记录重新写回去。
2. 先点“建议清理”筛选，确认列表里的地图确实不再需要。
3. 单击卡片查看详情；勾选卡片左上角复选框可多选。
4. 点“删除选中”，默认“移入回收站”，确认无误后再考虑永久删除。
5. 如果只想清理已经不存在的地图记录，用工具栏的“清理残留”，不要删除仍然存在的地图。
6. 删除后重新打开 Steam，工坊订阅列表应该不再出现这些地图。

> 删除的是本地文件。只要地图还在创意工坊，之后仍然可以重新订阅下载。

## 配置与数据

程序目录下会自动生成：

```text
config.json                 保存的 Steam 路径和选项（修改设置后生成）
data/metadata.json          工坊标题/简介/封面缓存
data/thumbs/                封面图片缓存
data/app.log                运行日志
backups/<时间>/             每次删除前的 ACF/VDF 备份和 operation.json
```

设置页可以修改：

- Steam 根目录（留空自动检测）
- `userdata` 目录（留空使用 Steam 根目录下的 `userdata`）
- 额外 Steam 库路径（每行一个）
- 是否联网获取封面与详情
- 启动时是否自动打开浏览器

## 打包成 exe

双击 **`build_exe.bat`**，或手动执行：

```bat
pip install -r requirements.txt pyinstaller
pyinstaller --noconfirm --clean --onefile --name CS2WorkshopManager ^
  --add-data "templates;templates" ^
  --add-data "static;static" ^
  app.py
```

生成的文件默认在 `dist\CS2WorkshopManager.exe`。当前项目根目录也已经放了一份打包好的 `CS2WorkshopManager.exe`，可以直接双击运行。exe 可以单独放到任意目录，`config.json`、`data`、`backups` 会生成在 exe 旁边。

## 测试

测试使用临时目录里伪造的 Steam 库，不会碰真实地图：

```bat
python -m unittest discover -s tests -v
```

覆盖 VDF 解析/写回、扫描标记、永久删除、回收站模式分发、ACF/订阅清理、残留记录清理、本地地图删除与保护、本地地图分类、路径越界/目录联接拒绝、Steam 运行检测、CSRF 与 Host 校验，共 22 项测试。

## 安全说明

- 只允许删除数字工坊 ID 对应的目录，且目录必须位于已识别的 `workshop/content/730` 内
- 拒绝删除符号链接/目录联接，避免误删链接目标
- 本地地图只允许删除 `game/csgo/maps` 下的 `.vpk` / `.bsp`
- 官方地图、系统/预览地图受保护，前端不可勾选，后端删除接口也会拒绝
- 修改 ACF/VDF 前先备份，写入使用临时文件 + 原子替换
- Web 服务只监听本机回环地址；所有写操作需要页面内的 CSRF token
- 不读取 Steam 密码，不调用需要 API Key 的接口

## 常见问题

**扫描不到地图？**
在设置里确认 Steam 根目录，或把其它 Steam 库路径加到“额外 Steam 库”，然后点“刷新”。

**没有封面/简介？**
默认会联网请求 Steam 工坊接口。离线、被墙或地图已下架时会显示本地生成的占位封面；已缓存的封面仍会显示。

**删除时提示 Steam 正在运行？**
先完全退出 Steam 和 CS2，再重试。确实需要强制删除时，确认框里会出现“强制继续”。

**删除后 Steam 又下载回来了？**
删除时保留“同时移除订阅记录”勾选。如果当前账号仍订阅该地图，Steam 会重新下载。

**会删除官方地图吗？**
不会。游戏 pak 里的官方地图本工具完全不会碰；`game/csgo/maps` 下文件名与官方地图同名的 `.vpk` / `.bsp` 也会被标记为“官方地图”并禁止删除。
