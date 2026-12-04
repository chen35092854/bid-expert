# 正式协调入口的命令与交接

在工具仓库根目录运行 Python 3。把示例中的 PROJECT 替换为项目目录，路径有空格时保留引号。

~~~sh
python3 tools/bid_workflow.py "PROJECT" init
python3 tools/bid_workflow.py "PROJECT" status
~~~

将原始资料放入 01-原始资料，再按状态返回的 file 写入登记清单及各阶段成果。提交命令涵盖 intake、requirements、strategy、outline-章号和 body-章号。

~~~sh
python3 tools/bid_workflow.py "PROJECT" submit intake
python3 tools/bid_workflow.py "PROJECT" approve intake --version "用户确认的快照"
python3 tools/bid_workflow.py "PROJECT" chapters 01 02 03
python3 tools/bid_workflow.py "PROJECT" submit strategy
~~~

章节编号来自 A2 全篇规划，章号为不重复的数字标识，输入顺序即处理顺序。变更章序会要求重新提交并确认规划。人工预留章仍走版本交接。正文文件写入规定标题即可，用相应的审纲、正文审查记录核对留空要求。

章纲使用 `04-章节纲要/序号-章节标题.md`，例如 `04-章节纲要/01-需求理解程度.md`，对应流程目标 `outline-01`。无已存章纲时，`status` 可从对应章节需求理解的文件名给出建议路径。既有纯序号文件仍可读取，迁移时同一章号只保留一个文件。单独更名保留受审快照；修正审查报告中的文件链接后，以状态返回的当前确认快照为准。

正文使用相同文件名，存于 `05-章节正文/`，例如 `05-章节正文/01-需求理解程度.md`。工具从章纲选择新正文的路径，并兼容既有的纯序号正文。正文外的自查文件单列为 `序号-自查.md`。更名时同步更新正文自查、审查报告中的直接链接。

A5 在 review_file 对应的 Markdown 中保留完整问题单、依据及结论，并附以下两行。填写 status 返回的待审快照全文。正文审查的可放行用语为「可进入下一阶段」。

~~~text
审查结论：建议提交用户确认
受审快照：此处填写工具返回的受审快照
~~~

报告完成后重新读取 status。只有输出 approve 才将批准快照交用户确认。审查快照与批准快照用途不同。正文需退修时，使用 revise 的快照，在用户确认方向后登记。

~~~sh
python3 tools/bid_workflow.py "PROJECT" revise body-01 --version "当前退修快照" --direction "用户确认的修改方向"
~~~

项目状态在 00-项目控制/workflow.sqlite3 保存。重新打开 Codex 时读取 status，按 next 继续。标准路径存放当前稿件，定点返修前应按项目约定另存历史稿和原审查记录。工具绑定当前文件、审查及上游批准快照，并记录提交、确认和返修事件。新增会议纪要或其他相关材料由 A1／S2 登记、核实并关联到所支持的结论。现行入口按 01-原始资料 目录整体计算资料快照，目录变化会提示重新核对资料版本。

## 批处理交接

已确认响应策略且用户要求启动批处理时执行一次 `start-batch`。此后由 A0 持续调度，恢复时从 `status.next` 继续。Python 入口负责状态和快照校验，A0 使用当前环境的角色委派能力实际调用 Agent。

~~~sh
python3 tools/bid_workflow.py "PROJECT" start-batch
python3 tools/bid_workflow.py "PROJECT" status
python3 tools/bid_workflow.py "PROJECT" advance-batch outline-01 --version "batch-pass 返回的快照"
python3 tools/bid_workflow.py "PROJECT" advance-batch body-01 --version "batch-revise 返回的快照" --chapter-local
~~~

| 动作 | A0 持续执行 |
| --- | --- |
| prepare | 交 A3 按已确认策略补写目标纲要。已有初稿可复用。写完直接读取状态，待全部齐备后再按序提交。 |
| submit | 有现成初稿时登记提交；缺初稿或含 revision 时，交指定 A3 或 A4 写作。返修须把报告问题编号、修改要求、关闭条件和所审版给写作角色，保持报告供本轮返修核验。写完登记当前目标的 submit。 |
| review | 交独立的 A5 审查状态指定的文件及快照。复审逐项检查原问题的关闭条件。报告落盘后重新读取状态。 |
| batch-pass | 用同一快照执行 advance-batch，登记 A5 自动放行。纲要顺序全部放行后进入正文。正文依章节顺序写作、审查并放行。 |
| batch-revise | 读报告并判断范围。有明确修改要求和关闭条件且只涉及本章时，带 --chapter-local 调用 advance-batch，随后按 submit 分派。同章复审通过前不切下一章。 |
| resolve / restore | 先排查缺证或稿件及报告版本变化，经授权恢复准确版本或补齐资料再重读状态。触及上游确认的策略、章界、承诺或证据且不能在章内解决时，按正常流程处理依据。 |
| handoff | 所有正文均已放行，交付本轮编写和审查结果。按另行确认的合稿或交付任务处理后续。 |

批处理中 A5 的通过结论仍用现有固定措辞。退修报告应有问题、依据、修改要求和关闭条件，并写明 `返修范围：本章` 或具体的上游返修范围。仅对 A5 报告允许的章内修订登记自动返修。既有报告缺少这一行时，A0 可从具体问题和关闭条件逐项核对范围。连续返修时沿用问题编号和关闭证据；若同一问题经核查无法依现有依据关闭，说明具体阻塞。
