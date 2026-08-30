# 生产发布（Pkg）

镜像是**搬家用的整间厨房**；工号隔离仍是镜像里的 **Warden**（unshare 视图）。不要改成一人一个容器。

## 一次上线

在仓库根目录：

```bash
cp .env.example .env   # 填网关和 TENANTVIEW_SERVE_TOKEN
# 任意强随机：
#   openssl rand -hex 16
export TENANTVIEW_SERVE_TOKEN=...   # compose 会读；0.0.0.0 无 token 会拒绝启动
export TENANTVIEW_UID=$(id -u) TENANTVIEW_GID=$(id -g)

docker compose -f deploy/compose.yml up --build -d
curl -fsS http://127.0.0.1:8787/health
```

员工盘挂在宿主 `data/`：`profile/{工号}` 可写，`skills/` 全公司只读，`dept/` 按 `org.json` 花名册只读挂入。密钥不要打进镜像。

## 能力与用户体验

| 入口 | 行为 |
|---|---|
| `GET /health` | 版本、Hermes 是否在、data 路径、cron 是否在转。给编排探活，不鉴权 |
| `POST /v1/chat` | 短问当场回。Header `X-Employee-Id` 绑工号 |
| `POST /v1/jobs` | 立刻 202「已受理」，进度在该工号 `/profile/jobs/` |
| `GET /v1/jobs` | 只列出**当前工号**的任务 |
| 8 点待办 | `data/cron.json` 工号名单；`serve` 每 30s tick，同一分钟不重复触发 |

公网/容器内 `0.0.0.0` **必须**设 `TENANTVIEW_SERVE_TOKEN`，请求带 `Authorization: Bearer …`。本机调试仍可 `./tv sv` 绑 `127.0.0.1` 免 token。

## 嵌套 Warden 权限

容器里还要 `unshare --user --mount --pid --mount-proc`。本机内核上 **SYS_ADMIN 不够**（`mount /proc` 被拒），需要 `privileged: true`。容器进程用户必须和 `data/` 属主一致（`user: ${TENANTVIEW_UID}:${TENANTVIEW_GID}`），否则 userns 里盘上文件是 `nobody`，员工写 workspace 会 Permission denied。

```bash
export TENANTVIEW_UID=$(id -u) TENANTVIEW_GID=$(id -g)
bash deploy/smoke.sh
```

`deploy/compose.yml` 默认 privileged。Hermes 若镜像内没有 slirp4netns，会回退到容器的 host-net，只通 Qwen 网关即可对话。

## 镜像档

| target | 含什么 | 何时用 |
|---|---|---|
| `runtime` | TenantView + Warden | `deploy/smoke.sh`、隔离回归 |
| `release`（默认） | 再装 Hermes `v0.20.6` 到 `/opt/hermes` | 生产对话 |

构建不从 GitHub 直拉（此网络 ADD 会 EOF）。本机构建：

```bash
bash deploy/build-release.sh
```

它把已装 Hermes **源码**（不含 `.venv`）打进 `deploy/.cache/`（gitignore），再 `uv sync` 进镜像。不要把整个 `~/.hermes` 当 Docker 上下文。

## 性能（已有结论，不靠一人一容器）

空闲只有编排进程；Hermes 按对话/任务段进 Warden。冷启动相对短生命周期 Docker 约 1.5×，空闲相对一人一常驻容器仍赢。生产不要为了「感觉隔离」把租户打成 N 个容器。

## 可维护性

- 代码只在镜像层；用户盘和 `.env` 在宿主，换机器 = 拉镜像 + 挂 `data/` + 密钥
- `GET /health` 给 compose/负载均衡探活
- cron 状态在 `data/.cron-fired.json`（控制面，不是某个工号目录）
- 升级：重建镜像，不动 `data/`
