# TenantView

[English](README.en.md)

企业内部助手控制面：一套安装、一台共享 Host，按**工号**切开文件系统视图。员工侧是「我的助手」；机器上不是一人一容器、一人一个 Gateway。

**TenantView** 是产品和控制面（绑工号、HTTP、任务与定时）。**Warden** 是对内的锁：某次执行里只看见本人 `/profile`、全公司只读 `/skills`，以及花名册上所属部门的 Skill。Hermes（或其它 Agent）整进程进这把锁里跑，闲了就停。

## 谁该用

- 要在公司里给每人一个助手，但不想为每个人常驻一套沙盒 / Docker / Gateway
- 个人文件与记忆互不可见；公司与部门能力只读共享
- 短问当场回；较长任务先受理再给进度；定时待办按工号触发

隔离是**执行视图级**（别人的路径不存在），不是虚拟机。不要把它说成内核级隔离。

## 仓库里有什么

```
tenantview/     控制面与 Warden
fsagent/        旧包名别名（本版 `python3 -m fsagent` 仍可用）
data/           默认租户盘（git 里是假工号种子）
deploy/         一个应用镜像 + compose
tv              CLI（等同 python3 -m tenantview）
tests/
```

## 怎么跑

密钥放在 `.env`（已 gitignore），模板见 `.env.example`。模型网关是 OpenAI 范式：`POST /v1/chat/completions`。

```bash
python3 -m pip install -e .
# 或直接：
./tv -h
```

工号一律 `-u`。本地假工号：`1886`、`1699`。

```bash
# 在工号 Warden 里跑命令
./tv x -u 1886 -- cat workspace/marker.txt

# 隔离冒烟
./tv probe

# 在工号 Warden 里跑 Hermes
./tv h -u 1886 -m '读取 /profile/workspace/marker.txt'

# 控制面（默认 127.0.0.1:8787）
./tv sv
# POST /v1/chat    Header X-Employee-Id 绑工号（优先于 JSON）
# POST /v1/jobs    立刻 202；进度在该工号盘上
# GET  /v1/jobs    只看见本人的任务

# 生产：一个容器，Warden 仍按工号（需 privileged，容器 uid 等于 data/ 属主）
bash deploy/smoke.sh
# docker compose -f deploy/compose.yml up --build
```

| 日常 | 缩写 |
|---|---|
| `serve` | `sv` |
| `exec` | `x` |
| `hermes` | `h` |
| `chat` | `c` |
| `job` | `j`（`s` / `g` / `ls` / `c`） |
| `cron-tick` | `cron` |
| `skills-sync` | — |

`python3 -m fsagent` 和 `FSAGENT_*` 这一版仍能用，下一版会删。

私有网关形如 `http://<host>:<port>/v1`（端口用冒号）。模型名默认 `Qwen3.0`。

## Skill 与依赖

- **公司** `data/skills/`：全员只读
- **部门** `data/dept/<部门>/skills/`：只挂花名册 `data/org.json` 里该工号所属部门
- **个人** `data/profile/<工号>/skills/`：仅本人可写；不能覆盖公司/部门同名
- 组合用 pack（`kind: pack` + `uses`），不拷贝目录
- 公司/部门 Python 依赖用一份 `uv` 环境：`./tv skills-sync`，jail 内只读，不要每人 `pip install`

## 非目标

- 不声称已具备内核级 / 虚拟机级隔离
- 不默认一人一容器、一人一个 Gateway
- 本仓库不对接真实 SSO；用假工号即可试用
- 不做公开 Skill 市场或上架审批（发布仍走控制面改盘）
