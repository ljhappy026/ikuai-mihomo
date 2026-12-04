# 已知风险与排错

## 1. 已知风险（务必先读）

| 风险 | 说明 | 缓解措施 |
| --- | --- | --- |
| 内核全局模式与直连冲突 | mihomo 原生 `global` 会跳过所有规则 | 本插件用 `rule` + `MATCH,PROXY` 模拟全局代理，保留直连最高优先级；不要在容器内手工把 mode 改成 global |
| 透明代理单点依赖 | 设备网关指向插件后，插件重启期间设备断网 | 仅对必要设备开启；维护前先关闭开关 |
| 与爱快 DNS 冲突 | 爱快自身占用 53 | 插件 DNS 只监听 1053，靠 `dns-hijack` 接管客户端 DNS；不要把爱快 DNS 指向插件 |
| 与爱快防火墙 / 转发链冲突 | TUN 自动加路由 | `auto-redirect: false`，不写 iptables/nftables 规则；仅启用 `auto-route` |
| fake-ip 导致本地服务打不开 | 域名被解析为 198.18.x.x | 把自建服务域名加入「直连域名」 |
| SOCKS5 UDP ASSOCIATE | 前置认证代理当前主要转发 TCP；UDP 可经透明代理（TUN）处理 | 需要 UDP 代理的客户端建议使用透明代理模式 |
| 明文 HTTP 管理台 | 面板为 HTTP，密码不在公网明文传输范围内 | 仅在局域网使用；不要直接映射到公网 |
| 订阅链接泄露 | 订阅 URL 存于 `subscriptions.json` | 备份文件时注意权限；面板不回显代理密码 |
| 内核更新中断 | 更新期间代理短暂不可用 | 失败自动保留旧内核；在低峰期更新 |
| 设备资源 | mihomo + Geo 数据占用内存 | 建议 ≥ 256MB 可用内存 |

## 2. 安装 / 启动

**`.ipkg` 上传失败**

- 确认为 `tar -czf` 生成的 gzip 包，根目录为 `ikuai-mihomo/`
- `manifest.json` 版本号必须是 `X.Y.Z`
- 包内必须含 `docker_image.tar.gz`、`app/docker-compose.yaml`、`app/option.json`
- 包内必须含 `app/.env`（提供 `HOST_IP` / `APP_PORT_WEB` / `CPUS_LIMIT` / `MEMORY_LIMIT` / `RESTART` 默认值）以及 `log/install.log`、`log/run.log`。这三项缺失时，爱快只导入 Docker 镜像，compose 因变量为空而校验失败，容器不会创建，应用页也没有日志。v1.0.3 起已补齐

**只导入镜像、容器没有创建**

- 确认安装的是 v1.0.3 或更新版本；v1.0.0–v1.0.2 的包缺少 `app/.env` 与 `log/` 文件
- 若必须手工修复旧包：解压 `.ipkg`，在 `app/.env` 写入 `HOST_IP=0.0.0.0`、`APP_PORT_WEB=19090`、`CPUS_LIMIT=0`、`MEMORY_LIMIT=0`、`RESTART=always`，补齐 `log/install.log` 与 `log/run.log` 空文件后重新打包安装
- 临时兜底：在爱快 Docker → Compose 中新建编排，直接粘贴包内 `app/docker-compose.yaml`，并把变量按实际端口替换

**容器反复重启**

```bash
docker logs ikuai-mihomo-<id> --tail 100
```

常见原因：

- `/dev/net/tun` 不存在 → 删除 compose 的 `devices` 项
- 端口被占用 → 修改安装参数中的管理台 / 代理端口
- 配置校验失败 → 到管理台日志页查看，旧配置已保留为 `config.yaml.bak`

**管理台只有 `172.18.20.1` 能打开，`192.168.x.1` 打不开**

- 原因是 compose 把 `${HOST_IP}` 写进了端口映射，爱快在某些情况下会把 `HOST_IP` 注入为 Docker 网桥地址，导致端口只监听 `172.18.20.1`
- v1.0.5 起已去掉 `${HOST_IP}:` 前缀，改为全网卡监听，`http://爱快LAN IP:19090` 和 `http://172.18.20.1:19090` 都可访问
- 旧版本可直接在爱快 Docker → Compose 中把端口改为 `"19090:9090"` 与 `"17891:7890"` 后重建容器

**管理台 404**

- 静态资源路径为 `/app/web`，确认镜像构建时 COPY 完整
- 本地开发时设置 `WEB_ROOT` 环境变量指向 `web/` 目录

## 3. 代理与内核

**内核未运行**

