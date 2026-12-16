# 当前交接快照 · 2026-12-16

本页只保留当前事实、风险和下一步。后续更新替换对应段落。入口为根目录 `AGENTS.md`，历史实现见本地 Git。切换窗口先运行 `git status --short --branch` 和 `git log -4 --oneline`。

## 当前工作

- 仓库 `E:\work\performance-report-assistant-skill`，分支 `main`。用户指定 Codex 直接完成 Windows 大圆采集修复、报告预览验证和本机安装。没有待派发的 Claude 任务。
- 本轮从 `140f205` 起分四批提交到本地，未推送。前三批为 `f92acc0`（窗口与导航校验）、`5cad4dd`（草稿核验、长回答和续取）、`a1c0626`（`tests/windows_visual_roundtrip.py` 离线回放）。第四批更新使用指南和本页验收记录。
- 已同步到 `~/.claude/skills/performance-report-assistant` 和 `~/.codex/skills/performance-report-assistant`，每处均对照仓库复核 29 个文件的 SHA-256。保留两处额外旧文件，初次替换前备份在 `tmp/skill-backup-20261216-102756/`，后续修复前按批次备份在同级时间戳目录，均不入 Git。已从两个安装路径直接运行脚本，未验证新开宿主会话的自然语言触发。
- 采集规则见 [企微采集说明](../performance-report-assistant/references/wecom-smart-summary-collector.md)。报告访谈和预览见 [SKILL.md](../performance-report-assistant/SKILL.md)。旧报告、测试回答和诊断不进入新周期证据。

## 已核实的真机范围

| 环境 | 通过的步骤 | 尚未通过或未测 |
| --- | --- | --- |
| Windows 本机 | 12 月 16 日 Codex 安装版在同一进程内从新建、回读、一次提交、生成等待、长回答滚动到复制校验全部通过，助手随后使用本次真实材料生成对话内周报预览。另一个真实请求及两次合成测试均已验证按原标识续取 | 没有在 Claude 宿主发起另一次真实请求。实测仅覆盖本机当前企微客户端，未验证其他版本，也不能保证聊天检索完整性 |
| macOS（12 月 5 日记录） | 快捷键、侧栏、窗口放大和长回答完整采集 | 指定来源、断点恢复真机验证 |

本机快捷键 Alt+Shift+D，传 `--assistant-hotkey shift-alt-d`。Windows 默认 double-ctrl 保持不变。UIA 仅暴露静态信息时，普通入口视觉验证不授权交互。显式 `--windows-visual new|draft|collect` 分阶段执行。忽略输入框外动态推荐，不点击、不以推荐内容判断状态。框内卡片、已有草稿或遮挡须停止。

## 12 月 16 日真实周报验收

- 用户授权本轮在场真实采集和修复验证，每次新验收仅提交一次，已提交的请求仅可续取，不得自动重发。该授权仅限当前会话。报告仅在对话中预览，项目文档只记录技术验收状态。
- 周期为 2026-12-14 至 12-18，实际仅采纳截至运行日已发生的工作。前两次 `103210-KYXK`、`103426-T9BT` 在粘贴前停止。已复现光标闪烁使占位文字 OCR 框高度由 12 变 18 像素，修复后两个安装目录各 29 项文件校验一致。
- Codex 安装版 `103823-9DDT` 10:38:50 提交一次，标识尾号 1093。长回答页面的新建会话标签复核低于门槛，执行者停止等待，保留原诊断并补记中断摘要。已改为在同帧、唯一且文字一致时允许多留一圈边缘复核，置信度门槛仍为 0.75。
- `104934-RBBK` 仅续取，三次滚动只前进约 125 像素，返回 75。已改为从精确首标开始固定指针，逐步复核前台、指针位置及连续画面间的垂直位移，遇工具栏或无法确认位移时结束本段。最多三段，合计不超过 96 格，不点击正文。安装版 `105335-72FD` 仅续取，在第 39 格发现唯一工具栏，首尾标识及非空正文验证通过，退出 0，原请求已完成。
- 修复后独立验收 `105506-H8QX` 从 Codex 安装版直接运行 `python -u -B -X utf8`，参数为 `--windows-visual collect --assistant-hotkey shift-alt-d --period 2026-12-14..2026-12-18 --stable-seconds 5`。10:55:06 启动，10:55:36 回读一致，10:55:37 只提交一次（尾号 3683）。10:59:46 一段 40 格滚动后发现工具栏，10:59:54 确认唯一尾标与工具栏，约 11:00:07 返回 0。全程没有中断、用户接管或续取。剪贴板中首尾标识及非空正文再次核对通过。
- 助手仅用最后一次 stdout 返回的当周材料生成对话预览，区分个人事项、团队进度和建议，未导出报告或原始材料。采集器本身只返回素材。不能从群聊中的提醒推断本人已完成交付。未改动 `outputs/`。上述真机通过后只同步了采集说明，运行脚本没有再变更。
- 本轮使用安装版采集命令六次，两次输入前停止，两个不同真实请求各提交一次，另两次仅续取首个真实请求。另做了只读页面检查和一次空白新建的光标复现，未额外输入或提交。两个成功运行自动清理本次诊断，四份失败或中断诊断均保留 `trace.jsonl` 和 `failure_summary.md`。**无待续取请求，无需再提交。** 后续新的真实采集需重新确认用户在场、提示词及操作范围。

