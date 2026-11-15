# 论文检测 Agent 系统说明

本文档记录当前项目中 Agent 系统的设计、启动方式、已实现能力和常见问题，方便后续开发、演示和交接。

> 2026-11-16：改版后工作台的最新功能、需求差距、代码结构与备份结论请先看 [项目文档入口](docs/README.md)。本文保留历次 Agent 记录，下方旧工作流说明不代表当前默认模式。

> 聊天入口默认使用 Jiuwen Core `ReActAgent` 动态模式，格式、术语检查和追问由模型选择工具。教务秘书也可以从聊天提交 PDF 信息提取、批量格式检测及已有批次的报告导出。下文工作流描述对应保留的旧版 `AGENT_MODE=workflow`。

## 任务上下文组织（2026-11-12）

动态模式不再把“最近六轮”作为唯一的对话文字来源。续做一项已核对的 Word 待办时，先提供该任务的目标、已确认范围、缺失项和论文引用，再按任务编号从当前对话的持久消息中取回最多两轮相关片段；与近期片段去重后，聊天背景总量仍最多六轮。用户和助手文字仍分别最多 120、180 字符，这是定向取回和截断，不是语义摘要或上下文压缩。

取回依据是后端记录的 `execution.target.paper_task_id`，而不是文本里出现了某个论文名，也不是回复中列出了所有待办。读取限定在当前账号、角色和对话。相关文字只作理解背景；工具仍单独核对实际已选论文、当前指令及已确认范围。

同时移除了动态模式根据“刚才、继续”等词自动把最近处理的 Word 加入可检测文件的旧分支。已完成论文仍可查询原检测结果，但开始新检查需明确选择/上传论文，或续做有绑定论文的待办；不会仅凭这些词重新检测旧稿。

主要实现：`backend/agent/task_context.py`、`conversations.py` 的 `task_turns()`、`dynamic_service.py` 和 `turn_state.py`。沿用现有 SQLite 与 JSON，不新增表，不删历史，不接入 Embedding 或通用长期记忆引擎。应用改动需重启 Flask 和 Jiuwen Core，前端不需修改。

## 多轮对话回归

在项目根目录运行，不需要启动服务、登录或输入 API Key：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\evaluate_agent.ps1 -Replay
```

默认报告为 `backend/temp/agent_multiturn_replay.json`。用 `-Case previous_conversation_pagination_after_recheck` 单独运行旧对话翻页场景，用 `-Output` 指定报告路径，便于保留改动前后的结果。任何场景失败都会返回非零退出码，报告记录预期与实际状态、缺失信息、检测调用及明细来源。

离线回放使用人工对话、固定的模型响应和模拟检测结果，实际运行 Flask 会话、Jiuwen Core 工具调用、内部接口及临时任务数据库。覆盖模糊追问、补文件、插入闲聊后续做、切换论文、重检后旧对话翻页，以及部分失败后只补做失败项。它验证的是编排和状态行为，不代表模型已经能正确理解所有自然语言。原有真实模型语义评测入口保持不变；`-ValidateOnly` 仍只检查用例清单。

### 真实模型决策评测

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\evaluate_agent.ps1 -Decisions -ValidateOnly
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\evaluate_agent.ps1 -Decisions -Case read_original_run_1
```

第一条只列清单；第二条调用千问做真实决策，会产生 API 费用。Key 未配置时脚本会要求隐藏输入，不写入配置文件。去掉 `-Case` 运行全部 12 个用例（4 类场景各 3 种措辞，共 39 轮）；建议先单跑一个。仍然不需要启动项目服务，不读取正式数据库、真实论文或实际知识库。评测通过 Flask 的真实会话和内部工具路由运行，输入、规则资料和检测结果均为人工构造。

默认报告 `backend/temp/agent_decision_evaluation.json` 记录模型解读、实际检测调用、明细页和检测来源。错误启动检测、重复检测、读错论文或读错检测轮次单独标为关键失败；答复文本保留供人工复核，不按固定措辞打分。场景某轮失败时跳过该场景后续依赖轮次；模型账户或运行环境不可用时停止整次评测。退出码 `0` 为全部通过，`1` 为场景失败，`2` 为运行受阻或参数错误。

**2026-11-07 实测基线**：首轮 9/12 通过（实际执行 33 轮）；明确检查范围的口语表达和附件状态问答修正后，完整复跑 **12/12 通过，39/39 轮完成，0 个关键失败**。原始结果保留在 `backend/temp/agent_decision_evaluation.json`，修正后的报告为 `backend/temp/agent_decision_evaluation_post_fix.json`。这验证的是这组用例的编排和工具行为，不是检测算法准确率或对任意问法的泛化能力。人工抽查发现个别答复暗示可继续查看论文原文片段，但当前明细工具只返回检测器保存的诊断说明；后续需单独评测答复是否超出工具证据。

