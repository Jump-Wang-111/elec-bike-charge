# server/

服务器端的全部文件。**这个目录和服务器上的 `/opt/evcharge/` 一一对应**：这里的相对路径就是服务器上的相对路径。
入库的文件两边逐字节相同（用 `tools/sync_server.py` 核对和同步）；只在服务器上才有的文件（密钥、数据、证书、虚拟环境、安装包、备份），
忽略名单把它们排除在仓库之外，位置相同。

在一台新的 Ubuntu 22.04 上把这一整套装起来，用 `setup/install.py`（不带参数只核对，`--run` 才安装），做法见
[`docs/服务端部署.md`](../docs/服务端部署.md)。它依赖一个登录了微信小号、能打开“车充安”小程序的环境（Linux 版微信跑在虚拟显示上，
mitmproxy 把小程序发往平台的连接接到本机）。
每个功能的设计、实测数据和事故在 [`docs/事故复盘与机制契约.md`](../docs/事故复盘与机制契约.md)，接口在 [`docs/API文档.md`](../docs/API文档.md)。

## 文件

**安装**（在一台新的机器上）

| 文件 | 作用 |
|---|---|
| `setup/install.py` | 把 `server/` 装成 `/opt/evcharge/`：建用户、装系统包和微信、放文件、生成配置和访问密钥、建虚拟环境、链接并启用单元、生成并安装证书、启动服务，一共十二步。不带参数只核对，`--run` 才安装；每一步做完重新核对，不通过就停下并写明停在哪一步、做过什么 |

**令牌服务**（给 App 用的 HTTP 服务，以 root 运行，`token_store.service`）

| 文件 | 作用 |
|---|---|
| `token_store.py` | 令牌仓库：接收推送的令牌，给 App 提供令牌、全校名单、现场记录的位置和 App 的更新包，并代理查询充电平台。每个请求都要带访问密钥 |
| `access_key.py` | 从同目录的 `secrets.json` 读访问密钥（文件不在或没有这一项：只允许本机访问；不是合法的 JSON：报错） |
| `piles_rules.py` | 全校名单 `school_piles.json` 的规则（编号、名称、坐标范围、排序），发布工具和令牌服务用同一份 |
| `platform_addr.py` | 从同目录的 `platform.json` 读平台的接口地址（平台换过一次域名，所以统一写在这一个文件里，所有脚本都读它） |
| `school_piles.json` | 全校充电桩的名单（有多少台以这个文件为准，文档里不写死）。加桩或改坐标时改这个文件，再用 `tools/publish_piles.py` 发布 |
| `fixes_tool.py` | 查看、删除现场记录的桩位置（令牌服务把记录存在 `fixes.json`） |
| `app_release.py` | App 更新包的发布工具（看当前版本、退回上一版、撤掉发布），本机的 `tools/publish_apk.py` 平时会调用它 |

**续期**（平台的令牌有效期不长，每 20 分钟换一次）

| 文件 | 作用 |
|---|---|
| `renew.py` | 续期控制器（`evcharge-renew.timer` 每 20 分钟触发 `evcharge-renew.service`）：让小程序重新登录，代理接到新令牌并推送；失败后马上再试一次，还失败就等 60 秒再试一次，三次都失败就发邮件通知，并区分“本机断网”和“真的故障” |
| `capture.py` | mitmproxy 脚本（`evcharge-mitm.service`，以 mitm 用户运行 `venv/bin/mitmdump`）：从小程序的登录响应里接到新令牌，验证可用后推送 |
| `token_probe.py` | 验证一个新令牌能不能用：用它向平台查充电桩的状态。平台先查令牌再查设备（令牌不对一律回 02），所以先查一台桩，回“设备处于离线状态！”就再查另一台；两台都离线时令牌也算有效。`capture.py` 和 `verify_capture.py` 用 |
| `push_token.py` | 把令牌推送给令牌服务，并确认令牌服务确实存下了它 |
| `poke.sh`、`find_mp_icon.py` | 在虚拟显示上点开充电小程序（找图标、搜索、点进去），`renew.py` 会调用它们 |
| `wechat_keepalive.sh` | 微信掉线自愈的登录环节（`evcharge-wechat-keepalive.timer` 每 10 分钟运行一次）：主窗口在就什么都不做；窗口小时只截窗口那一块，交给 `wx_screen.py` 看图，认出绿色的大按钮就点它的实际位置（最多两下），认出二维码界面就不点、把二维码存下来、如实报告“要扫码” |
| `wx_screen.py` | 读一张窗口截图（只用标准库），判断它是登录按钮、二维码还是别的界面；给出按钮在窗口里的中心。`wechat_keepalive.sh` 用 |
| `netcheck.py` | 本机的连通性检查（以 mitm 用户运行），区分“本机断网”和“平台不可达” |
| `platform_check.py` | 读出服务器上当前安装的小程序用的接口地址，和配置对比；变了就改配置并重装拦截规则 |
| `iptables.sh` | 把本机发往平台 443 的连接重定向到 mitmproxy（8080），并禁止 mitm 用户的程序去连 8080（`evcharge-redirect.service`） |
| `notify.py` | 发通知邮件，账号在同目录的 `notify.json`（仅 root 可读） |
| `verify_capture.py` | 验证接到的令牌：按 `token_probe.py` 的规则给出结论，再显示第一台桩的原始回答，并确认令牌服务里就是这一对。输出里不带帐号和令牌本身 |

