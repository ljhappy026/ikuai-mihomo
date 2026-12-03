# 第二步：爱快 4.x 适配架构设计

## 1. 设计目标

1. 单一镜像内同时运行 mihomo 内核、认证前置代理、Web 管理台，对外只暴露管理端口。
2. 所有状态落在 `/data`，容器重建不丢配置。
3. 默认桥接网络，透明代理作为显式开关；不占用爱快自身的 DNS/管理端口。
4. 配置变更先校验再原子替换，失败自动回退。
5. 兼容爱快内置 Docker 18.09（`DOCKER_BUILDKIT=0` 可构建）。

## 2. 目录结构

镜像内：

```
/usr/local/bin/mihomo          # 代理内核（版本化管理）
/app/backend/*.py              # 管理后端
/app/web/                      # 管理前端静态资源
/entrypoint.sh                 # 启动脚本（tini 管理）
/work/                         # 临时校验目录
```

持久化挂载 `/data`：

```
/data/
├── settings.json              # 面板设置（管理员密码哈希、端口、模式、透明代理开关…）
├── users.json                 # 代理多用户账号
├── subscriptions.json         # 订阅列表与最后成功时间
├── nodes.json                 # 手动新增节点
├── rules.json                 # 直连 / 代理 / 局域网 IP 三组规则
├── sources.json               # GeoIP / Geosite / 内核 / 订阅等外部源配置
├── tasks.json                 # 定时任务开关与周期
├── metadata.json              # 各资源最后更新成功时间
├── config/
│   ├── config.yaml            # 当前生效的 mihomo 配置（由面板生成）
│   └── config.yaml.bak        # 上一份有效配置
├── geo/
│   ├── geoip.metadb
│   └── geosite.dat
├── kernel/
│   ├── mihomo-<version>       # 历史内核，便于回滚
│   └── current -> mihomo-<version>
├── logs/
│   ├── system.log             # 内核启动/配置加载/更新/报错 + 后端日志
│   └── access.log             # 客户端代理访问记录（时间/来源IP/账号/目标）
└── backup/                    # 配置备份（保留最近 10 份）
```

**为什么不用 sqlite**：爱快容器环境资源有限，JSON + 原子写入已经满足单机配置需求，且便于用户直接查看/备份。并发写入由后端单进程加锁串行化。

## 3. 进程模型

```
tini (PID 1)
└── python3 main.py
    ├── mihomo 子进程             # 内核（stdout/stderr → system.log）
    ├── ThreadingHTTPServer       # Web 管理台 + REST API（0.0.0.0:9090）
    ├── ProxyFrontServer          # HTTP/SOCKS5 认证前置（0.0.0.0:7890）
    │                              # 认证成功后转发到内核内部 mixed 端口 17890
    ├── AccessLogPoller           # 轮询 /connections 补充访问日志
    └── TaskScheduler             # 订阅/Geo/内核检查定时任务
```

管理端口 9090 单端口复用：

| 路径 | 内容 |
| --- | --- |
| `/` | Web 管理台 |
| `/api/*` | REST API |
| `/ui/` | mihomo 外部控制面板（metacubexd，可选下载） |
| `/clash/` | mihomo 控制 API 反向代理（带鉴权） |

内核控制接口只监听 `127.0.0.1:9091`，不直接对外。

## 4. 网络与透明代理

### 4.1 默认模式（bridge）

- 容器桥接网络，管理台 9090 映射出来。
- 客户端手动填 `插件IP:7890` 作为 HTTP/SOCKS 代理。
- 不影响爱快路由表、DNS、防火墙。

### 4.2 透明代理模式（host 网络 + TUN）

启用条件：安装时选择 host 网络变体，或运维手工修改 compose；面板开关生成对应 TUN 配置。

关键配置：

```yaml
tun:
  enable: true
  device: MhMomo
  stack: gvisor
  auto-route: true
  auto-detect-interface: true
  auto-redirect: false        # 爱快无 nft 时不依赖 redirect
  dns-hijack:
    - any:53
    - tcp://any:53
dns:
  listen: 0.0.0.0:1053        # 避开爱快 53
  enhanced-mode: fake-ip
  fake-ip-range: 198.18.0.1/16
```

规避冲突的措施：

1. 管理端口/代理端口可配置，默认 9090/7890，安装前检查占用。
2. DNS 只监听 1053，客户端 DNS 由 `dns-hijack` 接管，不抢爱快 53。
3. `auto-redirect: false`，避免与爱快 nftables/iptables 链冲突。
4. 局域网段（含用户自定义）在规则最前部直连，防止转发环路。
5. 不自动改写爱快 DHCP；仅提示用户在 DHCP 静态分配里把目标设备网关指向插件 IP。
6. 提供一键关闭：关闭 TUN 后恢复纯代理模式。

## 5. 配置生成优先级

mihomo `rules` 生成顺序（自上而下匹配，先命中先生效）：

1. **用户直连域名**（DOMAIN / DOMAIN-SUFFIX / DOMAIN-KEYWORD）→ DIRECT
2. **用户直连 IP / CIDR**（IP-CIDR / IP-CIDR6，no-resolve）→ DIRECT
3. **局域网段** IPv4/IPv6 → DIRECT（默认预置，不建议修改）
4. **用户代理域名** → 代理策略组
5. **用户代理 IP / CIDR** → 代理策略组
6. GeoIP / Geosite 规则集（按用户配置启用的规则源）
7. `MATCH` → 默认策略组

全部模式生效：直连与局域网段放在任何策略组之前，因此 global 模式下也直连。global 模式通过 `mode: global` + 直连规则实现（mihomo 的 global 模式会先匹配规则，因此仍然安全）。

## 6. 版本管理

- `sources.json` 中 `kernel.release_api` 可配置（默认 MetaCubeX/mihomo releases API）。
- 启动时读取 `kernel/current/mihomo --version` 或 `-v` 输出解析版本。
- 「检查新版本」调用 releases API，与当前版本比较；「一键更新」下载 gz 解压、校验可执行、写入 `kernel/mihomo-<version>`、切换软链、重启内核子进程。
- 更新失败保留旧版本软链，并记录到 system.log。

## 7. 安全

- 管理台登录密码 PBKDF2-HMAC-SHA256 哈希存储，会话 token 用 `secrets.token_urlsafe` 并写 HttpOnly Cookie。
- 所有 API（除登录）校验会话；`/clash/` 反代同样校验。
- 代理账号密码不写入前端，接口返回时脱敏。
- 输入校验：IP/CIDR、域名、端口、订阅 URL（仅 http/https）、用户名密码字符集。
- 配置文件 0600，目录 0700。