### 多轮自然表达实测

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\evaluate_agent.ps1 -Multiturn -ValidateOnly
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\evaluate_agent.ps1 -Multiturn -Case multiturn_reference_details_1
```

`-Multiturn` 使用独立的 12 个用例、30 轮对话：已有旧稿时不要擅自拿它检测；重开浏览器会话后用简短回复加附件续做；两项待办无法区分时先追问，点名补稿后校验原待办编号和另一项是否原样保留；追问参考文献时读取同一轮的对应模块。默认报告为 `backend/temp/agent_multiturn_decisions.json`，不会覆盖基线。第二条会调用真实模型；仅使用人工对话、模拟检测结果和隔离数据库。评分看任务状态及真实工具调用，不要求答复逐字匹配。

**2026-11-08 实测**：初测 3/4 通过，发现缺附件的新检查请求可能被当成普通问答。区分任务发起与功能问答后，完整一轮 10/12 通过（25/27 轮执行，0 个关键失败），另发现明确类型的待办有时被多问一次，以及参考文献模块别名未被明细工具接受。补充范围识别说明、允许明细工具解析参考文献的已知别名后，定向复测 3/3 通过（7/7 轮，0 个关键失败）。最终改动未再完整复跑 12 个用例；这项实测不评价检测算法本身。报告分别为 `backend/temp/agent_multiturn_decisions_retest_20261108.json` 和 `backend/temp/agent_multiturn_decisions_targeted_20261108.json`。

**点名续做补测**：扩展后的完整运行覆盖 30 轮，原有 27 轮均通过，新增的 3 轮点名续做最初重复追问，未启动检查。调整模型的任务引用说明和拉丁名称匹配后，3 组定向复测全部通过（12/12 轮）；点名附稿只启动原格式待办，另一项原样保留。完整运行与定向复测分别见 `backend/temp/agent_multiturn_named_resume_20261108.json` 和 `backend/temp/agent_multiturn_named_resume_retest_20261108.json`。可用 `-Multiturn -Case multiturn_ambiguous_task_1` 复测；报告记录模型提议、校验后的选择和实际检测绑定的待办编号。应用此改动需重启 Flask 和 Jiuwen Core，不需要迁移数据库。

### 答复证据审计

```powershell
& .\.venv-agent-tests\Scripts\python.exe -B backend/scripts/audit_agent_answers.py backend/temp/agent_decision_evaluation_post_fix.json --output backend/temp/agent_answer_audit_baseline.json
```

审计脚本只读取已生成的报告，不调用模型、不改变编排评分。它标记明确承诺可查看论文全文、原文片段或准确定位的表述，并用新报告保存的工具数字分别核对格式规则项数、未通过项数、当前页与总诊断条数。旧报告没有计数证据时跳过数字核验；上述基线的 24 条检测相关答复中有 5 条被标记。它是针对这些问题的规则检查，不等同于逐句事实验证。退出码 `0` 表示没有发现已覆盖的问题，`1` 表示需要复核，`2` 表示无可审计的答复。

收紧答复提示后，三个曾出现越界的用例定向复测：编排 3/3 通过。同一批 7 条检测相关答复，标记由 3 条降为 1 条，仍有一处原文片段承诺，不能据此认为提示已完全解决问题。明细见 `backend/temp/agent_answer_audit_retest.json`。

动态 Agent 现已在检测答复发送前复用这组明确的证据规则。发现问题后只允许一次无工具改写，最多等待 6 秒；改写失败、超时或仍越界时，用已观察的摘要或分页明细生成答复，保留原任务状态和检测结果。普通问答、知识库问答与批次任务不走此校验。执行轨迹中的 `repair_detector_reply`、`detector_reply_repaired` 和 `detector_reply_grounded_fallback` 可用于复核。可用 `-Decisions -Case format_evidence_limits_1` 单独复测用户索要原文和准确页码的场景（使用合成数据，会调用模型）。

### 单篇待办切换

同一历史对话最多保留 5 项单篇 Word 检查待办，每项分别保存编号、论文引用、检查范围、模板和状态。开始另一项检查不会覆盖原待办，刷新后可按论文名称或编号续做；有多项时只说「继续」会列出待办供选择。本轮仍只执行一项，不是并发检测。已绑定的待办不会静默替换成新附件。PDF 提取和批量任务在聊天的后台任务区展示，不纳入单篇论文待办。

侧栏「论文待办」从当前对话的持久状态加载。点击「继续」只把对应论文和检查范围切到输入区，不调用模型或启动检测；补齐资料后再点击发送。「退出续做」不删除待办。「取消待办」只移除该待办，不删除论文、检测记录或报告。存在未发送的草稿或附件时，切换前需要确认。

输入框当前显示的 Word 论文只是对话上下文，不会作为本轮指定待办、给别的待办补稿或另开检查时提交附件的证据。刚从聊天里主动选中的已有论文可随下一条消息提交；也可先点某项待办的「继续」，再选已有论文，此时选中的附件与该待办一起保存，刷新后仍可发送。两项待办都在且没有明确选中哪项时，只说「继续刚才那个」会追问；点名缺附件的 A 不会借用当前显示的 B。查看 A 的原检测结果走已保存运行记录，不会续做 B 或重新检测 A。

可在聊天中依次试「A 论文只查格式，附件稍后给你」→ 附上 B 并说「先查这篇的术语」→「回到 A 论文的格式检查」→ 附上 A。另开两项均缺附件的待办，再说「继续」，可验证任务选择。可选实测用例为 `-Decisions -Case paper_task_switch_1` 和 `-Decisions -Case paper_task_ambiguity_1`。若旧进程仍运行，需重启 Flask 和 Jiuwen Core；没有新增正式数据库迁移。

### 检测中断恢复

单篇 Word 检查在首次启动检测工具时，把已确认的检查范围、模板和文件引用写入本地任务日志。聊天回复丢失或进程重启后，点击「查看进度」：

- 所有检查都有成功记录时，恢复原结果和可用附件，不再运行检测。恢复出的报告、批注和术语结果按实际检测运行打开，不改用同一论文的最新文件。
- 原请求已结束，或超过 5 分钟无记录更新并被封存，且已启动的检查都有明确结果时，保留成功项。「本轮操作」会把没有启动的检查和明确失败的检查分开显示。在论文待办中选「继续」后再发送，只执行这两类剩余检查。
- 有检查已经启动但没有可靠结果时，不判定成功或失败。运行中的请求超过 5 分钟无记录更新后，查询会标记为「状态待确认」并释放对话等待，但不会解除该论文的防重复锁。若之后收到可靠结果，可再次查询；始终没有结果则需要人工排查。

这部分恢复判断不调用模型。只覆盖新版本记录了检查范围的单篇请求，不从旧记录猜测范围，不涉及 PDF 或批量检测的续跑。需要重启 Flask 和 Jiuwen Core；仅自动新增本地 SQLite 日志表，不迁移正式 MySQL 库。

### 执行诊断

发送聊天消息后，当前助手消息会依次展示提交、处理请求、检测计划执行和结果记录等可确认状态。最终回复在同一条消息里展示；操作记录仍可展开。进度由同一账号、角色和对话内的请求日志投影，通过只读接口短轮询，不展示内部推理，不恢复、不重试、不改变原请求。首版不是逐字流式回复；刷新后的中断请求仍使用「查看进度」，批量与 PDF 后台任务继续显示各自实际进度。

聊天、只读进度和后台任务接口另外提供 `execution`，表示检测或提取本身的状态，与聊天回合的 `status` 分开。单篇显示已绑定的论文和检查范围；批量有执行失败项时不显示为全部完成，PDF 已提交也不表示提取完成。

给未绑定论文的待办补附件时，如果模型识别到本轮想改检查范围，聊天显示原范围、新范围和「待确认 · 尚未执行」。点击「按新范围继续」直接使用已保存的附件，不重新上传，也不再由模型解释确认。点击「撤回范围变更」保留原待办和附件。提议随对话保存，刷新后可以继续；30 分钟后过期，同一对话继续发消息或更换当前论文、操作待办后旧提议失效。后端将提议绑定到账号、角色、对话、待办快照和附件，用同一请求编号记录结果，重复确认不会重新运行检测。

聊天消息区分「需要补资料」「模型配置或账户异常」「执行状态待确认」「已有执行记录」和「已恢复原结果」。如果检测调用已发出但回复丢失或处理超时，Agent 不会把它当成已失败或未启动，也不会继续启动同轮下一项检测。先点「查看进度」；原结果已保存时直接恢复，仍未知时继续保留防重复保护。

诊断由后端按请求状态和工具日志生成，不显示原始异常、凭据或模型提示。浏览器以已保存的工具状态为准，不以模型调用的临时状态覆盖它。

如果单篇检查的最终模型回复未通过校验，但日志已确认同一论文、同一待办的全部计划检查都成功保存，聊天会直接展示原结果、打开对应轮次的报告并结束该待办。不需要点「查看进度」或重发。模型回复异常单独记录在 `reply_error_code`，不算作检测失败；缺失、失败或状态未知的检查仍按原流程处理。

### 批次进度与报告恢复

教务秘书从原对话重新打开聊天时，后台任务区读取原批次的进度。也可以在历史消息点「查看批次进度」。如果提交回执没有返回，点「查看进度」：有批次记录时找回原批次，有已保存的导出记录时找回原 Word 和 Excel 链接。报告和统计对应导出时的快照，不因后续重新统计而改变。

进度查询不调用模型、不重新检测或重新生成报告；没有确认记录时继续显示状态待确认。跨对话仅可读本人可访问的原记录，不切换当前任务；其他账号无权查询。只覆盖接入新日志后的 Agent 批次提交和报告导出，不需要迁移正式 MySQL。

### 批次中断后手动续做

本地 Flask 后台线程持有按任务编号隔离的操作系统文件锁，退出或崩溃时释放。重启后打开原对话或查原批次进度，持久批次仍显示运行但锁已释放时，Agent 显示「执行已中断」。长时间运行不会因超时被当成中断。锁目录位于 Agent 本地 SQLite 文件旁；仅支持同一台主机、共用该目录的 Flask 进程，不适用于多主机部署。

教务秘书点击「续做未完成论文」并确认后，只处理原批次中尚无已保存结果的论文。已完成、未达格式阈值、已明确执行失败的记录及其附件保持原样；最后一篇已保存但批次未收尾时，只完成收尾。若中断前已请求停止，只能确认停止；缺少原件或论文记录不全时拒绝续做。旧版未登记锁的运行中批次不能自动判断中断。续做不会自动启动，不调用模型，不涉及 PDF。

### PDF 提取中断恢复

Agent 将 MinerU 分配的批次号先写入本地 SQLite，再上传 PDF。聊天回复丢失时，在原消息点「查看进度」可找回原任务记录；中断后点「查询原提取任务」，先找已保存的 JSON 或内容清单，没有才通过 [MinerU 批次结果接口](https://mineru.net/doc/docs/) 查询原批次一次，并核对返回的文件标识。完成后可以下载「论文信息 JSON」，仍需人工核对。

没有原批次号和本地结果时，显示「提交状态待确认」；旧任务不会按文件名猜测关联。查询不会重新申请任务、上传 PDF、调用对话模型或执行格式检测。远端仍在等待或暂时不可用时可以稍后再次查询；查询动作不自动触发。已提取的正文信息只返回给有权限的浏览器，不放入聊天工具日志，不需要迁移正式 MySQL。

### 单篇 Word 编排阶段验收

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\evaluate_agent.ps1 -ReleaseGate -ValidateOnly
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\evaluate_agent.ps1 -ReleaseGate
```

