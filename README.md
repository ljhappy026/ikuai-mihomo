# iKuai Mihomo

基于 [mihomo（Clash.Meta）](https://github.com/MetaCubeX/mihomo) 内核的爱快 4.x Docker 代理插件。单镜像内置中文 Web 管理台，支持应用市场 `.ipkg` 本地安装。

> 本项目仅用于个人合法的网络学习与自用场景，不内置、不分发任何订阅或节点信息。请遵守所在地区法律法规与服务条款。

## 功能

- **内核管理**：版本校验、在线检查新版本、一键更新、失败保留旧版本
- **运行状态**：百度 / GitHub / Google / Instagram 连通性检查；节点实时延迟测试与手动切换；总代理开关；三种代理模式
- **透明代理**：开启后局域网设备只改网关即可走代理；DNS 监听 1053 + `dns-hijack`，不抢爱快 53
- **多用户认证**：HTTP / SOCKS5 同一端口，一人一账号，账号增删改与启停
- **订阅管理**：手动 / 定时更新，记录最后成功时间；Clash YAML、SS、SSR、VMess、VLESS、Trojan、Hysteria 一键导入
- **节点管理**：Ping / TCPing / URL 三种测速；在线编辑、删除、手动新增
- **规则管理**：GeoIP / Geosite 多备选源、手动与定时更新、成功时间记录；规则集地址全部可配置
- **规则列表**：直连（域名 / IP）优先级最高且全局生效；代理列表；IPv4/IPv6 局域网段预置
- **日志**：系统运行日志与客户端代理访问日志（时间 / 来源 IP / 账号 / 目标），支持刷新与清空
- **定时任务**：订阅、GeoIP、Geosite、内核检查均可单独开关与自定义周期

## 快速开始

### 方式一：爱快 4.x 应用市场本地安装（推荐）

1. 在装有 Docker 的机器上执行 `bash build.sh 1.0.0`，生成 `packaging/ikuai-ipkg/ikuai-mihomo-x86_64.ipkg`（图标由 `scripts/gen-icon.py` 自动生成，无需手工准备）
2. 爱快控制台 → **高级应用 → 应用市场 → 本地安装** → 上传该 `.ipkg`
3. 安装参数：管理台端口默认 `19090`（映射至容器内 9090）；客户端代理端口在安装包中固定为 `17891`（映射至容器内 7890，无需填写）
4. 浏览器打开 `http://爱快IP:19090`，默认管理密码 `admin`，**登录后立即修改**

详细步骤见 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)。

### 方式二：源码构建 / 普通 Docker

```bash
docker build --build-arg TARGETPLATFORM=linux/amd64 -t ikuai-mihomo:local .
cp data/.gitkeep data/ 2>/dev/null || mkdir -p data
docker compose up -d
```

访问 `http://宿主机IP:9090`。需要透明代理时改用 `docker-compose.transparent.yml`。

## 目录结构

```
ikuai-mihomo/
├── Dockerfile                 # 多阶段构建，内置指定版本 mihomo 内核
├── docker-compose.yml         # 桥接模式（仅客户端代理）
├── docker-compose.transparent.yml  # host 网络 + TUN 透明代理
├── build.sh                   # 统一构建入口
├── src/backend/               # Python 管理后端（仅依赖 py3-yaml）
│   ├── main.py                # 应用装配与生命周期
│   ├── api.py                 # HTTP 服务与 REST API
│   ├── configgen.py           # mihomo 配置生成与规则优先级
│   ├── kernel.py              # 内核版本、进程、API、热重载
│   ├── parsers.py             # 多协议订阅解析
│   ├── subscriptions.py       # 订阅管理
│   ├── nodes.py               # 节点管理与测速
│   ├── rules.py               # 三组规则列表
│   ├── geo.py                 # GeoIP/Geosite 多源更新
│   ├── proxyfront.py          # HTTP/SOCKS5 认证前置 + 访问日志
│   ├── tasks.py               # 定时任务
│   └── util.py                # 校验与原子写入
├── web/                       # 原生 HTML/CSS/JS 管理前端
├── packaging/ikuai-ipkg/      # 爱快 4.x 本地安装包
└── docs/                      # 架构、部署、升级、测试、排错文档
```

## 配置持久化

所有状态位于容器 `/data`（安装包挂载到应用数据目录）：

```
settings.json / users.json / subscriptions.json / nodes.json
rules.json / sources.json / tasks.json / metadata.json
config/config.yaml (+ .bak)  geo/*.dat|metadb  kernel/  logs/  backup/
```

配置写入采用「临时文件 → 内核 `-t` 校验 → 原子替换 → 热重载」，失败保留上一份有效配置。

## 端口

| 端口 | 用途 |
| --- | --- |
| 9090 | Web 管理台 / REST API / `/ui/` 节点面板 / `/clash/` 内核 API 反代 |
| 7890 | 客户端 HTTP / SOCKS5 认证代理 |
| 17890 | mihomo 内部 mixed 端口，仅绑 127.0.0.1 |
| 9091 | 内核控制接口，仅绑 127.0.0.1 |
| 1053 | DNS 监听，避免占用爱快 53 |

## 文档

- [参考项目检索与技术选型](docs/01-reference-research.md)
- [架构设计](docs/02-architecture.md)
- [部署说明](docs/DEPLOYMENT.md)
- [升级说明](docs/UPGRADE.md)
- [测试指引](docs/TESTING.md)
- [已知风险与排错](docs/TROUBLESHOOTING.md)

## 许可

MIT © ljhappy026
