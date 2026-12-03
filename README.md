# open-file · 项目工作区开仓

给一个空白或混乱的项目目录，建立「阶段 → 子项目」的文件契约，并把存量文件按语义归位、硬搬、留审计日志。

**一个工作区 = 一个主项目。阶段是第一层，子项目是第二层。**

## 它解决什么问题

人机共作时，人的归档习惯和 agent 的临时发挥互相覆盖，工作区长成一堆 `temp / _probe / outputs / _work0924` 的沉积岩。

这个 skill 做两件事：

1. **建契约** —— 给目录定一套阶段结构，写进 `AGENTS.md`，新会话一进来就知道文件该放哪。
2. **按契约归位** —— 存量文件按语义硬搬进对应阶段，每一步写进 `_index/归档日志.csv`，可审计。

## 目录契约

```
<工作区>/
├─ AGENTS.md              ← 契约，新会话唯一入口
├─ README.md              ← 一页现状（report 生成，别手改）
├─ _index/                ← 索引层（agent 用）
│   ├─ 项目简报.md         ← 项目身份证
│   ├─ 目录索引.csv        ← 几百行，可整份读
│   ├─ 文件索引.csv        ← 数千行，按需 grep
│   ├─ 归档日志.csv        ← 审计链
│   ├─ 索引元数据.json     ← verify 判过期用
│   ├─ 待确认.md           ← 机器判不准的，等人拍板
│   └─ 工作区配置.json
├─ _inbox/                ← 收文：瞬态收件箱
├─ _trash/                ← 死物暂存，30 天后清
├─ 00 立项前期/            ← 01 政策文件 · 02 参考文件 · 03 现场调研与收资 · 04 提案与项目库
├─ 10 可行性研究/          ← 00 报告 · 01 工程量台账 · 99 历史版本 · _work
├─ 15 投标/
├─ 20 勘察与物探/          ← 01 按子项目 · 02 待对应
├─ 30 方案设计/            ← 00 定案 · 01 图纸 · 02 效果图 · 03 文本 · _work
├─ 40 初步设计/            ← 00 定案 · 01 图纸 · 02 概算 · 03 图纸看板 · 04 设计红线 · 99 历史版本 · _work
├─ 50 施工图/              ← 00 定案 · 01 图纸 · 02 预算 · 03 图纸看板 · 04 GIS底图与影像 · 99 历史版本 · _work
├─ 80 会议纪要与批复文件/   ← 01 会议纪要 · 02 批复     **贯穿全程**
└─ 90 项目管控/            ← 进度、施工情况、内审、提资计划、对账
```

### 编号逻辑

**00~50 是工序（按时间先后）；80/90 是贯穿全程的支撑（不占工序位）。**

| 段 | 性质 | 内容 |
|---|---|---|
| `00` | 工序 | 立项前期 |
| `10` | 工序 | 可行性研究 |
| `15` | 工序 | 投标 |
| `20` | 工序 | 勘察与物探 |
| `30` | 工序 | 方案设计 |
| `40` | 工序 | 初步设计 |
| `50` | 工序 | 施工图 |
| `80` | **支撑** | 会议纪要与批复文件（全程产生） |
| `90` | **支撑** | 项目管控（全程产生） |

**80/90 为什么跳这么远**：它们不发生时序，只发生频次。用 `80` 开头一眼看出“这不是阶段，是台账”。

**没有 `90 归档`** —— 工作区做完本身就是归档。单文件旧版放各阶段的 `99 历史版本/`；整包退役进 `_trash/`。

**没有 `_ref`，也不要再造任何“公共/共用”目录。** 每个文件都属于某个工序阶段。

## 安装

把本仓库放到你的 skills 目录：

```powershell
# DSH
git clone https://github.com/DoggyHU/open-file.git "$env:USERPROFILE\.dsh\skills\open-file"

# 或者 Claude Code
git clone https://github.com/DoggyHU/open-file.git "$env:USERPROFILE\.claude\skills\open-file"
```