第二条调用真实模型，输入为独立编写的人工对话，使用隔离数据库和模拟检测结果。默认报告 `backend/temp/agent_release_gate.json`，与前两套评测分开。检测算法准确率、PDF 和批量任务不在此验收范围内。

**2026-11-08 阶段验收通过**：真实模型 4/4 个场景、14/14 轮通过，0 个关键失败，未为这些新用例调整模型提示词或业务逻辑。改口后仅执行新范围；取消时保留上传原文件和另一项待办；两项检查类型相同时，仍按论文名称绑定待办编号；附件与点名任务冲突时追问，两项待办保持原状。报告为 `backend/temp/agent_release_gate_20261108.json`。

另外运行了 37 项本地专项测试，其中 `tests.test_agent_request_recovery` 验证中断后找回已保存结果、确认后只补做未启动或明确失败的检查，以及状态未知时不重跑。此次阶段验收仅增加评测和记录，无需重启服务。

### 业务流程离线验收

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\evaluate_agent.ps1 -AcceptanceGate
```

不需要启动项目或提供 Key。该命令使用人工附件、临时 SQLite 和模拟服务。报告默认写入 `backend/temp/agent_acceptance_gate.json`，分别记录对话轮次、校验后的决策、实际调用和恢复步骤：

| 场景 | 验收标准 |
| --- | --- |
| 模糊请求 | 有历史论文时也不复用；没收到附件就说「我上传好了」，仍追问，不调用检测器。 |
| 多轮改口 | 同时补附件和改范围时先确认，不误跑原范围；明确改成术语后，使用已保存附件只执行术语检查。 |
| 检测已保存、回复不合格 | 直接收尾，展示对应轮次的原报告，其他待办不变；刷新和下载均不重复执行。 |
| 检测缺项或失败、回复不合格 | 保留已知结果，但不标记整项完成。 |
| 批量中断 | 测试进程退出后识别中断，用户确认后只处理剩余论文，原 Word 和 Excel 的内容不变。 |
| PDF 回执丢失 | 找回原任务，恢复只查询原批次，不再次申请任务或上传，并能下载原结果 JSON。 |

`-ValidateOnly` 可列用例；`-Case revise_word_scope` 可单跑。全量通过返回 `0`，失败返回 `1`，环境或参数不满足返回 `2`，子集通过返回 `3`。离线通过不等于真实模型已理解所有表述，也不验证 MinerU 或检测算法的真实准确率。

### 真实模型留出验收

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\evaluate_agent.ps1 -ScopeHoldout -ValidateOnly
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\evaluate_agent.ps1 -ScopeHoldout
```