- 查看 `/data/logs/system.log`
- 若出现 `配置校验失败 ... timed out after 60 seconds`，说明是 v1.0.6 及更早版本：`mihomo -t` 会初始化 url-test / fallback 组并做外网健康检查，节点不可达时校验超时，配置无法落盘、内核永不启动。升级到 v1.0.7 即可解决（代理组改为 lazy，校验以本地结构为准）
- 临时处理：删除配置里的 `url-test` / `fallback` 组，或把 `health_check_url` 改为容器内可达地址，再重新应用配置
- 手工校验配置（不要长时间阻塞）：

```bash
docker exec -it <container> timeout 15 /data/kernel/current -t -d /data/config -f /data/config/config.yaml
```

**节点切换报「内核 API 调用失败 PUT /proxies/PROXY：连接被拒绝」**

- 内核没在运行，external-controller（9091）没有监听，并非节点本身问题
- v1.0.7 起会直接提示「内核未运行」，并在校验失败时用上一份有效配置拉起内核
- 在「运行状态」页查看内核是否运行；若未运行，按上一条排查配置校验失败原因

**所有请求失败**

1. 检查「总代理开关」是否开启
2. 检查当前节点延迟测试是否成功
3. 检查订阅是否过期（订阅页「最后成功」时间）
4. 检查 `MATCH` 规则是否存在

**国内网站也走代理**

- 确认「直连列表」包含国内域名；GeoIP 数据是否正常更新
- 检查规则顺序：直连列表必须在代理规则之前（面板自动生成，不要手改 YAML）

**节点测速全部超时**

- 节点本身失效，或本机出网受限
- URL 测试使用 `health_check_url`，可在设置中改为可达地址

## 4. 透明代理

**设备网关指向插件后断网**

- 容器是否 host 网络且 `NET_ADMIN`
- 面板透明代理开关是否打开
- 在宿主执行 `ip route show | grep MhMomo` 确认 TUN 路由存在

**DNS 解析异常**

- 确认 `dns.listen` 为 `0.0.0.0:1053`，未占用 53
- 确认 `tun.dns-hijack` 包含 `any:53`
- 客户端 DNS 指向爱快即可，不需要改

**爱快 Web 后台访问变慢**

- 把爱快管理域名/IP 加入「直连 IP 列表」
- 确认未把爱快整机流量引入 TUN（只改终端设备的网关）

## 5. 数据与更新

**重启后配置丢失**

- 确认 `/data` 是持久挂载，而不是容器可写层
- ipkg 安装时爱快框架是否保留了数据目录

**GeoIP/Geosite 更新失败**

- 面板会依次尝试所有备选源；查看失败原因
- 爱快容器直连 GitHub 偶发超时。v1.0.6 起，内核运行时直连失败会自动改走本机 mihomo 代理，通常重试即可成功
- 若内核未运行，请先导入订阅并确认内核启动，再更新 Geo 资源
- 自定义源需返回 `.dat` 或 `.metadb` 文件，且 > 64KB

**内核检查「没反应」**

- v1.0.5 及以前，检查成功后没有回写检查时间，面板一直显示「从未检查」
- v1.0.6 起检查完成会回写最新版本和检查时间；如仍失败，系统日志会记录具体网络错误

**客户端代理连不上**

- 客户端端口是 **17891**（对外映射），不是容器内端口 7890；v1.0.6 面板已明确提示
- 地址填爱快 LAN IP（如 `192.168.99.1`）或 `172.18.20.1`；v1.0.5 起端口全网卡监听
- 若配置了代理账号，客户端必须填写 HTTP Basic / SOCKS5 用户名密码，否则返回 407
- 可在「日志」页查看访问日志，确认请求是否到达前置代理
- HTTP 代理一直可用；**SOCKS5 在 v1.0.7 及更早版本完全不可用**：前置代理的认证报文多读一字节、且未与上游 mihomo 完成 SOCKS5 握手就转发 CONNECT，客户端表现为连接超时。v1.0.8 已修复
- 客户端 SOCKS5 请选择「用户名密码认证」方式（不是无认证），否则服务端会拒绝
- 国内网络可换用可访问的镜像源

**内核在线更新失败**

- 检查 GitHub Releases 可达性
- `sources.json` 中的 `kernel.release_api` / `download_template` 可改为镜像地址
- 失败时旧内核仍在使用，可稍后重试

## 6. 快速诊断命令

```bash
# 容器日志
docker logs ikuai-mihomo-<id> --tail 200

# 内核版本
docker exec <container> /data/kernel/current -v

# 校验配置
docker exec <container> /data/kernel/current -t -d /data/config -f /data/config/config.yaml

# 查看内核连接
curl -s -H 'Authorization: Bearer <api_secret>' http://127.0.0.1:9091/connections

# 查看规则顺序
head -40 /data/config/config.yaml | tail -20
```

## 7. 上报问题时请提供

- 爱快固件版本、插件版本、内核版本、设备架构
- `/data/logs/system.log` 最后 100 行
- 触发问题的操作步骤与预期/实际结果
