# 招投标专家

用于技术标的资料登记、响应策略、分章编写、独立审查和 Word 合稿，面向 WorkBuddy、Trae 和 Codex 等本地工具。

## 支持环境

| 工具 | 使用方式 |
| --- | --- |
| WorkBuddy | 本次技能 ZIP 已完成客户端试用，可按下方步骤导入。 |
| Trae | 可在本地工程中读取仓库的 Agent、流程指南和 Python 脚本。原生技能安装和独立 Agent 交接待验证。 |
| Codex | 可在本地工作区按正式工作流运行。当前 ZIP 的安装入口按 WorkBuddy 组织。 |

## WorkBuddy 安装和启动

1. 下载 [WorkBuddy 技能 ZIP](release/bid-expert.zip)。
2. 打开 WorkBuddy 的「技能 → 添加技能 → 上传技能」，拖入 ZIP。
3. 新建本地任务，选择投标项目专用文件夹，输入「我需要编写某某项目投标文件技术方案书」。

首次练习时，可选择单独的空目录，输入「请使用招投标专家运行虚构图书馆设备巡检标包」。GitHub 下载的技能 ZIP 名为 `bid-expert.zip`，可直接上传。完整步骤见[使用手册](bid-workbuddy/runtime/使用手册.md)。

需要本机 Python 3.10 或更高版本。Word 导出依赖记录于 [requirements-word.txt](bid-workbuddy/runtime/tools/requirements-word.txt)。跟踪项目状态时，请在 WorkBuddy 继续使用同一个项目目录。

## 仓库内容

- [入口 Skill](bid-workbuddy/SKILL.md)及随包 Agent 指南和流程工具
- [项目初始化脚本](bid-workbuddy/scripts/start_project.py)
- [虚构标包与通用样板](bid-workbuddy/runtime/examples)