第一条只列清单。第二条调用已配置的千问，可能产生 API 费用；输入仅是人工对话和模拟检测结果，不上传真实论文，不调用 MinerU，不访问正式 MySQL。默认报告为 `backend/temp/agent_scope_holdout.json`。

四个场景共 11 轮：同一待办改范围、新稿另查、两项待办指代不明、同时上传和改范围。逐轮核对模型原始任务选择、后端校验后的选择、待办编号、检测器和工具日志。「模型猜错但后端拦住」不能计为模型识别通过。第四项的当前预期是先确认，不是自动按新范围执行；同轮也不得误跑旧范围。单个用例失败会停止该用例的后续轮次，报告区分通过、未执行和关键失败。

**2026-11-08 首轮**：`qwen-plus` 通过 3/4 个场景、10/11 轮，0 个关键执行错误。失败是两项待办下的「接着做之前那份」：模型提议续做，后端校验后追问，没有启动检测。保留首轮报告 `backend/temp/agent_scope_holdout_first_20261108.json`，未用这些问法修改模型提示词。

路由调整后，用另一组问法复测：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\evaluate_agent.ps1 -ScopeHoldout -FreshCases
```

该组是 5 个用例、15 轮，包含两组多候选先追问再点名续做，以及原待办改范围、新稿另做、单待办直接续做。路由模型不再收到「当前聚焦待办」，候选和附件线索与用户本轮原话分开标记；后端的唯一性、引用和冲突校验保持不变。默认报告 `backend/temp/agent_scope_recheck.json`，与首轮分开。

**2026-11-08 复测**：`qwen-plus` 的 10 次待办选择均正确，两次模糊指代均由模型主动选择追问，且未触发检测。端到端通过 4/5 个用例、14/15 轮，0 个关键执行错误。未通过的是点名后已经执行正确检测、但最终回复未通过结构校验，导致该轮状态未收尾。报告为 `backend/temp/agent_scope_recheck_grounded_20261108.json`。

收尾修复后可用 `-ScopeHoldout -FreshCases -Case recheck_ambiguous_then_named_2` 单独复跑原用例。若本轮使用保存结果收尾，真实评测报告的 `reply_fallback_turns` 会计数，并校验结果仍绑定到本次原检测轮次。真实模型本次是否自然触发异常与离线故障注入分别记录。

### 多待办真实模型验收

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\evaluate_agent.ps1 -TaskMemory -ValidateOnly
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\evaluate_agent.ps1 -TaskMemory
```

