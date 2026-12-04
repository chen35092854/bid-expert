---
name: bid-workbuddy
description: 在 WorkBuddy 本地工作区编制或继续编制招标项目技术投标文件、技术标、投标技术方案书。负责初始化当前项目、资料登记、条款与评分响应、章节纲要、正文复审和 Word 合稿。用户提出“我需要编写某某投标文件技术方案书”、恢复已有投标项目或试跑虚构标包时使用。
---

# 招投标专家

以下路径均相对本 Skill 的安装目录。用已加载的 SKILL.md 定位安装目录，调用脚本和参考资料时使用实际路径。

1. 取 WorkBuddy 当前本地任务选择的工作目录作为项目根目录。用户明确给出另一个本地项目目录时使用该目录。只有当前目录无法识别时，请用户选择目录。按顺序读取 [A0 主协调 Agent](runtime/agents/coordinator.md) 和 [正式协调规则](runtime/skills/bid-workflow-coordination/GUIDE.md)。
2. 用本机 Python 3.10 或更高版本调用 `scripts/start_project.py --workspace "实际项目目录"`。macOS 通常使用 `python3`，Windows 可使用 `py -3`。由 WorkBuddy 执行命令并按实际结果推进。用户明确要求试跑虚构图书馆标包时附加 `--demo`，并使用练习目录。已有项目会返回实际状态。
3. 按返回的 `next` 和 [交接约定](runtime/skills/bid-workflow-coordination/references/workflow.md) 执行。普通工作流命令调用安装目录内的 `runtime/tools/bid_workflow.py`，项目参数始终为所选目录。已有招标资料时核对目录和适用标包，再按本次请求登记；缺资料时回传 `01-原始资料/` 位置和需要用户提供的资料。
4. 按角色编号读取 `runtime/agents/` 的对应定义，按脚本返回的技能名读取 `runtime/skills/<技能名>/GUIDE.md`。这些随包指南由入口 Skill 调度。按正式规则展示待确认成果和快照，收到用户明确确认后登记。A5 使用独立任务或真实的独立委派。当前客户端缺少独立委派时，提供独立任务的交接文件和快照，并等待审查记录。
5. 到达 `handoff` 后，按 [Word 合稿](runtime/docs/Word模版与合稿导出.md) 及适用的 [评审索引](runtime/docs/评审索引回填与交付核对.md) 办理。使用安装目录的工具和依赖清单，将成稿保存到项目的 `07-交付/`。补件、依赖或权限不足时说明具体原因。

[详细使用手册](runtime/使用手册.md)
