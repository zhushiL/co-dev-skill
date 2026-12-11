# co-dev-skill

一个将 **Antigravity CLI（`agy`）** 与 **Codex CLI（`codex`）** 紧密串联的协同开发 Agent Skill。

## 协同流程

| 阶段 | CLI 工具 | 模型与思考强度 | 权限模式 | 职责与产出 |
| :--- | :--- | :--- | :--- | :--- |
| **1. 规划方案** | `agy` | `gemini-4-neon-high` | `--mode plan --sandbox`（只读） | 读取需求与真实代码库，输出简洁的初版工程方案（`plan_rN.md`） |
| **2. 交叉评审** | `codex exec` | `gpt-6.2-astra`（首轮全量审阅 `xhigh` → 复审轮 `high`） | `read-only` + 严格 JSON Schema | 对照仓库逐项核查方案；双方在同一会话内多轮来回修订，直到达成一致（`APPROVED`） |
| **3. 执行开发** | `codex exec` | `gpt-6.2-sol`（`high`） | `workspace-write` | 严格按共识方案（`consensus_plan.md`）完成编码与验证，输出执行报告（`execution_report.md`） |

### 核心特性
- **双向平等互审**：Neon 与 Astra 为平级评审关系。Neon 需逐条对照代码核实 Astra 提出的问题，明确选择 `ACCEPT`（采纳）、`ALTERNATIVE`（给出更优替代方案）或 `REJECT`（附 `path:line` 证据反驳），不盲从妥协；Astra 复审时若证据成立必须撤回问题。
- **持久化上下文**：规划与评审分别通过 `agy --conversation` 和 `codex exec resume` 延续同一会话，多轮讨论保留完整上下文。
- **简洁规整、拒绝冗余**：全链路强制约束代码简洁清晰，不写冗余代码与过度抽象，除非需求明确要求，否则不额外堆砌历史兼容层或回退 shim。
- **不确定即询问人类**：任意阶段（规划、评审、实现）遇到无法从代码库确定的高影响歧义，立即暂停（退出码 `3`）并输出具体问题，绝不擅自猜测；人类回答后无缝续接原会话。

## 安装方式

前置条件：本机已安装并登录 `agy` 与 `codex`（均在 `PATH` 中），Python 3.10+（仅使用标准库，零第三方依赖）。

```bash
git clone https://github.com/zhushiL/co-dev-skill.git ~/.agents/skills/co-dev

# 挂载到 Antigravity（IDE / 桌面端 / agy CLI）
mkdir -p ~/.gemini/config/skills
ln -sfn ../../../.agents/skills/co-dev ~/.gemini/config/skills/co-dev

# 挂载到 Codex（CLI / App）
mkdir -p ~/.codex/skills
ln -sfn ../../.agents/skills/co-dev ~/.codex/skills/co-dev
```

## 使用方式

### 1. 在对话中自然语言触发
在新的 Antigravity 或 Codex 会话中提及 `co-dev` 或 `协同开发`，例如：
- 「用 co-dev 协同开发：给项目新增 xxx 功能」
- 「让 Neon、Astra、Sol 协同开发这个需求，先只出共识方案（`--plan-only`）」

### 2. 直接运行编排脚本
```bash
# 端到端自动协同开发
python3 ~/.agents/skills/co-dev/scripts/co_dev.py \
  --workspace "/path/to/repo" \
  --task "你的开发需求描述"

# 仅跑到 Neon 与 Astra 达成一致后暂停，审阅 consensus_plan.md 后再交给 Sol 执行
python3 ~/.agents/skills/co-dev/scripts/co_dev.py \
  --workspace "/path/to/repo" \
  --task-file "/path/to/spec.md" \
  --plan-only

# 在需要人类回答（退出码 3）、僵持仲裁（退出码 2）或 --plan-only 后继续执行
python3 ~/.agents/skills/co-dev/scripts/co_dev.py \
  --resume-run "~/.cache/co-dev/runs/<run_id>" \
  --guidance "你的回答或仲裁意见"
```

常用可选参数：
- `--max-rounds N`：单次调用最大协商轮数（默认 `5`）
- `--rereview-effort high|xhigh`：Astra 复审轮思考强度（默认 `high`）
- `--worktree`：让 Sol 在独立 Git worktree 中开发
- `--dry-run`：检查环境与配置，不调用模型、无磁盘副作用

### 退出码说明
- `0`：`COMPLETED`（全部完成）或 `CONSENSUS_REACHED`（`--plan-only` 模式已达成共识）
- `3`：`NEEDS_HUMAN_INPUT` — 存在不确定问题，已暂停等待人类决策
- `2`：`IMPASSE` — 达到最大轮数仍未达成一致，拒绝在无共识下修改代码
- `1`：运行异常（可查看运行目录下的 `*.stderr.log` 并通过 `--resume-run` 重试）

## 目录结构

```text
co-dev-skill/
├── SKILL.md                     # Skill 主定义与 Agent 执行手册
├── README.md                    # 中文项目说明与安装指南
├── scripts/
│   └── co_dev.py                # 零依赖 Python 3 编排脚本
├── resources/
│   └── review_schema.json       # Astra 评审输出的严格 JSON Schema
└── references/
    └── cli-flags.md             # 实测验证的 agy / codex 参数与会话恢复说明
```

## 开源协议

本项目基于 [MIT License](./LICENSE) 开源。