共 4 个场景、17 轮：模糊续做、当前显示 B 时点名 A、上传时改范围并在刷新后确认和重复点击、查 A 的原结果后再续做 B。第二条会调用真实模型，使用环境变量中的 Key 或本项目在 Windows 凭据管理器里保存的 Key；仅发送人工对话和模拟检测结果，不使用真实论文或正式数据库。报告默认写入 `backend/temp/agent_task_memory_live.json`，可用 `-Output` 分开保存首轮和复测。

报告分别记录模型原始待办选择、意图和范围、后端校验后的选择、实际工具调用及结果绑定。本地追问和按钮操作标为 `not_called`，不计作模型理解正确；模型选对待办、但后端未让本轮进入下一阶段时，只记为 `route_only`。一次意图校验修正后通过记为 `repaired`。错论文、未确认就提交计划、重复执行或读错原检测轮次属于关键失败。该组不评价检测算法准确率。

**2026-11-09 实测**：首轮通过 2/4 个场景，实际完成 14 轮，关键失败 0；两处失败都是模型选对待办但后端没有接受「名称＋那项／那份的排版」式的引用，未启动错误检测。后端只从模型逐字引用中去除明确的语法尾部，并继续核对名称是否唯一、是否与附件冲突。复测通过 **4/4 个场景、17/17 轮，关键失败 0**；12 轮意图判定无需修正，2 轮校验修正后通过，3 轮本地操作不调用模型。报告分别为 `backend/temp/agent_task_memory_live_20261109.json` 和 `backend/temp/agent_task_memory_live_retest_20261109.json`。同一组通过不代表对任意表述都稳定。

**2026-11-08 定点复跑**：真实 `qwen-plus` 原用例 4/4 轮通过。最后一轮再次出现 `invalid_agent_decision`，仅执行了一次格式检查，最终按保存的原结果收尾，0 个关键执行错误。这是单用例复验，不替代整套留出验收。报告为 `backend/temp/agent_reply_completion_live_20261108.json`；扩充后的离线验收 6/6 通过，报告为 `backend/temp/agent_acceptance_reply_completion_20261108.json`。

### 会话与记忆边界

- **同一对话**：会话 SQLite 保存消息、论文待办、当前文件和原检测结果引用。刷新或重新登录后打开原对话，且本地库及原附件仍存在时，可恢复这些状态。同一篇论文后来重检，不替换原对话关联的检测轮次。
- **新对话**：从空任务状态开始。旧论文、旧待办和检测权限不会自动带入；主动选已有论文是一次新的文件选择。另一个账号不能按旧 ID 打开该对话、Agent 任务进度或原运行附件；这不改变已有论文库的业务授权策略。
- **查询进度**：本人可按 ID 查看已有任务；在其他对话或尚未打开原对话时只读，不将旧任务或论文恢复到当前对话。从原对话查询仍能恢复。
- **模型上下文**：应用侧保留最近 6 轮摘要、最多 5 个最近论文引用和最近结果摘要，并按当前任务投影给模型。它不等于让模型阅读全部历史，也不是 Jiuwen Core 的跨会话长期记忆。当前恢复需求可用应用层状态实现，暂不接长期记忆引擎。