## 12 月 16 日合成测试与恢复边界

诊断在 `%TEMP%\wecom_runs\20261216-<下表编号>\`。共 13 次运行，2 次不同请求各提交一次，2 次续取成功，11 份中断或失败诊断均保留了 `failure_summary.md`。**两个请求均已取回，没有待恢复的会话。**

| 测试 | 首次提交 | 成功续取 | 证据 |
| --- | --- | --- | --- |
| 固定短句 | `095617-UYS6` | `095929-AZGG` | 标识尾号 9281，返回「自动采集测试成功」 |
| 虚构周报 | `100816-SKBE` | `102224-AS8D` | 尾号 0269，续取用 `--stable-seconds 5`，退出 0。正文两行逐字一致。已在对话中分开已完成和未执行的计划 |

- 已修复或增强首次置前等待、识别前后窗口校验、长中文草稿、短回答工具栏、悬停遮挡和高亮复制图标。12 月 15 日的通用窗口错误无法反推具体原因。12 月 16 日确认企微自身悬停浮层会挡住后续操作。导航文字分数不足时在同帧复核唯一候选，门槛仍为 0.75。
- 用户在本轮中途临时委托 Codex 自行处理测试。委托限本轮虚构材料，未持久化为授权。本轮委托后仅新增一次提交，未为验证不中断运行而重复提交。不得把测试内容当成工作证据。
- 下一次真实使用前展示 `--windows-visual collect --prompt-only` 生成的提示词并重新确认在场、允许的窗口操作、剪贴板覆盖和单次提交。返回 75 时保留原会话与标识，另行授权后用原周期和 `--resume-fingerprint` 续取。仅在确认允许置前唯一已打开的大圆窗口后加 `--resume-activate`。不要重发。

## 离线验证与保留项

在仓库根目录执行。预览契约沿用系统默认编码以匹配子进程。

```powershell
python -B -X utf8 performance-report-assistant/scripts/_validate_assistant_navigation.py
python -B -X utf8 performance-report-assistant/scripts/_validate_visual_collection.py
python -B performance-report-assistant/scripts/_validate_preview_first_contract.py
python -B -X utf8 performance-report-assistant/scripts/_validate_entry_navigation.py
python -B -X utf8 performance-report-assistant/scripts/_validate_perf_acceptance.py
python -B -X utf8 performance-report-assistant/scripts/_validate_copy_fix.py
python -B performance-report-assistant/scripts/_validate_result_fix.py
python -B -X utf8 tests/windows_visual_roundtrip.py
python -B -X utf8 tests/windows_visual_roundtrip.py --long-answer
git diff --check
```

上列七组脚本分别通过 126、45、127、10、19、43、42 项，共 412 项，无失败。旧版 v7 正文 OCR 样本缺失，相关回放跳过，未计入通过数。19 个 Python 文件在内存中编译通过。另有 `tests/windows_visual_roundtrip.py`，使用真实 OCR、模拟桌面和剪贴板，包含粘贴长提示词、单次模拟提交、生成过渡、复制和仅清理本轮诊断。`--long-answer` 在首尾分屏的情况下额外验证四次滚动、一次复制和整段正文一致。测试参数可追加本机 Skill 目录。真实图片回放另需本地样本。

最终运行代码的短回答回放在 Codex 安装目录通过。跨屏长回答回放在仓库和两个安装目录均通过。模拟时简写的四字占位提示在密集页面置信度为 0.74，按要求拒绝交互。改用接近实际长度的模拟占位提示后测试通过，没有降低程序门槛。

仓库及两处安装版还验证了本周日期解析、提示词预览、手动输入、预览不落盘和临时 Excel 模板副本。重新打开后目标值、合并区域、样式、行高列宽、公式及审批栏正确，原件哈希不变。没有导出用户工作报告。

四份已完成的入口、回退、多屏、输入框任务单已归并。保留 `outputs/` 中 2026-06-29 至 07-03 的周报、Git 统计及两份企微结果，保留旧版运行模板和回归脚本。未经独立授权不得清理失败诊断。
