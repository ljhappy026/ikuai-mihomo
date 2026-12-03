# 部署说明（爱快 4.x）

## 0. 前置检查

| 项目 | 要求 |
| --- | --- |
| 固件 | 爱快 4.x（应用市场支持 `.ipkg` 本地安装） |
| 架构 | x86_64（当前 ipkg 包为 amd64；arm64 需自行用 `build.sh` 构建改包） |
| 内存 | 建议 ≥ 256MB 可用 |
| Docker | 爱快插件中的 Docker 服务可用；内置 Docker 18.09 用 `DOCKER_BUILDKIT=0` 构建 |
| 端口 | 管理台 9090、代理 7890 未被其它服务占用 |
| TUN | 透明代理需要 `/dev/net/tun`；仅客户端填代理时不需要 |

SSH 检查（可选）：

```bash
ls -l /dev/net/tun          # 透明代理需要
sysctl net.ipv4.ip_forward  # 应为 1
```

## 1. 构建安装包

在具备 Docker 的构建机上：

```bash
cd ikuai-mihomo
bash build.sh 1.0.0
```

输出：

```
packaging/ikuai-ipkg/ikuai-mihomo-x86_64.ipkg
```

构建脚本做三件事：

1. 用 `DOCKER_BUILDKIT=0` 构建 `ikuai-mihomo:ikuai` 镜像（兼容爱快 Docker 18.09）
2. `docker save | gzip` 生成 `docker_image.tar.gz`
3. `tar -czf` 打包为 `.ipkg`

## 2. 应用市场本地安装

1. 爱快控制台 → **高级应用 → 应用市场 → 本地安装**
2. 上传 `ikuai-mihomo-x86_64.ipkg`
3. 安装参数：
   - **管理台端口**：默认 `9090`（浏览器访问用）
   - **客户端代理端口**：默认 `7890`
   - **时区**：`Asia/Shanghai`
4. 等待容器启动（首次需加载离线镜像，约 1–3 分钟）

## 3. 首次配置

1. 浏览器打开 `http://爱快IP:9090`，默认密码 `admin`
2. **立即修改管理密码**（运行状态页底部）
3. 「配置订阅」→ 添加订阅并立即更新；或「一键导入」粘贴节点分享链接
4. 「运行状态」→ 检查连通性、测速、切换节点
5. 「客户端代理配置」→ 添加账号（建议每个家庭成员一个账号）

客户端填写示例：

- 代理类型：HTTP 或 SOCKS5
- 地址：爱快 IP
- 端口：7890
- 用户名 / 密码：第 5 步创建的账号

## 4. 启用透明代理（可选）

> 默认安装已使用 host 网络 + TUN，但**必须手动打开面板开关**才会生成 TUN 配置。

1. 确认 `/dev/net/tun` 存在；若容器因缺少 TUN 设备无法启动，请删除 `app/docker-compose.yaml` 中的 `devices` 段后重装，此时只能使用客户端代理模式。
2. 面板「运行状态」→ 打开「本机透明代理」
3. 爱快控制台 → **网络设置 → DHCP 设置 → DHCP 静态分配** → 选择目标设备 → 网关填写爱快 IP（本插件与爱快同宿主），DNS 保持不变
4. 在目标设备上验证：

```bash
curl -s https://www.baidu.com -o /dev/null -w '%{http_code}\n'   # 国内直连
curl -s https://api.ipify.org                                    # 出口应为节点 IP
```

注意：

- 不要把爱快自身的网关/DNS 指向插件，避免环路
- 插件重启期间被指向它的设备会短暂断网，这是旁路由方案的固有代价
- 需要回退时，关闭面板开关并把设备网关改回原值

## 5. 仅客户端代理模式（bridge）

若不需要透明代理或 TUN 不可用，使用 `docker-compose.yml`：

```bash
docker build --build-arg TARGETPLATFORM=linux/amd64 -t ikuai-mihomo:local .
mkdir -p data
docker compose up -d
```

此时容器不会改动宿主路由表，仅提供 `9090` 管理台与 `7890` 代理端口。

## 6. 数据位置

ipkg 安装后数据目录由爱快应用框架管理，对应容器内 `/data`。请定期备份该目录（含 `config/`、`geo/`、`users.json`、`rules.json` 等）。

## 7. 常见安装问题

| 现象 | 处理 |
| --- | --- |
| 上传 `.ipkg` 提示格式错误 | 确认为 `tar -czf` 包，根目录为 `ikuai-mihomo/`，内含 `manifest.json` |
| 容器起不来，日志报 `no such file or directory: /dev/net/tun` | 宿主无 TUN 设备，删除 compose 的 `devices` 段重装 |
| 管理台打不开 | 检查端口是否被占用；用 `docker logs ikuai-mihomo-*` 查看 |
| 内核反复重启 | 订阅配置非法，面板会保留上一份有效配置；到日志页查看校验错误 |