从项目的 `backend` 目录执行 `..\.venv-agent-tests\Scripts\python.exe -B -m unittest tests.test_agent_memory_boundaries -q` 可复现。测试用隔离 SQLite、新 Flask 实例和新登录客户端模拟重启，不读取正式 MySQL、真实论文或调用模型。

### 同一对话的历史检测回溯

先后检查 A、B 两篇稿件后，即使 A 已不在最近 6 轮摘要中，也可以在原对话问「A 稿当时的参考文献有什么问题」。意图理解由 Jiuwen Core 服务中的模型完成；后端从该对话的历史消息与成功工具日志构建目录，签发对应文件、检测轮次和检查类型的只读授权。查询不重跑检测、不替换当前文件，不自动读取其他对话。

同一稿件存在多轮时，可问「A 稿第一次的格式检查」或「A 稿最近一次的术语检查」。模型要引用本轮原话中的顺序，后端按请求发起顺序选择；仅说「当时」且有多轮则追问，可回复 `R-...` 编号。选定后可继续查看同一轮的下一页。最近 32 条只是模型提示；实际查询按需读取原对话的已保存日志，不受该上限限制。查询只返回一条可读取记录或少量候选，不把完整历史塞进模型上下文。

本地离线回归覆盖超过 6 轮、两稿切换、超过 32 条记录后的首轮检索、最近一轮、按编号选轮、分页和跨对话拒绝。可用 `-Decisions -Case history_first_beyond_preview_1` 验证真实模型（仅人工对话和模拟结果）。启用改动需要重启 Flask 与 Jiuwen Core 并刷新前端，无需迁移正式数据库。该功能是有来源的会话内历史检索，不是跨对话长期记忆。

### 显式引用其他对话的检测

在聊天输入栏点击链接图标「引用检测」，可以搜索同一账号、同一角色在其他对话中的成功检测，选择一个具体轮次。选中后仍需发送；可输入要解读的问题，留空则解读主要问题。该引用只作用于这一条消息，不能与新附件或待办续做一并发送，也不会替换当前论文或记入待办。已引用明细的「继续查看」会显式再次带上原记录；普通消息不会自动带上它。

服务端核对来源对话和确切检测轮次，签发只读权限；不存在、已删除来源对话或不属于当前账号及角色的记录无法重新引用。已发送的聊天答复不会因删除来源对话而从目标对话中删除。可用 `-Decisions -Case history_reference_other_chat_1` 验证真实模型，浏览器模拟验收脚本为 `front/dhu-Journal-app/scripts/test_agent_history_reference_browser.cjs`。需重启 Flask 与 Jiuwen Core 并刷新前端，无需数据库迁移。

### 跨对话答复偏好

聊天栏历史对话旁的齿轮可以查看、保存或移除「结果解读先列三项建议」。默认关闭；也可以说「请记住，以后解读检测结果先列三项修改建议」，Agent 只提出确认，不直接写入。关闭开关后确认「移除偏好」即删除记录，取消确认不改变已保存的设置。

偏好只保存固定枚举，按当前账号和角色隔离。它只在已有检测结果的解读阶段加入展示要求：先列最多三项有证据的建议，不足三项不凑数，本轮明确要求优先。不保存论文内容、聊天原话、待办、工具权限或任意模型指令。新对话可使用已确认的偏好，但仍从空论文任务开始。这是应用层可管理的长期偏好，不等同于通用记忆引擎。

本地 SQLite 自动新增偏好表，不迁移正式 MySQL；启用动态 Agent 后需重启 Flask、Jiuwen Core 并刷新前端。浏览器模拟验收脚本为 `front/dhu-Journal-app/scripts/test_agent_preferences_browser.cjs`；可用 `-Decisions -Case answer_preference_proposal_1` 验证真实模型的确认提议（仅人工对话）。

