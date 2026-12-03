# 第一步：GitHub 同类项目检索与技术选型对比

> 检索日期：2026-12-03
> 筛选标准：星标数量高、近期有提交更新、Issue 有作者响应
> 数据来源：GitHub 连接器（仓库搜索、提交列表、Issue 列表、文件内容）

## 1. 候选仓库清单与筛选结果

| 仓库 | Stars | 最近提交 | Issue / 作者响应 | 结论 |
| --- | ---: | --- | --- | --- |
| [MetaCubeX/metacubexd](https://github.com/MetaCubeX/metacubexd) | 4804 | 2026-12-01 | 11 open，官方持续维护 | **入选**：官方面板，用作 mihomo REST API 契约与 UI 交互参考 |
| [kazeyukiro/3m-ui](https://github.com/kazeyukiro/3m-ui) | 213 | 2026-12-02 | 7 issues，多数关闭且作者逐条回复 | **入选**：多用户、监听器、订阅管理的设计参考 |
| [likuai2010/ClashMeta](https://github.com/likuai2010/ClashMeta) | 1116 | 2026-12-02 | 25 open | 观察：星标高但作者自述「半成品」，不作为架构参考 |
| [wiktorbgu/mihomo-mikrotik](https://github.com/wiktorbgu/mihomo-mikrotik) | 75 | 2026-11-20 | 6 issues 全部关闭，作者每条均有回复（1–10 条） | **核心参考**：路由器场景 Docker 化 mihomo 的最佳实践 |
| [Yi-Z0/docker_global_transparent_proxy](https://github.com/Yi-Z0/docker_global_transparent_proxy) | 35 | 2026-07-03 | 1 open | 参考：Docker 转发链 / 透明代理实现 |
| [hhk0571/clash-docker](https://github.com/hhk0571/clash-docker) | 35 | 2026-12-02 | 7 issues 全部关闭，作者回复 1–12 条 | **核心参考**：订阅、多用户认证、配置校验、原子替换 |
| [Medium1992/mihomo-ros](https://github.com/Medium1992/mihomo-ros) | 13 | 2026-11-13 | 0 | 参考：容器 + Web 配置面板的最小实现 |
| [amw1933/synology-mihomo](https://github.com/amw1933/synology-mihomo) | 3 | 2026-11-30 | 0 | **核心参考**：中文管理台、旁路由网关模式、单端口、内核在线更新 |
| [fanghengxuan/MlClash](https://github.com/fanghengxuan/MlClash) | 3 | 2026-11-27 | 1 open | 参考：路由器插件形态、IPv4/IPv6 透明代理 |
| [MetaCubeX/geo](https://github.com/MetaCubeX/geo) | 237 | 2026-12-01 | 3 open | 参考：GeoIP/Geosite 多源管理与更新机制 |
| [CrazyForks/ikuai-bypass](https://github.com/CrazyForks/ikuai-bypass) | — | 活跃 | — | **规范参考**：爱快 4.x `.ipkg` 本地安装包的真实结构 |
| [mxosd/ikuai-plugins](https://github.com/mxosd/ikuai-plugins) | — | 活跃 | — | **规范参考**：爱快插件框架的包格式与持久化分区约束 |

说明：星标绝对值不是唯一标准。路由器软路由细分领域的成熟项目星标普遍不高，但提交活跃度与 Issue 响应质量更符合「可借鉴」标准，因此以 `wiktorbgu/mihomo-mikrotik`、`hhk0571/clash-docker`、`amw1933/synology-mihomo` 三个项目为主要架构来源。

## 2. 从参考项目提取的关键设计

### 2.1 内核与容器（来自 wiktorbgu/mihomo-mikrotik）

- 用 GitHub Releases API 动态解析 `MetaCubeX/mihomo` 最新 tag，支持 `MIHOMO_VERSION` 构建参数锁定版本。
- 多架构交叉构建：`linux/amd64`、`linux/arm64`、`linux/arm/v7`、`linux/arm/v5`；UPX 压缩可选（armv5 除外）。
- 全部运行参数改为环境变量驱动，入口脚本生成 YAML，避免把配置写死在镜像里。
- 健康检查参数：URL `https://www.gstatic.com/generate_204`，间隔 60s，超时 5000ms，lazy 模式。
- TUN 使用 `mips` 用户态协议栈，`auto-redirect` + `auto-route`，不依赖宿主机 nftables（设置 `DISABLE_NFTABLES=1`）。
- 使用 `tini` 作为 PID 1 处理信号。
- **本项目采用**：版本锁定 + Releases API 校验、多架构、env 驱动、tini、健康检查参数。

### 2.2 配置生成与安全写入（来自 hhk0571/clash-docker）

- 订阅下载：3 次重试、区分失败原因（HTTP 状态码 / TLS 校验 / DNS / 超时 / 拒绝连接）、不使用宿主机代理环境。
- 配置校验：写入临时文件后用 `mihomo -t -d <dir> -f <candidate>` 验证，失败保留上一份有效配置。
- 原子写入：`mkstemp` + `fsync` + `os.replace`，权限 0600。
- 多用户认证：`authentication: [{username: password}, ...]`，用户名不能含冒号，密码不能含换行/控制字符；`skip-auth-prefixes` 清空。
- 端口环境变量做 ASCII 数字、范围、冲突校验，0 表示关闭端口。
- 常驻进程只做监督，配置解析在子进程完成，降低内存占用。
- **本项目采用**：`-t` 校验 + 原子替换 + 多用户认证校验 + 失败回退 + 分类错误信息。

### 2.3 管理台与旁路由（来自 amw1933/synology-mihomo）

- **单端口架构**：`/` 管理台、`/ui/` 节点面板、`/clash/` 内核 API 反代共用一个端口，内核控制接口只绑 `127.0.0.1`。
- 旁路由模式：host 网络 + TUN + `auto-route` + `dns-hijack: any:53`；客户端只改网关即可。
- 为避免与宿主 DNS 冲突，DNS 监听 `0.0.0.0:1053`，靠 `dns-hijack` 接管客户端 53。
- 无 nftables 时关闭 `auto-redirect`，仅靠 `auto-route`。
- 规则集地址全部可配置，支持新增与恢复默认。
- 改配置后先 `mihomo -t` 校验，再走控制接口热重载，失败兜底重启。
- **本项目采用**：单端口反代、DNS 1053 + hijack、TUN 网关模式、可配置资源源、校验后热重载。

### 2.4 爱快 4.x 安装包规范（来自 CrazyForks/ikuai-bypass）

`.ipkg` 是 `tar.gz`，根目录为插件名子目录：

```
ikuai-mihomo-x86_64.ipkg
└── ikuai-mihomo/
    ├── manifest.json          # name/version/display_name/image/type/requirements...
    ├── readme
    ├── changelog
    ├── app/
    │   ├── docker-compose.yaml
    │   ├── environment
    │   └── option.json        # 安装界面可配置参数
    ├── ui/ico/                # 图标
    ├── log/                   # 日志目录
    └── docker_image.tar.gz    # docker save 后 gzip 的离线镜像
```

关键点：

- 版本格式必须是 `X.Y.Z`（去掉预发布后缀）。
- 镜像用 `DOCKER_BUILDKIT=0 docker build --build-arg TARGETPLATFORM=linux/amd64` 构建，兼容爱快内置 Docker 18.09。
- 安装路径：高级应用 → 应用市场 → 本地安装。
- `option.json` 字段：`attrname`、`label.zh/en`、`default`、`scope`（config/environment）、`type`、`required`、可选 `min/max`。

另有 `mxosd/ikuai-plugins` 框架的 zip 插件包（Release + install.sh），数据只能写 `/etc/mnt/plugins/<name>/data/`，日志写 `/etc/log/`，根分区重启还原。本项目主交付为 `.ipkg`，并额外提供框架 zip 适配说明。

## 3. 技术选型对比

| 维度 | 方案 A：Go 单二进制 | 方案 B：Python + 内嵌前端 | 方案 C：Node.js | 选择 |
| --- | --- | --- | --- | --- |
| 镜像体积 | 小（10–20MB） | 小（Alpine + python3 + py3-yaml ≈ 25MB） | 中（≈ 50MB+） | B |
| YAML 解析/生成 | 需第三方库 | `py3-yaml` 系统包，稳定 | 需 npm 依赖 | B |
| 订阅协议解析 | 手写 | 标准库 base64/json/urllib 足够 | 需依赖 | B |
| 与参考项目一致性 | MlClash/WebClash | hhk0571、synology-mihomo 均为 Python | 少 | B |
| 开发/维护成本 | 高 | 中 | 中 | B |
| 进程监督 | 需自己写 | 标准库 subprocess/socketserver | 需 pm2 | B |

**结论**：后端采用 Python 3（仅依赖 `py3-yaml`），前端采用无构建的原生 HTML/CSS/JS，单镜像内置管理台。这样既与验证过的参考项目一致，也避免把 npm 工具链带进软路由容器。

## 4. 容器网络方案对比

| 方案 | 透明代理能力 | 与爱快冲突风险 | 适用 |
| --- | --- | --- | --- |
| bridge + 端口映射 | 无（仅 HTTP/SOCKS 手动填写） | 低 | 默认安装、只做客户端代理 |
| host 网络 + TUN auto-route | 有（客户端网关指向插件 IP） | 中（需避开 53/9090 等端口，TUN 路由需隔离） | 用户主动开启透明代理时 |

本项目默认 bridge 模式，管理台提供开关；开启透明代理时由安装界面/运维步骤切换到 host 网络（提供单独的 compose 变体），并强制：

- DNS 监听 1053，不占爱快 53；
- `auto-redirect: false`，避免依赖 nftables；
- 内网段（含 IPv4/IPv6 标准私网段）默认直接路由，不走 TUN；
- 仅接管转发流量，不为爱快本机流量自动加路由（由用户显式勾选）。

## 5. 已确认的内核版本接口

`https://api.github.com/repos/MetaCubeX/mihomo/releases/latest` 返回 `tag_name = v1.19.34`（2026-11-11 发布），资源命名形如 `mihomo-linux-amd64-v1.19.34.gz`。本项目将版本列表做成可配置源，支持校验与在线更新。