依赖：Python 3.9+（只用标准库，无需安装任何包）。

## 用法

```powershell
$PY = "C:\Users\<你的用户名>\miniconda3\python.exe"   # 换成你自己的 Python
$S  = "$env:USERPROFILE\.dsh\skills\open-file\scripts\ofw.py"

& $PY $S probe  --root .                          # 体检现状
& $PY $S init   --root . --name "项目名" --subprojects "子项A;子项B"
& $PY $S plan   --root . --mapping moves.json     # 出迁移计划，只看不动
& $PY $S apply  --root . --mapping moves.json --yes
& $PY $S place  --root . --src "_inbox/x.pdf" --to "40 初步设计/01 图纸/" --reason "初设图"
& $PY $S index  --root .                          # 重建索引
& $PY $S verify --root .                          # FRESH / STALE
& $PY $S audit  --root .                          # 查问题
& $PY $S report --root . --name "项目名"          # 重写 README
& $PY $S tree   --root . --depth 3                # 看树
```

### 三步上手

**1. 空白目录**

```powershell
& $PY $S init --root . --name "某某项目"
```

建齐所有阶段目录（含空的）、`_index/`、`_trash/`、`_inbox/`，写好 `AGENTS.md`。

**2. 混乱目录**

先写一份映射 JSON：

```json
{
  "moves": [
    {"from": "旧目录/01 批复文件", "to": "80 会议纪要与批复文件/02 批复/", "reason": "批复贯穿全程"},
    {"from": "图纸总览",          "to": "50 施工图/03 图纸看板/",          "reason": "施工图看板"}
  ]
}
```

```powershell
& $PY $S plan  --root . --mapping moves.json       # 先看
& $PY $S apply --root . --mapping moves.json --yes # 再搬
```

**3. 日常收文**

新文件一律先丢 `_inbox/`，然后问 agent“这个放哪”，或直接 `place`。

## 两条硬规则

**① 读索引前必须 `verify`**

```
verify → FRESH 才能用；STALE 就先 index
```

**不准拿没校验过的索引，去断言“这个文件不存在”。** 索引过期时说“没有”是**静默答错**，比报错更糟——人可能手动丢过文件，别的会话可能改过。

**② 空目录必须建出来**

哪怕现在一个文件都没有。空目录是在告诉 agent「这条路还没走」；缺了它，agent 会自己造一个同义目录。

## 已踩过的坑（别重犯）

1. **`apply` 遇到「目录里既有子目录又有散落文件」会漏搬文件** —— 合并逻辑先递归搬子目录，同层的散落文件会被跳过。**做法**：第一次 apply 后一定再扫一遍旧目录残留，补一个 mapping2 再 apply。
2. **映射里会出现「源不存在」** —— 不要紧，那是你没给某子项目启用该路径。
3. **控制台中文乱码** —— 脚本已内置 `reconfigure(encoding="utf-8")`；另建议 `$env:PYTHONIOENCODING='utf-8'` + `[Console]::OutputEncoding=[System.Text.Encoding]::UTF8`。
4. **`stage_of` 只认顶层目录** —— 文件名里的 `03 xxx.pdf` 不能当阶段。
5. **硬搬后必查 HTML 断链** —— 看板若依赖相对路径，路径一变就断。
6. **`_work` 里的旧脚本会带死路径** —— 搬完跑不通，别在正式代码里引用 `_work`。
7. **空壳目录要清** —— 搬空后的旧目录骨架会挂在顶层，`audit` 不报，手动删干净。

## 配套 skill

| 场景 | skill |
|---|---|
| 会议纪要 → 飞书多维表格三层台账 | `pm-gantt-sync` |
| 可研/初设里的工程量抽成台账 | `project-ledger` |
| 图纸 PDF → 专业看板 | `drawing-atlas` |
| 现场轨迹 + 照片 → 调研报告 | `field-survey-report` |
| 录音 → 逐字稿 → 纪要 | `asr-sensevoice` / `rec-digest` |

## License

MIT