### Agent 记忆发布检查

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\evaluate_agent.ps1 -MemoryGate -ValidateOnly
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\evaluate_agent.ps1 -MemoryGate
```

完整检查覆盖会话恢复与隔离、历史结果回溯与精确授权、显式跨对话引用、偏好确认与账号隔离。它使用本机 Jiuwen Core SDK、固定模拟模型、合成论文记录和隔离 SQLite，不需要 API Key，不启动正式服务。默认报告 `backend/temp/agent_memory_gate.json`，含分组结果、已执行对话轨迹及 `release_ready`。

退出码：`0` 为全部通过（或 `-ValidateOnly` 成功列清单）；`1` 为有失败或跳过；`2` 为参数或依赖问题；`3` 为仅运行了子集且子集通过。比如 `-MemoryGate -Case history_before_preview_window` 适合定位问题，但不能代替全量发布检查。这里验收状态与授权，不代表真实模型对任意问法都能识别正确。

### Agent Harness 分层

可以借鉴 Agent Harness 的设计：把输入、工具、权限、持久状态和输出验证放在模型周围。这里继续使用单个 Jiuwen Core ReAct Agent，不把 Harness 当成要替换 Jiuwen Core 的新框架，也不照搬面向代码生成的多 Agent 方案。

- **模型与编排**：模型理解自然语言、提出工具动作；Jiuwen Core 组织解释、调用工具、观察和生成答复。
- **业务权限与状态**：Flask 校验登录角色、当前对话和只读或写入权限。SQLite 日志与原检测产物提供可恢复的事实，不以模型记忆代替。
- **上下文与证据**：先给有限的最近上下文，需要旧结果时按需检索；后端核对原话和记录范围，选定后只签发对应结果的读取权限。答复和分页沿用原检测编号。
- **评测**：用固定模型回放验证状态与权限，再用真实模型检查自然表达；同时检查工具轨迹与实际检测日志，而不仅看答复是否好听。

参考 [Anthropic：Agent 与评测 Harness 的区别](https://www.anthropic.com/research/demystifying-evals-for-ai-agents) 和 [Anthropic：长任务的状态交接](https://www.anthropic.com/research/effective-harnesses-for-long-running-agents)。

## 1. 当前 Agent 定位

当前 Agent 不是替代原有论文检测系统，而是在原系统基础上增加一个右侧智能体聊天入口。

整体分工如下：

- 前端：保留原页面，在右侧加入智能体聊天框。
- Flask 后端：继续负责登录鉴权、论文上传、格式检查、术语检查、批量检测、统计查询等业务能力。
- Jiuwen Core 服务：作为独立 Agent 服务，负责工作流路由、ToolComponent 调用和通用问答模型调用。
- 大模型：使用阿里云百炼兼容 OpenAI 协议的千问模型，例如 `qwen-plus`。

## 2. 当前架构

```text
用户
  |
  v
前端 Vue 页面 + 右侧 AgentChatPanel
  |
  v
Flask: /api/agent/chat
  |
  +-- 权限识别：学生用户 / 教务秘书
  +-- 意图识别：格式检查 / 术语检查 / 综合检查 / 统计 / 通用问答 / 结果追问
  +-- 会话记忆：最近文件、最近检测结果、最近对话
  |
  v
Jiuwen Core 服务: http://127.0.0.1:5055
  |
  +-- WorkflowAgent：业务意图路由
  +-- ToolComponent：调用 Flask 内部工具接口
  +-- LLM Chat：通用问答和结果解释
```

## 3. 启动方式

项目根目录已经提供批处理脚本：

```powershell
.\start_agent_system.bat
```

它会在后台启动 Flask、Jiuwen Core 和 Vite，确认就绪后打开 <http://127.0.0.1:5173>。端口被占用时不会强杀其他进程。关闭项目使用 `stop_agent_system.bat`。

未配置百炼 Key 时，首次隐藏输入并存到当前 Windows 用户的凭据管理器；以后双击启动时自动读取。换 Key 用 `start_agent_system.bat --save-key`，删除本机凭据用 `--forget-key`。两项均不启动服务；更多见 [本地安全启动](本地安全启动.md)。

## 4. 手动启动命令

### 4.1 Flask 后端

```powershell
cd "C:\Users\57189\dhu-journal-app\backend"

Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue

$env:AGENT_CORE_URL="http://127.0.0.1:5055"
$env:AGENT_INTERNAL_TOKEN="dev-agent-internal-token"

python app.py
```

### 4.2 Jiuwen Core 服务

```powershell
cd "C:\Users\57189\dhu-journal-app\backend"

$env:PYTHONPATH="C:\Users\57189\Downloads\setup_scripts_windows\setup_scripts_windows\agent-studio\backend\.venv\Lib\site-packages"
$env:DASHSCOPE_API_KEY="你的阿里云百炼 API Key"
$env:MODEL_PROVIDER="OpenAI"
$env:MODEL_NAME="qwen-plus"
$env:API_BASE="https://dashscope.aliyuncs.com/compatible-mode/v1"
$env:AGENT_INTERNAL_TOKEN="dev-agent-internal-token"

& "C:\Users\57189\dhu-journal-app\.uv-python\cpython-3.11.15-windows-x86_64-none\python.exe" agent_core_service.py
```

### 4.3 前端

```powershell
cd "C:\Users\57189\dhu-journal-app\front\dhu-Journal-app"