**位置表**

| 文件 | 作用 |
|---|---|
| `fetch_devices.py` | 每 2 小时（`evcharge-devices.timer`，以 mitm 用户运行）从平台拉取学校周边设备的位置，存成 `data/devices.json`；App 按设备号查编号、查附近设备时用 |

**自检**（不连服务器、不连平台，只用本机回环地址和临时目录；每次推送时 CI 也会跑）

| 文件 | 作用 |
|---|---|
| `selftest_token_store.py` | 令牌服务：原有接口、现场记录、App 更新、保持连接、代理接口、全校名单、概况补查 |
| `selftest_renew.py` | 续期控制器、平台地址检查 |
| `selftest_fetch_devices.py` | 位置表拉取对令牌的处理 |
| `selftest_push.py` | 推送令牌、抓取脚本的推送部分、续期控制器接上真实的推送（只能在 Linux 上运行） |
| `selftest_wx_screen.py` | 看图脚本 `wx_screen.py`：读 PNG、读不了的图要明说、按量出的数字造图判断是哪种界面 |
| `selftest_token_probe.py` | 验证令牌的规则 `token_probe.py`：平台对两台桩的每一种回答组合、网络错误、读不到平台的接口地址 |
| `selftest.py` | `find_mp_icon.py` 在各种界面截图上的定位结果（截图在 `tests/fixtures/`，不入库，所以别人克隆下来跑不了这一项） |

用法：`python -I server/<名字>.py`（在项目根目录）。

**systemd 单元**：`systemd/` 里是 11 个单元文件的正本；服务器上 `/etc/systemd/system/<名字>` 是指向 `/opt/evcharge/systemd/<名字>` 的链接。

| 单元 | 作用 | 以谁运行 |
|---|---|---|
| `token_store.service` | 令牌服务 | root |
| `evcharge-xvfb.service` | 虚拟显示 `:99` | wxuser |
| `evcharge-wechat.service` | 微信客户端（`/opt/wechat/wechat`，不属于这个仓库） | wxuser |
| `evcharge-redirect.service` | 开机时装 iptables 规则 | root |
| `evcharge-mitm.service` | mitmproxy 透明代理，只监听 127.0.0.1:8080 | mitm |
| `evcharge-renew.timer` / `.service` | 每 20 分钟续期 | root |
| `evcharge-wechat-keepalive.timer` / `.service` | 每 10 分钟运行一次 `wechat_keepalive.sh`：微信停在登录界面时看图、点登录按钮 | root |
| `evcharge-devices.timer` / `.service` | 每 2 小时拉取位置表 | mitm |

**只在服务器上才有的**（不入库；模板是同目录的 `*.example.json`）：`secrets.json`（访问密钥，root:mitm 0640）、`notify.json`（邮箱账号，0600）、
`platform.json`（平台的接口地址，续期控制器会自动改它）、`token.json`（令牌服务存下来的令牌）、`fixes.json`、`fixes.lock`、
`data/`（令牌记录、位置表，属主 mitm）、`conf/`（mitmproxy 的证书，属主 mitm）、`venv/`（mitmproxy 的虚拟环境，按 `requirements.txt` 重建）、
`app/`（App 的更新包）、`piles/incoming/`（名单上传的暂存处）、`backup/`（部署和迁移的备份）。

## 维护

都在本机、项目根目录执行；要先有 `config/secrets.json`（模板 `config/secrets.example.json`）。

| 要做的事 | 命令 |
|---|---|
| 改了 `server/` 里的文件之后部署 | `python -I tools/sync_server.py`（只核对）→ `--run`（同步、备份、重启并检查，不通过就自动回滚） |
| 发布新版本的 App | `python -I tools/publish_apk.py <安装包> --notes "更新内容"` |
| 发布全校名单 | `python -I tools/publish_piles.py`（只核对）→ 加 `--run` |
| 在服务器上执行一条命令 | `python -I tools/vps.py run "<命令>"` |

`sync_server.py` 只部署已提交的文件；哪些改动要重启哪个服务、健康检查的内容、回滚的做法在它的说明里，也在契约文档第八章“发布和部署”。
在一台新的服务器上安装、装完要人做的事、更新、停用和卸载，见 [`docs/服务端部署.md`](../docs/服务端部署.md)。