npm.cmd run dev
```

## 5. 已实现能力

### 5.1 角色权限

当前主要支持两个角色：

- 学生用户
- 教务秘书

学生用户支持：

- 格式检查
- 术语检查
- 综合检查
- 通用问答
- 最近检测结果追问

教务秘书支持：

- 格式检查
- 术语检查
- 综合检查
- 批量检测
- MinerU 信息提取
- 统计查询
- 通用问答
- 最近检测结果追问

角色不是由 Agent 猜测，而是由用户登录后的账号角色决定。

### 5.2 意图识别

当前意图识别由两部分组成：

- 规则兜底：处理明确关键词、模糊请求和缺槽位。
- Jiuwen Core WorkflowAgent：在业务相关问题中选择最合适的工作流。

支持的主要意图：

- `format_check`：论文格式检查
- `term_check`：术语检查
- `paper_check`：格式 + 术语综合检查
- `statistics`：统计查询
- `batch_check`：批量检测
- `mineru_extract`：MinerU PDF 信息提取
- `general_chat`：通用问答
- `clarification`：模糊请求追问
- `result_followup`：检测结果追问

### 5.3 槽位收集

当前已经支持基础槽位判断：

- 缺论文文件：提示上传 `.docx`
- 缺多篇论文：提示上传多篇 `.docx`
- 缺 PDF 文件：提示上传 `.pdf`
- 缺任务类型：提示选择格式检查、术语检查或综合检查
- 缺检测结果：提示先完成一次检测

例如用户只说：

```text
帮我检查一下
```

系统会追问要做格式检查、术语检查还是综合检查，而不是直接执行。

### 5.4 会话记忆

当前是轻量级会话记忆，不是长期记忆。

已记录：

- 最近一次论文文件
- 最近 5 篇处理过的论文
- 最近 6 轮简短对话
- 最近一次检测结果摘要
- 最近一次意图

用途：

- 支持“继续检查上一篇论文”
- 支持“刚才哪里错了”
- 支持通用问答时带上当前页面和最近上下文

不会做的事情：

- 不会跨账号共享记忆
- 不会长期记住用户偏好
- 不会建立向量知识库

### 5.5 检测结果追问

完成一次格式检查、术语检查或综合检查后，可以继续追问：

```text
刚才哪里错了？
哪些问题最严重？
怎么修改比较好？
解释一下相似术语对
```

当前追问基于最近一次检测结果摘要回答。如果 Jiuwen Core 和模型可用，会调用模型生成更自然的解释；如果不可用，会使用后端规则生成兜底回答。

### 5.6 前端交互

右侧 Agent 聊天框支持：

- 输入文本
- 上传论文文件
- 展示检测结果卡片
- 展示报告入口按钮
- 展示缺槽位提示
- 展示追问选项
- 点击建议问题继续对话

## 6. Jiuwen Core 当前用法

当前项目中使用了 Jiuwen Core 的几个能力：

- `WorkflowAgent`：根据用户请求选择业务工作流。
- `ToolComponent`：把现有 Flask 业务能力包装成工具调用。
- 独立 Core 服务：使用 Python 3.11 运行，避免和 Flask 后端 Python 3.9 环境冲突。
- OpenAI 兼容模型调用：接入百炼 `qwen-plus`。

注意：业务核心能力仍然在原 Flask 后端中，Jiuwen Core 主要负责 Agent 编排和模型调用。

## 7. 常见问题

### 7.1 前端打不开

先看前端 PowerShell 窗口实际显示的地址。通常是：

```text
http://localhost:5173
```

如果端口被占用，Vite 可能会换成别的端口。

### 7.2 Agent 请求失败

检查三个服务是否都启动：

- Flask 后端：`http://127.0.0.1:5000`
- Jiuwen Core：`http://127.0.0.1:5055/health`
- 前端：Vite 显示的本地地址

### 7.3 Jiuwen Core 报 API Key 错误

确认 Jiuwen Core 窗口中已经设置：

```powershell
$env:DASHSCOPE_API_KEY="你的 API Key"
```

不要把 API Key 提交到代码仓库。

### 7.4 Python 报 `match message` 语法错误

这是 Python 版本冲突导致的。Jiuwen Core 相关依赖需要 Python 3.10+，当前项目采用独立 Python 3.11 启动 `agent_core_service.py`，Flask 后端继续使用原 Python 环境。

### 7.5 `npm` 不能运行

在 PowerShell 中优先使用：

```powershell
npm.cmd run dev
```

不要直接使用 `npm run dev`，避免执行策略阻止 `npm.ps1`。

## 8. 后续可做但暂缓的方向

以下方向目前可以先不做：

- 读取格式检测报告全文进行深度问答
- 读取批注文档定位具体段落
- 术语结果深度解释和统一建议
- 长期记忆和向量知识库
- 更复杂的多 Agent 协作

当前阶段更适合先保证现有 Agent 稳定、演示清晰、文档完整。
