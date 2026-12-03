#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""open-file 工作区引擎 (ofw)

把「项目工作区」当成一个有契约的文件系统，而不是一堆目录。

子命令
------
  probe  体检当前目录：空白 / 存量 / 已建契约
  init   建树 + 写 AGENTS.md / _index 骨架（空目录也建）
  plan   读迁移映射 JSON，出可审阅的迁移计划
  apply  执行迁移：硬搬 + 合并 + 冲突隔离，逐条写归档日志
  place  单文件归位（_inbox → 阶段/子项目）
  index  重建 _index/文件索引.csv
  audit  体检：死物、_work 无说明、_inbox 积压、根目录散落
  report 重写 README.md（一页现状）
  tree   打印当前树

约定
----
* 全部路径以 --root 为基准，相对路径一律 POSIX 风格（正斜杠）书写。
* 破坏性动作必须带 --yes；不带只出计划。
* 任何一次真实移动都写 _index/归档日志.csv，可回溯。
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

VERSION = "1.0.0"

# Windows 控制台默认 cp936，中文会乱码；强行走 UTF-8。
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# ---------------------------------------------------------------- 目录契约

STAGE_DIRS = [
    # ---- 00 立项前期 ----
    "00 立项前期",
    "00 立项前期/01 政策文件",
    "00 立项前期/02 参考文件",
    "00 立项前期/03 现场调研与收资",
    "00 立项前期/04 提案与项目库",

    # ---- 工序：按时间先后 ----
    "10 可行性研究",
    "10 可行性研究/00 报告",
    "10 可行性研究/01 工程量台账",
    "10 可行性研究/99 历史版本",
    "10 可行性研究/_work",

    "15 投标",

    "20 勘察与物探",
    "20 勘察与物探/01 按子项目",
    "20 勘察与物探/02 待对应",

    "30 方案设计",
    "30 方案设计/00 定案",
    "30 方案设计/01 图纸",
    "30 方案设计/02 效果图",
    "30 方案设计/03 文本",
    "30 方案设计/_work",

    "40 初步设计",
    "40 初步设计/00 定案",
    "40 初步设计/01 图纸",
    "40 初步设计/02 概算",
    "40 初步设计/03 图纸看板",
    "40 初步设计/04 设计红线",
    "40 初步设计/99 历史版本",
    "40 初步设计/_work",

    "50 施工图",
    "50 施工图/00 定案",
    "50 施工图/01 图纸",
    "50 施工图/02 预算",
    "50 施工图/03 图纸看板",
    "50 施工图/04 GIS底图与影像",
    "50 施工图/99 历史版本",
    "50 施工图/_work",

    # ---- 支撑：贯穿全程，不占工序位 ----
    "80 会议纪要与批复文件",
    "80 会议纪要与批复文件/01 会议纪要",
    "80 会议纪要与批复文件/02 批复",
    "90 项目管控",
]

INFRA_DIRS = [
    "_index",
    "_index/待确认",
    "_inbox",
    "_trash",
]

# 自动从 STAGE_DIRS 派生所有 _work 目录，避免手工列表漏项
WORK_DIRS = [d for d in STAGE_DIRS if d.endswith("/_work")]

STAGE_PREFIX = re.compile(r"^(\d{2}|9\d)\s")
LOG_FIELDS = ["时间", "动作", "源", "目标", "依据", "执行者", "备注"]
IDX_FIELDS = ["相对路径", "阶段", "子项目", "类型", "版本", "大小MB", "修改时间", "状态", "备注"]

VER_PAT = re.compile(r"(v\d+(?:\.\d+)*|V\d+(?:\.\d+)*|\d{8}|\d{6}|[初一二三四五六七八九十]+稿|定稿|报批|批复|修改)")
NOISE_DIR = {"__pycache__", ".git", ".vscode", "node_modules", ".venv", "venv", ".ipynb_checkpoints"}
NOISE_EXT = {".pyc", ".pyo", ".tmp", ".bak", ".log", ".done"}


# ---------------------------------------------------------------- 基础工具

def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today_str() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def pj(*parts) -> str:
    return "/".join(p.replace("\\", "/").strip("/") for p in parts if p)


def human_mb(n: int) -> float:
    return round(n / 1024 / 1024, 2)


def read_json(path: Path):
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def append_log(root: Path, rows: list[dict]) -> None:
    if not rows:
        return
    p = root / "_index" / "归档日志.csv"
    p.parent.mkdir(parents=True, exist_ok=True)
    new = not p.exists()
    with open(p, "a", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=LOG_FIELDS)
        if new:
            w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in LOG_FIELDS})


# ---------------------------------------------------------------- 阶段/子项目识别

INFRA_TOP = {"_index", "_inbox", "_trash"}


def stage_of(rel: str) -> str:
    """只有顶层目录算阶段。文件名里的 '03 xxx.pdf' 不能当阶段。
    基础设施目录（_index/_trash/…）单独标注，不要混进「(根)」。"""
    parts = Path(rel).parts
    if not parts:
        return ""
    top = parts[0]
    if top in INFRA_TOP:
        return top
    return top if STAGE_PREFIX.match(top) else ""


def sub_of(rel: str, subs: list[str]) -> str:
    parts = Path(rel).parts
    for s in subs:
        if s in parts:
            return s
    return ""


def status_of(rel: str) -> str:
    p = rel.replace("\\", "/")
    if p.startswith("_trash"):
        return "废弃"
    if "/99 历史版本" in p:
        return "归档"
    if "/00 定案" in p:
        return "定案"
    if "/_work" in p or p.startswith("_inbox"):
        return "临时"
    if "_index/待确认" in p:
        return "待确认"
    return "在办"


def version_of(name: str) -> str:
    hits = VER_PAT.findall(name)
    return hits[-1] if hits else ""


# ---------------------------------------------------------------- probe

def cmd_probe(args) -> int:
    root = Path(args.root).resolve()
    if not root.exists():
        print(f"目录不存在: {root}")
        return 2

    entries = [e for e in root.iterdir()
               if not e.name.startswith(".")]
    files = [e for e in entries if e.is_file()]
    dirs = [e for e in entries if e.is_dir()]

    has_contract = (root / "AGENTS.md").exists() and (root / "_index").is_dir()

    print(f"根目录      : {root}")
    print(f"顶层条目    : {len(entries)} 个（目录 {len(dirs)} / 文件 {len(files)}）")
    print(f"契约状态    : {'已建立' if has_contract else '未建立'}")

    if not entries:
        verdict = "空白"
        advice = "空白工作区：如果这是项目类型的活，跑 init 建树（会先问一次）。"
    elif has_contract:
        verdict = "已建契约"
        advice = "已建契约：日常走 place / index / audit。"
    else:
        verdict = "存量未收编"
        advice = "存量工作区：先 plan 出迁移计划，人确认后 apply。"

    print(f"判定        : {verdict}")
    print(f"建议        : {advice}")

    if dirs:
        print("\n顶层目录：")
        for d in sorted(dirs, key=lambda x: x.name):
            n_files = sum(1 for _ in d.rglob("*") if _.is_file())
            size = sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
            print(f"  {d.name:<40} {n_files:>6} 个文件  {human_mb(size):>9} MB")
    if files:
        print("\n顶层散落文件：")
        for f in sorted(files, key=lambda x: x.name):
            print(f"  {f.name:<40} {human_mb(f.stat().st_size):>9} MB")

    return 0


# ---------------------------------------------------------------- init

def cmd_init(args) -> int:
    root = Path(args.root).resolve()
    subs = [s.strip() for s in (args.subprojects or "").split(";") if s.strip()]

    if (root / "AGENTS.md").exists() and not args.force:
        print(f"[中止] {root} 已有 AGENTS.md（契约已建立）。要重建加 --force。")
        return 2

    root.mkdir(parents=True, exist_ok=True)

    made = []
    for d in INFRA_DIRS + STAGE_DIRS:
        p = root / d
        if not p.exists():
            p.mkdir(parents=True, exist_ok=True)
            made.append(d)

    for s in subs:
        for d in [
            f"10 可行性研究/00 报告/{s}",
            f"20 勘察与物探/01 按子项目/{s}",
            f"30 方案设计/01 图纸/{s}",
            f"30 方案设计/02 效果图/{s}",
            f"40 初步设计/01 图纸/{s}",
            f"40 初步设计/02 概算/{s}",
            f"50 施工图/01 图纸/{s}",
            f"50 施工图/02 预算/{s}",
        ]:
            p = root / d
            if not p.exists():
                p.mkdir(parents=True, exist_ok=True)
                made.append(d)

    write_json(root / "_index" / "工作区配置.json", {
        "name": args.name,
        "subprojects": subs,
        "created": now_str(),
        "version": VERSION,
    })
    write_text(root / "_index" / "项目简报.md", brief_template(args.name, subs, root))
    write_text(root / "_index" / "待确认.md", "# 待确认清单\n\n> 机器判不准的都落这里。人填「判定」一列，agent 下次按人判的走。\n\n| 序号 | 文件/目录 | 建议归位 | 疑问 | 人的判定 |\n|---|---|---|---|---|\n")
    write_text(root / "_index" / "README.md", index_readme())
    write_text(root / "_trash" / "README.md", "# 垃圾暂存\n\n> 30 天后可清。`ofw.py audit` 会报过期条目。\n")

    for d in STAGE_DIRS:
        # 只给顶层阶段建 README；00 立项前期是分组容器，不建
        if d.count("/") == 0 and d != "00 立项前期":
            write_text(root / d / "README.md", stage_readme(d))

    for d in WORK_DIRS:
        write_text(root / d / "README.md", work_readme(d.split("/")[0]))

    if not (root / "AGENTS.md").exists() or args.force:
        write_text(root / "AGENTS.md", agents_template(args.name, subs))

    # 建完立刻生成索引，避免"新工作区 verify 报索引不存在"
    try:
        cmd_index(argparse.Namespace(root=str(root)))
    except Exception as e:
        print(f"[警告] 初次建索引失败: {e}")

    n_files = sum(1 for _ in root.rglob("*") if _.is_file())
    print(f"[完成] 建树 {root}")
    print(f"  新建目录 {len(made)} 个 / 现有文件 {n_files} 个")
    print(f"  契约文件: AGENTS.md / _index/项目简报.md / _index/README.md")
    if subs:
        print(f"  子项目 {len(subs)} 个: {', '.join(subs)}")
    return 0


# ---------------------------------------------------------------- plan / apply

def load_subs(root: Path) -> list[str]:
    cfg = root / "_index" / "工作区配置.json"
    if cfg.exists():
        return read_json(cfg).get("subprojects", [])
    return []


def workspace_name(root: Path) -> str:
    """项目名从工作区配置读，不靠命令行参数——数据只有一个来源。"""
    cfg = root / "_index" / "工作区配置.json"
    if cfg.exists():
        try:
            n = read_json(cfg).get("name", "")
            if n:
                return n
        except Exception:
            pass
    return root.name


def cmd_plan(args) -> int:
    root = Path(args.root).resolve()
    mapping = read_json(Path(args.mapping).resolve())
    moves = mapping.get("moves", mapping if isinstance(mapping, list) else [])

    print(f"迁移计划  源: {args.mapping}")
    print(f"{'':2}{'动作':<6} {'源':<52} → 目标")
    print("-" * 110)
    problems = 0
    for m in moves:
        src = root / m["from"]
        dst = root / m["to"]
        if not src.exists():
            print(f"  [缺失] {m['from']:<50} → {m['to']}")
            problems += 1
            continue
        act = "移动" if not dst.exists() else "合并"
        print(f"  [{act}] {m['from']:<50} → {m['to']}")
        if m.get("reason"):
            print(f"{'':9}依据: {m['reason']}")
    print("-" * 110)
    print(f"共 {len(moves)} 条，缺失 {problems} 条")
    return 0


def _conflict_name(dst_dir: Path, name: str) -> str:
    base = Path(name)
    stem, suf = base.stem, base.suffix
    i = 1
    while True:
        cand = dst_dir / f"{stem}__conflict{i}{suf}"
        if not cand.exists():
            return cand.name
        i += 1


def _same_file(a: Path, b: Path) -> bool:
    try:
        return a.stat().st_size == b.stat().st_size
    except OSError:
        return False


def move_merge(root: Path, src: Path, dst: Path, reason: str, log: list, dry: bool) -> str:
    """把 src 搬/并到 dst。返回 'moved'|'merged'|'conflict'|'skip'。"""
    rel_src = str(src.relative_to(root)).replace("\\", "/")
    rel_dst = str(dst.relative_to(root)).replace("\\", "/")

    if not src.exists():
        log.append(dict(时间=now_str(), 动作="skip", 源=rel_src, 目标=rel_dst,
                        依据=reason, 执行者="ofw", 备注="源不存在"))
        return "skip"

    if src.is_file():
        if dst.is_dir() or not dst.suffix:
            dst.mkdir(parents=True, exist_ok=True)
            target = dst / src.name
            final_dir = dst
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            target = dst
            final_dir = dst.parent
        if target.exists():
            if _same_file(src, target):
                # 同名同大小 → 视为重复，进 _trash
                trash = root / "_trash" / "重复" / src.name
                trash.parent.mkdir(parents=True, exist_ok=True)
                if not dry:
                    shutil.move(str(src), str(trash))
                log.append(dict(时间=now_str(), 动作="去重", 源=rel_src,
                                目标=f"_trash/重复/{src.name}", 依据=reason,
                                执行者="ofw", 备注="同名同大小，判重复"))
                return "conflict"
            newname = _conflict_name(final_dir, src.name)
            target = final_dir / newname
            if not dry:
                shutil.move(str(src), str(target))
            log.append(dict(时间=now_str(), 动作="冲突隔离", 源=rel_src,
                            目标=str(target.relative_to(root)).replace("\\", "/"),
                            依据=reason, 执行者="ofw", 备注="目标已存在同名不同大小"))
            return "conflict"
        if not dry:
            shutil.move(str(src), str(target))
        log.append(dict(时间=now_str(), 动作="移动", 源=rel_src, 目标=rel_dst,
                        依据=reason, 执行者="ofw", 备注=""))
        return "moved"

    # src 是目录
    if not dst.exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        if not dry:
            shutil.move(str(src), str(dst))
        log.append(dict(时间=now_str(), 动作="移动", 源=rel_src, 目标=rel_dst,
                        依据=reason, 执行者="ofw", 备注="整目录"))
        return "moved"

    # 目标已存在 → 逐项合并
    dst.mkdir(parents=True, exist_ok=True)
    # 先搬散落文件，再搬子目录：反过来的话子目录搬完 src 可能被 rmdir，
    # 同层文件就被漏掉（2026-12-03 实跑时踩过，漏了 5 个整包压缩）。
    children = list(src.iterdir())
    files_first = [c for c in children if c.is_file()] + [c for c in children if c.is_dir()]
    for child in files_first:
        move_merge(root, child, dst / child.name, reason, log, dry)
    try:
        if not dry and src.exists() and not any(src.iterdir()):
            src.rmdir()
    except OSError:
        pass
    log.append(dict(时间=now_str(), 动作="合并", 源=rel_src, 目标=rel_dst,
                    依据=reason, 执行者="ofw", 备注="目录合并"))
    return "merged"


def cmd_apply(args) -> int:
    root = Path(args.root).resolve()
    mapping = read_json(Path(args.mapping).resolve())
    moves = mapping.get("moves", mapping if isinstance(mapping, list) else [])
    dry = not args.yes

    if dry:
        print("[预演] 未加 --yes，只打印不动手。\n")

    log: list[dict] = []
    stats = {"moved": 0, "merged": 0, "conflict": 0, "skip": 0}
    for m in moves:
        r = move_merge(root, root / m["from"], root / m["to"],
                       m.get("reason", ""), log, dry)
        stats[r] = stats.get(r, 0) + 1
        print(f"  [{r:<8}] {m['from']} → {m['to']}")

    if not dry:
        append_log(root, log)

    print(f"\n结果: 移动 {stats['moved']} / 合并 {stats['merged']} / "
          f"冲突 {stats['conflict']} / 跳过 {stats['skip']}")
    print(f"日志: _index/归档日志.csv" + ("（预演未写）" if dry else ""))
    if not dry and not args.no_index:
        _auto_index(root)
    return 0


def _auto_index(root: Path) -> None:
    """搬完自动跟跑索引，避免索引与现实脱节。"""
    try:
        cmd_index(argparse.Namespace(root=str(root)))
    except Exception as e:  # 索引失败不该让搬运动作回滚
        print(f"[警告] 自动重建索引失败: {e}")


# ---------------------------------------------------------------- place

def cmd_place(args) -> int:
    root = Path(args.root).resolve()
    src = root / args.src
    if not src.exists():
        print(f"[失败] 源不存在: {args.src}")
        return 2
    if args.sub and args.sub not in args.to:
        print(f"[警告] --sub={args.sub} 但 --to 里没有它，请确认目标路径。")

    log: list[dict] = []
    r = move_merge(root, src, root / args.to, args.reason or "", log, dry=False)
    append_log(root, log)
    print(f"[{r}] {args.src} → {args.to}")
    if args.reason:
        print(f"  依据: {args.reason}")
    if not args.no_index:
        _auto_index(root)
    return 0


# ---------------------------------------------------------------- index

def iter_files(root: Path, skip_index=True):
    for dirpath, dirnames, filenames in os.walk(root):
        dp = Path(dirpath)
        rel_dir = str(dp.relative_to(root)).replace("\\", "/")
        if rel_dir == ".":
            rel_dir = ""
        dirnames[:] = [d for d in dirnames if d not in NOISE_DIR
                       and not (skip_index and rel_dir == "" and d == "_index")]
        for fn in filenames:
            ext = Path(fn).suffix.lower()
            if ext in NOISE_EXT:
                continue
            yield dp / fn


DIR_IDX_FIELDS = ["相对路径", "层级", "阶段", "子项目", "文件数", "总MB",
                  "类型分布", "最新修改", "说明"]


def scan_fingerprint(root: Path) -> dict:
    """全盘指纹：文件数 + 最大 mtime。用于判断索引是否过期。
    实测 4500 文件约 224 ms，小到每次读索引前都能跑。"""
    n = 0
    mtime_max = 0.0
    for f in iter_files(root):
        try:
            st = f.stat()
        except OSError:
            continue
        n += 1
        if st.st_mtime > mtime_max:
            mtime_max = st.st_mtime
    return {
        "文件数": n,
        "最大mtime": datetime.fromtimestamp(mtime_max).strftime("%Y-%m-%d %H:%M:%S") if mtime_max else "",
        "最大mtime_ts": mtime_max,
    }


META_FILE = "索引元数据.json"


def read_meta(root: Path) -> dict:
    """读索引元数据。**单独一个 JSON**，不塞进 CSV——
    否则 Excel/pandas 打开 CSV 会把元数据行当表头，整个表废掉。"""
    p = root / "_index" / META_FILE
    if not p.exists():
        return {}
    try:
        return read_json(p)
    except Exception:
        return {}


def _write_csv(path: Path, fields: list, rows: list) -> None:
    """纯净 CSV：只有表头 + 数据，任何标准工具都能直接读。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def read_csv_skip_meta(path: Path) -> list:
    """兼容旧格式（带 # 元数据 行的 CSV），也读纯 CSV。"""
    if not path.exists():
        return []
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        lines = [ln for ln in f if not ln.lstrip().startswith("#")]
    return list(csv.DictReader(lines))


def cmd_verify(args) -> int:
    root = Path(args.root).resolve()
    idx = root / "_index" / "文件索引.csv"
    if not idx.exists():
        print("STALE 索引不存在")
        return 1
    meta = read_meta(root)
    if not meta:
        print("STALE 索引无元数据（旧版本生成）")
        return 1
    fp = scan_fingerprint(root)
    ok = (str(fp["文件数"]) == str(meta.get("文件数"))
          and fp["最大mtime"] == meta.get("最大mtime"))
    if ok:
        print(f"FRESH 索引有效（{fp['文件数']} 文件，最大 mtime {fp['最大mtime']}）")
        return 0
    print(f"STALE 索引已过期\n"
          f"  索引记录: 文件数={meta.get('文件数')}  最大mtime={meta.get('最大mtime')}\n"
          f"  当前实况: 文件数={fp['文件数']}  最大mtime={fp['最大mtime']}\n"
          f"  → 跑 `ofw.py index` 重建")
    return 1


def cmd_index(args) -> int:
    root = Path(args.root).resolve()
    subs = load_subs(root)
    out = root / "_index" / "文件索引.csv"
    dout = root / "_index" / "目录索引.csv"

    rows = []
    dir_stat: dict[str, dict] = {}
    for f in iter_files(root):
        rel = str(f.relative_to(root)).replace("\\", "/")
        try:
            st = f.stat()
        except OSError:
            continue
        rows.append({
            "相对路径": rel,
            "阶段": stage_of(rel),
            "子项目": sub_of(rel, subs),
            "类型": f.suffix.lower().lstrip("."),
            "版本": version_of(f.name),
            "大小MB": human_mb(st.st_size),
            "修改时间": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d"),
            "状态": status_of(rel),
            "备注": "",
        })
        # 目录统计（只统计中层目录，别为每个文件建目录项）
        parent = str(Path(rel).parent).replace("\\", "/")
        if parent in (".", ""):
            parent = ""
        d = dir_stat.setdefault(parent, {"n": 0, "sz": 0, "ext": {}, "mt": 0.0})
        d["n"] += 1
        d["sz"] += st.st_size
        ext = f.suffix.lower().lstrip(".")
        d["ext"][ext] = d["ext"].get(ext, 0) + 1
        if st.st_mtime > d["mt"]:
            d["mt"] = st.st_mtime

    # 目录索引：给 agent 先读这一份（几百行，能整份进上下文）
    drows = []
    for rel_dir, d in sorted(dir_stat.items()):
        top = d["ext"]
        top3 = sorted(top.items(), key=lambda x: -x[1])[:3]
        drows.append({
            "相对路径": rel_dir or "(根)",
            "层级": rel_dir.count("/") + 1 if rel_dir else 0,
            "阶段": stage_of((rel_dir + "/x") if rel_dir else ""),
            "子项目": sub_of(rel_dir, subs),
            "文件数": d["n"],
            "总MB": human_mb(d["sz"]),
            "类型分布": " ".join(f"{k}×{v}" for k, v in top3),
            "最新修改": datetime.fromtimestamp(d["mt"]).strftime("%Y-%m-%d"),
            "说明": "",
        })

    fp = scan_fingerprint(root)
    meta = {"生成于": now_str(), "文件数": fp["文件数"], "最大mtime": fp["最大mtime"]}
    # CSV 保持纯净（Excel/pandas 直接可读），元数据单独存 JSON
    _write_csv(out, IDX_FIELDS, rows)
    _write_csv(dout, DIR_IDX_FIELDS, drows)
    write_json(root / "_index" / META_FILE, meta)

    by_stage = {}
    for r in rows:
        by_stage[r["阶段"] or "(根)"] = by_stage.get(r["阶段"] or "(根)", 0) + 1

    print(f"[完成] 文件索引 {len(rows)} 行 / 目录索引 {len(drows)} 行")
    print(f"  指纹: 文件数={fp['文件数']}  最大mtime={fp['最大mtime']}")
    for k in sorted(by_stage):
        print(f"  {k:<20} {by_stage[k]:>6}")
    return 0


# ---------------------------------------------------------------- audit

def cmd_audit(args) -> int:
    root = Path(args.root).resolve()
    subs = load_subs(root)
    issues: list[tuple[str, str]] = []

    inbox = root / "_inbox"
    if inbox.exists():
        n = sum(1 for _ in inbox.rglob("*") if _.is_file())
        if n:
            issues.append(("收文积压", f"_inbox 有 {n} 个文件未归位"))

    trash = root / "_trash"
    if trash.exists():
        cutoff = datetime.now().timestamp() - args.trash_days * 86400
        old = [p for p in trash.iterdir() if p.stat().st_mtime < cutoff]
        if old:
            issues.append(("垃圾过期", f"_trash 有 {len(old)} 项超过 {args.trash_days} 天，可清"))

    for wk in WORK_DIRS:
        p = root / wk
        if not p.exists():
            continue
        files = [f for f in p.rglob("*") if f.is_file() and f.name != "README.md"]
        if files:
            issues.append(("工作区未收", f"{wk} 有 {len(files)} 个文件未搬出（成果应进阶段目录并写索引）"))

    loose = [f for f in root.iterdir() if f.is_file()
             and f.name not in ("AGENTS.md", "README.md")]
    if loose:
        issues.append(("根目录散落", f"{len(loose)} 个文件散在根目录: " + ", ".join(f.name for f in loose[:5])))

    bad = []
    for d in root.iterdir():
        if not d.is_dir() or d.name.startswith("."):
            continue
        if d.name in ("_index", "_inbox", "_trash"):
            continue
        if not STAGE_PREFIX.match(d.name):
            bad.append(d.name)
    if bad:
        issues.append(("命名不合契约", "顶层目录未按两位编号: " + ", ".join(bad)))

    missing = [d for d in STAGE_DIRS if not (root / d).exists()]
    if missing:
        issues.append(("目录缺失", f"{len(missing)} 个契约目录不存在: " + ", ".join(missing[:5])))

    cn = root / "_index" / "待确认.md"
    if cn.exists():
        txt = cn.read_text(encoding="utf-8", errors="ignore")
        pend = txt.count("| 待填 |") + txt.count("| ？ |")
        if pend:
            issues.append(("待确认堆积", f"_index/待确认.md 有 {pend} 条未判"))

    print(f"体检: {root}")
    if not issues:
        print("  无异常")
    else:
        for kind, desc in issues:
            print(f"  [{kind}] {desc}")
    print(f"\n共 {len(issues)} 项")
    return 0


def read_csv_skip_meta(path: Path) -> list:
    """读带元数据头的 CSV，跳过 # 开头的注释行。"""
    if not path.exists():
        return []
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        lines = [ln for ln in f if not ln.lstrip().startswith("#")]
    return list(csv.DictReader(lines))


# ---------------------------------------------------------------- report

def cmd_report(args) -> int:
    root = Path(args.root).resolve()
    subs = load_subs(root)
    idx = root / "_index" / "文件索引.csv"

    rows = read_csv_skip_meta(idx)

    by_stage = {}
    by_sub = {}
    for r in rows:
        st = r.get("阶段") or "(根)"
        by_stage[st] = by_stage.get(st, 0) + 1
        if r.get("子项目"):
            by_sub[r["子项目"]] = by_sub.get(r["子项目"], 0) + 1

    total_mb = sum(float(r.get("大小MB") or 0) for r in rows)

    lines = [f"# {workspace_name(root)} · 工作区现状", "",
             f"> 由 `ofw.py report` 于 {now_str()} 生成。这份是**给人看**的，机器读 `_index/文件索引.csv`。", "",
             "## 一句话", "",
             f"共 **{len(rows)}** 个文件 / **{total_mb/1024:.1f} GB**，分布在 {len(by_stage)} 个阶段。", "",
             "## 阶段分布", "", "| 阶段 | 文件数 |", "|---|---|"]
    for k in sorted(by_stage):
        lines.append(f"| {k} | {by_stage[k]} |")

    if by_sub:
        lines += ["", "## 子项目分布", "", "| 子项目 | 文件数 |", "|---|---|"]
        for k in sorted(by_sub):
            lines.append(f"| {k} | {by_sub[k]} |")

    lines += ["", "## 怎么用这个工作区", "",
              "1. 新文件先丢 `_inbox/`，不要说“放哪”。",
              "2. 让 agent 说一句“归位”，它会判阶段、搬过去、写归档日志。",
              "3. 想知道某个东西在哪，看 `_index/文件索引.csv` 或 `_index/README.md`。",
              "4. 阶段推进 / 会议纪要 / 图纸看板走对应 skill，见 `AGENTS.md`。", ""]

    write_text(root / "README.md", "\n".join(lines))
    print(f"[完成] 已重写 README.md（{len(rows)} 个文件）")
    return 0


# ---------------------------------------------------------------- tree

def cmd_tree(args) -> int:
    root = Path(args.root).resolve()
    depth = args.depth

    def walk(p: Path, prefix: str, level: int):
        if level > depth:
            return
        kids = sorted([e for e in p.iterdir() if e.is_dir()
                       and not e.name.startswith(".") and e.name != "__pycache__"],
                      key=lambda x: x.name)
        for i, d in enumerate(kids):
            last = i == len(kids) - 1
            n = sum(1 for _ in d.rglob("*") if _.is_file())
            print(f"{prefix}{'└─ ' if last else '├─ '}{d.name}"
                  + (f"  [{n}]" if n else ""))
            walk(d, prefix + ("   " if last else "│  "), level + 1)

    print(root.name + "/")
    walk(root, "", 1)
    return 0


# ---------------------------------------------------------------- 模板

def brief_template(name, subs, root) -> str:
    sub_lines = "\n".join(f"| {s} |  |  |  |" for s in subs) if subs else "| （单项目，无子项目） |  |  |  |"
    return f"""# {name} · 项目简报

> 机器与人都从这里起步。改这个文件等于改项目的“身份证”。

## 基本信息

| 项 | 内容 |
|---|---|
| 项目名称（按合同） | {name} |
| 项目简称 | |
| 业主 / 建设单位 | |
| 承接单位 | |
| 合同号 | |
| 工作区根 | `{root}` |
| 当前主阶段 | 00 立项前期 |

## 关键节点

| 节点 | 日期 | 依据文件 |
|---|---|---|
| 立项批复 | | |
| 可研批复 | | |
| 初设批复 | | |
| 施工图交付 | | |

## 子项目

| 编号 | 子项目 | 批文号 | 批复投资 |
|---|---|---|---|
{sub_lines}

## 当前轮次

| 轮次 | 起于 | 内容 | 状态 |
|---|---|---|---|
| R1 | {today_str()} | 建工作区 | 进行中 |

## 下游台账

- 飞书「项目管理表」：项目整体进度计划 / 项目技术推进计划 / 会议纪要登记
- 本地台账 `项目索引总表.xlsx`：见 `{pj("10 可行性研究", "01 工程量台账")}`
"""


def agents_template(name, subs) -> str:
    # 注意：AGENTS.md 是**规范**，只允许出现项目名（标题），不内嵌子项目清单等数据。
    # 子项目清单在 _index/项目简报.md + 工作区配置.json。
    return f"""# AGENTS.md · {name}

> **这是工作区契约，不是说明书。** 任何 agent 进入本工作区，先读完这份，再做任何文件操作。
> 由 `open-file` skill 生成。改结构请改 skill，不要在这里打补丁。

## 一、这是什么

一个**项目工作区**。一个工作区 = 一个主项目；主项目按**阶段**推进；阶段内按**本项目自己的子项目**分。

> **本文件只写规范，不写数据。**
> 项目名称、子项目清单、业主、批文号等**数据**，全部在 `_index/项目简报.md` 和 `_index/工作区配置.json`。
> 换一个项目，本文件除了 `<项目名>` 这个占位外**一字不改**。

**阶段是第一层，子项目是第二层。** 不要按子项目建顶层目录——那样每次交付都要横跨所有子项目。

子项目清单去哪看：`_index/项目简报.md` 的「子项目」表。要增删：改 `_index/工作区配置.json` 的 `subprojects` 数组，再跑 `init --force`。

## 二、目录契约（硬约束）

```
<项目根>/
├─ AGENTS.md              ← 本文件，契约（**规范**）
├─ README.md              ← 一页现状（ofw report 生成，别手改）
├─ _index/                ← 索引层：判断的唯一真相源（**数据**）
│   ├─ 项目简报.md         ← 项目身份证：名称/业主/批文号/子项目/关键日期
│   ├─ 目录索引.csv        ← 几百行，**可整份读**，定位到目录
│   ├─ 文件索引.csv        ← 数千行，**不整份读**，只按需检索
│   ├─ 归档日志.csv        ← 谁搬的、凭什么、什么时候
│   ├─ 索引元数据.json     ← 索引生成时间 + 指纹，verify 用它判过期
│   ├─ 待确认.md           ← 机器判不准的，等人拍板
│   └─ 工作区配置.json     ← 子项目清单（脚本读这个）
├─ _inbox/                ← 收文：瞬态，agent 负责清空
├─ _trash/                ← 死物暂存，30 天后清
├─ 00 立项前期/            ← 01 政策文件 · 02 参考文件
│                            03 现场调研与收资 · 04 提案与项目库
├─ 10 可行性研究/          ← 00 报告 / 01 工程量台账 / 99 历史版本 / _work
├─ 15 投标/                ← 商务标、技术标、投标图纸、结果公告
├─ 20 勘察与物探/          ← 01 按子项目 / 02 待对应
├─ 30 方案设计/            ← 00 定案 / 01 图纸 / 02 效果图 / 03 文本 / _work
├─ 40 初步设计/            ← 00 定案 / 01 图纸 / 02 概算 / 03 图纸看板 / 04 设计红线 / 99 历史版本 / _work
├─ 50 施工图/              ← 00 定案 / 01 图纸 / 02 预算 / 03 图纸看板 / 04 GIS底图与影像 / 99 历史版本 / _work
├─ 80 会议纪要与批复文件/   ← 01 会议纪要 / 02 批复        **贯穿全程，不占工序位**
└─ 90 项目管控/            ← 进度、施工情况、内审、提资计划、对账
```

### 编号逻辑（**先读懂这个再用**）

**00~50 是工序，按时间先后排；80/90 是贯穿全程的支撑，不占工序位。**

| 段 | 性质 | 含义 |
|---|---|---|
| `00` | 工序 | 立项前期——还没进正式设计流程 |
| `10` `20` `30` `40` `50` | 工序 | 可研 → 勘察 → 方案 → 初设 → 施工图，**有先后，后者吃前者的输出** |
| `80` `90` | **支撑** | 会议纪要与批复、项目管控——**全程都在产生，不属于任何单一阶段** |

为什么 80/90 要跳这么远？因为它们是**另一种性质的东西**：不发生时序，只发生频次。用 `80` 开头一眼就能看出“这不是一个阶段，是个台账”。

中间留空位（`15` 投标插在可研/勘察之间）是为了将来加阶段不用重排。

> **没有 `90 归档`。** 工作区做完本身就是归档，不需要再搬一次。
> 单个文件的旧版留在各自阶段的 `99 历史版本/`；整包退役进 `_trash/`。

> **没有 `_ref`。** 每个文件都属于某个**工序阶段**，就放到那个阶段里。真判不出阶段的，进 `_index/待确认.md` 问人。

**四条铁律**

1. **一个文件只有一个物理位置。** 别复制到第二个阶段“方便找”——要交叉引用就写进索引。
2. **看板跟图纸走。** 初设看板在 `40 初步设计/03 图纸看板/`，施工图看板在 `50 施工图/03 图纸看板/`。
3. **概算归初设，预算归施工图。** 它们不是独立阶段。
4. **会议纪要和一个项目的全部批复只有一个家**：`80 会议纪要与批复文件/`。
   - 纪要 → `01 会议纪要/`，文件名 `YYYY-MM-DD_主题.md`
   - 批复 → `02 批复/`（立项批复、可研批复、初设批复、专家评审批复，**全在这里**，不按阶段分）

## 三、索引怎么用（**硬规则，违反会导致答错**）

```
_index/
├─ 目录索引.csv   ← 几百行，可整份读。先读这个定位到目录
├─ 文件索引.csv   ← 几千行，不要整份读。用 grep 按需取
└─ 归档日志.csv   ← 每次搬动的记录
```

**读索引前必须先校验新鲜度：**

```powershell
$PY $S verify --root .
# FRESH → 可以用；STALE → 先跑 index 再读
```

索引的指纹存在 `_index/索引元数据.json`（**独立文件，不塞进 CSV**，否则 Excel/pandas 会把注释行当表头、整表废掉）。`verify` 重扫一遍全盘，比对文件数和最大 mtime（4500 文件约 224 ms，可忽略）。

### ⛔ 绝对禁止

**不准拿没校验过的索引，去断言“这个文件不存在”。**

人可能手动往目录里丢文件、可能别的会话改过、可能上次 `index` 之后又搬过。索引过期时说“没有”，就是**静默答错**——比报错更糟。

正解：

1. `verify` → `FRESH` 才用索引
2. `STALE` → 跑 `index` 重建
3. 还是没有 → 才可以说“没有”

> `place` / `apply` 结束后会自动跟跑 `index`，所以只要文件是**经过本 skill 搬的**，索引就是新的。
> 但**人手动改的**它不知道——这就是为什么每次读之前还要 `verify`。

### 索引规模（别担心以后变大）

| 规模 | 目录索引（可整份读） | 文件索引（按需检索） |
|---|---|---|
| 4 千文件 / 470 目录 | ~3 万 tokens | ~29 万 tokens（不整读） |
| 1 万文件 | 增长很慢（目录不会同比例涨） | grep 筛，只取命中行 |

**目录数增长远慢于文件数**，所以哪怕项目做到 5 万文件，目录索引照样能整份读。

## 四、临时工作放在哪

每个阶段有自己的 `_work/`。做初步设计的临时脚本、试算表、中间图，放 `40 初步设计/_work/`。

**收尾动作不是“留着”，是：把成果搬出 `_work` 进正式目录 → 写索引 → 在 `_work/README.md` 记一句这轮干了什么。**

## 五、归位流程（收到新文件时）

```
新文件 → _inbox/ → agent 判阶段 → 搬进阶段目录 → 写 _index/归档日志.csv → 更新索引
```

**判据**（语义判断，不是关键词匹配）：

- 政策、法规、上位规划、通知（**政府/上级发文，不是回给我们的**）→ `00 立项前期/01 政策文件/`
- 学习资料、别人给的案例、既往报建图、概念设计需求、效果图参考 → `00 立项前期/02 参考文件/`
- 轨迹、照片、踏勘、调研报告、提资清单 → `00 立项前期/03 现场调研与收资/`
- 提案、项目库、方向、投资机会 → `00 立项前期/04 提案与项目库/`
- 可研报告、工可、估算、总可研 → `10 可行性研究/`
- 投标：商务标、技术标、投标图纸、结果公告 → `15 投标/`
- **勘察报告、测量成果、地勘、钻探、物探** → `20 勘察与物探/01 按子项目/<子项目>/`
- **勘察但对不上子项目** → `20 勘察与物探/02 待对应/`（**不要硬塞**，见下）
- 方案设计：图纸、效果图、设计说明、设计任务书 → `30 方案设计/`
- 初设、概算、**设计红线** → `40 初步设计/`（红线进 `04 设计红线/`）
- 施工图、预算、**GIS 底图/卫星影像/CAD 底图** → `50 施工图/`（底图进 `04 GIS底图与影像/`）
- **会议纪要、碰头会** → `80 会议纪要与批复文件/01 会议纪要/`
- **批复、复函、立项批文、核准、专家评审意见、校审记录** → `80 会议纪要与批复文件/02 批复/`
- **项目管控表：进度、施工情况、内审表、提资计划、图纸概算进度、对账** → `90 项目管控/`

> **批复贯穿全程，不按阶段分。** 立项批复、可研批复、初设批复、专家评审批复——全在 `80 …/02 批复/`。
> 它和会议纪要同一性质：**全程都在产生，不属于任何单一阶段**。这也是为什么它们编号在 80，不在 00。

> **红线跟初设、底图跟施工图**——两条明确指定，别再按“跨阶段共用”塞进公共目录。
> 拿不准就**问一句**，不要自己发明一个“公共区”。

### 勘察报告对不上子项目怎么办（2026-12-03）

**勘察报告和子项目不保证一一对应——但多数情况是对得上的。**

1. 报告封面/文件名**写了某个子项目全名** → `20 勘察与物探/01 按子项目/<子项目>/`（**默认走这条**）
2. **少数判不准的** → `20 勘察与物探/02 待对应/`，文件名 `【归属线索】报告类型_日期.pdf`
3. **不要**为了“看起来整齐”硬塞进某个子项目——以后按子项目找会找不到

`02 待对应/` 允许有东西，但它**不应该占多数**。攒多了说明子项目口径本身该重理。

**判不准就放 `_index/待确认.md`，问人一句，不要猜。**

## 六、下游 skill（不要重新发明）

| 场景 | 用哪个 skill | 说明 |
|---|---|---|
| 可研/方案/初设里的工程量抽成台账 | `project-ledger` | 产出 `项目索引总表.xlsx`，05 待核实清单要人填 |
| **会议纪要 → 云端台账** | **`pm-gantt-sync`** | **必读**：纪要写进飞书多维表格三层台账（整体进度 / 技术推进 / 会议纪要登记）。云端同步记录走它，不要在本地另造一套 |
| 图纸 PDF → 按专业/类型的看板 | `drawing-atlas` | 产出看板 HTML + 清单 xlsx，放对应阶段的 `03 图纸看板/` |
| 现场轨迹 + 照片 → 调研报告 | `field-survey-report` | 产出进 `00 立项前期/03 现场调研与收资/` |
| 方向发散 / 策划提案 | `direction-proposal` | 产出进 `00 立项前期/04 提案与项目库/` |
| 场地周边竞品 / 大交通 | `site-scan` | 产出进 `00 立项前期/03 现场调研与收资/` |
| 分区 / 指标 / 节点 | `site-program` | 产出进 `00 立项前期/04 提案与项目库/` |
| 录音 → 逐字稿 | `asr-sensevoice` | 逐字稿进 `80 会议纪要与批复文件/01 会议纪要/` |
| 逐字稿 → 纪要 | `rec-digest` | 产物进 `80 会议纪要与批复文件/01 会议纪要/` |

> `pm-gantt-sync` 是**云端**口径，本工作区是**本地**口径。两边都要动时：先本地归位纪要文件，再跑 pm-gantt-sync 写飞书，顺序不要反。

## 七、脚本入口

```powershell
PY=C:\\Users\\<你的用户名>\\miniconda3\\python.exe
S=~/.dsh/skills/open-file/scripts/ofw.py

$PY $S probe  --root .                          # 体检现状
$PY $S verify --root .                          # **读索引前必跑**：FRESH/STALE
$PY $S index  --root .                          # 重建文件索引 + 目录索引
$PY $S audit  --root .                          # 查问题
$PY $S report --root .                          # 重写 README（项目名从 项目简报.md 读）
$PY $S place  --root . --src "_inbox/x.pdf" --to "10 可行性研究/00 报告/…" --reason "…"
$PY $S tree   --root . --depth 3                # 看树
```

## 八、禁止

- ❌ 不要在工作区根目录新建计划外的顶层目录。要新阶段 → 改 skill → 重新 init。
- ❌ 不要移动 `_index/` 里的文件。
- ❌ 不要在阶段目录里再套一层“收文/发文/最终版”这类人类归档语义。
- ❌ 不要删 `_index/归档日志.csv` 的任何行——它是审计链。
- ❌ 不要绕过 `ofw.py` 手工大搬家（会丢日志、断索引）。
"""



def stage_readme(stage: str) -> str:
    desc = {
        "90 项目管控": """# 90 项目管控

**不是设计成果，是“这个项目现在到哪了”的自查表。**

- 项目情况表、施工情况表
- 时间计划表 / 甘特
- 图纸及概算进度
- 内审表、提资计划、对账表

> 与 `80 会议纪要与批复文件/01 会议纪要/` 的分工：
> 纪要记**别人说了什么**，这里记**我们自己要到哪一步**。
>
> 飞书「项目管理表」（三层台账）由 `pm-gantt-sync` 维护，那是**云端**口径；
> 这里放**本地**的核对底稿。两边不一致时，以云端为准，回头改本地。
""",
        "80 会议纪要与批复文件": """# 80 会议纪要与批复文件

**贯穿全程的支撑，不属于任何单一阶段。** 这也是它编号在 80 的原因。

## 结构

- `01 会议纪要/`：所有阶段的会议纪要、碰头会、评审会记录。
  文件名 `YYYY-MM-DD_主题.md`。
- `02 批复/`：所有批复、复函、核准。
  从**立项批复** → **可研批复** → **初设批复** → **专家评审批复**，全在这里，**不按阶段分**。

## 为什么不按阶段分

批复是**别人对我们文件的判定**，从项目最开始一直到后期都在产生。
按阶段分会导致同一个批复的性质在不同阶段重复出现，找的时候还得先猜是哪一阶段。

现在只要知道「是批复」，直接来 `02 批复/`，用文件名搜项目名即可。

> 与之对照：政策文件（政府/上级发文，不是回给我们的）在 `00 立项前期/01 政策文件/`。
> 区别是——**批复是针对这个项目的，政策是针对所有项目的**。
""",
        "20 勘察与物探": """# 20 勘察与物探

勘察是**独立工序阶段**，在可研之后、方案设计之前。

## 结构

- `01 按子项目/`：**确认过属于哪个子项目**的勘察报告、测量成果、物探、报价。
- `02 待对应/`：**还不知道对应哪个子项目**的报告。

## 为什么有「待对应」

**勘察报告和子项目不保证一一对应。**

多数情况下对得上——文件名或报告封面直接写了子项目全名，那就直接进 `01 按子项目/`，没什么可犹豫的。

但有**少数情况**会撞上对不上的：

- 一份报告覆盖了不止一个子项目（几个子项目共用一片场地）
- 一份报告只覆盖了某个子项目的一段
- 报告对应的是园区里**另一个工程**，不属于这几个子项目
- 业主自己也不确定这份报告服务哪一项

撞上了不要硬塞。进 `02 待对应/`，文件名写成 `【归属线索】报告类型_日期.pdf`，方括号里写封面上的工程名。

> 等人确认了归哪个子项目，再搬进 `01 按子项目/<子项目>/`，记 `_index/归档日志.csv`。
> 这个目录**允许长期有东西**——它反映的是事实（有些报告确实口径不同），不是待清理的垃圾。
> 但它**不应该占据多数**。如果 `02 待对应/` 越攒越多，说明子项目口径本身该重新理了。

## 判据

- 文件名 / 报告封面写了某个子项目全名 → `01 按子项目/<子项目>/`
- 只写了园区名、或写的工程名不在子项目清单里、或干脆没写 → `02 待对应/`
- **报价表**（不是成果）→ 也进 `01 按子项目/` 对应子项目下
- 拿不准就**问一句**，别猜
""",
        "10 可行性研究": """# 10 可行性研究

**第一个真正的工序阶段。先有可研，才有后面的东西。**

- `00 报告/`：按子项目放可研报告原文、附件。**可研就是报告，不拆“定案/分册”**，批复版也在这（文件名带「批复」）。
- `01 工程量台账/`：把可研的工程量拆成专业表，给 `project-ledger` 用。
- `99 历史版本/`：被取代的旧稿（不要日常用）。
- `_work/`：本轮临时的取价依据、试算、脚本。

> 总可研（含多个子项目的合集本）放 `00 报告/_总可研/`。
""",
        "15 投标": """# 15 投标

**可研完成之后、勘察之前的投标阶段。** 纯投标相关，不含中标后的实施文件。

- 商务标
- 技术标
- 投标图纸
- 招标文件、答疑澄清
- 结果公告、中标通知书

> 中标后形成的合同，属于项目的"出生证明"，归 `00 立项前期/`。
""",
        "30 方案设计": """# 30 方案设计

**和初步设计平级的大阶段。**

- `00 定案/`：通过评审的那一版方案。
- `01 图纸/`：按子项目。总平、平立剖、分析图。
- `02 效果图/`：按子项目。透视图、鸟瞰、动画帧。
- `03 文本/`：设计说明、设计任务书、方案汇报稿、评审意见回复。
- `_work/`：临时拼图、试算、渲染脚本。

> 方案阶段的图纸通常**没有强制的图框规范**，所以不强制按专业分。
> 但如果某子项目专业多了（建筑/景观/市政分开出），可以在 `01 图纸/` 下再按专业分。
""",
        "40 初步设计": """# 40 初步设计

- `00 定案/`：报批/批复的那一版。
- `01 图纸/`：按子项目 → 专业。版本用文件名尾段 `_v03`。
- `02 概算/`：**概算是初设的产物，不是独立阶段。**
- `03 图纸看板/`：`drawing-atlas` 出的看板，图纸变了就重生成。
- `04 设计红线/`：设计红线 DWG / KML。**红线是初设的输入，放这里不放公共区。**
- `99 历史版本/`：被取代的旧稿（不要日常用）。
- `_work/`：临时脚本、试算表、中间图。
""",
        "50 施工图": """# 50 施工图

- `00 定案/`：最终交付版。
- `01 图纸/`：按子项目 → 专业。
- `02 预算/`：**预算是施工图的产物。**
- `03 图纸看板/`：施工图看板。
- `04 GIS底图与影像/`：CAD 底图、卫星影像、QGIS 工程。**画完图之后拿去对照查看用的，属施工图阶段。**
- `99 历史版本/`：被取代的旧稿（不要日常用）。
- `_work/`：打印出图日志、拼图脚本、临时 PDF。
""",
    }
    return desc.get(stage, f"# {stage}\n")


def work_readme(stage: str) -> str:
    return f"""# _work · {stage} 临时工作区

这轮（起于 ____）在做什么：

（一句话）

## 产出

| 成果 | 已搬到 |
|---|---|
| | |

## 可丢的

- 

## 收尾检查

- [ ] 成果都搬出 `_work` 了
- [ ] 索引已重建（`ofw.py index`）
- [ ] 本文件已更新
"""


def index_readme() -> str:
    return """# _index · 索引层

**这是判断的唯一真相源。** 文件在哪不重要，索引说它在哪才重要。

| 文件 | 谁写 | 用途 |
|---|---|---|
| `项目简报.md` | 人 + agent | 项目身份证：业主、批文号、关键日期、当前轮次 |
| `目录索引.csv` | `ofw.py index` | 每个目录一行：文件数、大小、类型分布、最新修改。**几百行，可整份读** |
| `文件索引.csv` | `ofw.py index` | 每个文件一行：阶段/子项/类型/版本/状态。**几千行，只 grep 不整读** |
| `索引元数据.json` | `ofw.py index` | 索引指纹（文件数 + 最大 mtime），`verify` 用它判过期 |
| `归档日志.csv` | `ofw.py` 自动 | 审计链：什么时候谁把什么从哪搬到哪，依据是什么 |
| `待确认.md` | agent 写，人判 | 机器判不准的归位 |
| `工作区配置.json` | `ofw.py init` | 子项目清单等机器配置 |

## 读法（给 agent）

1. **先 `verify`**：`& $PY $S verify --root .`。`STALE` 就先 `index` 重建。
   **不准拿过期索引断言“文件不存在”——那是静默答错。**
2. 读 `目录索引.csv`（整份，几百行），定位到 2~5 个候选目录。
3. 对 `文件索引.csv` grep 关键词，只取命中行。
4. 打开目标文件。

## 读法（给人）

- 想找东西 → 直接问 agent「XX 在哪」。
- 想总览 → 看根目录 `README.md`（`ofw.py report` 生成）。
- 想查某文件为什么在这 → `归档日志.csv`。
- 两个 CSV 都能直接用 Excel 打开（纯净 CSV，无注释行）。"""


# ---------------------------------------------------------------- CLI

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="ofw", description="open-file 项目工作区引擎",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"ofw {VERSION}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("probe", help="体检当前目录")
    p.add_argument("--root", default=".")
    p.set_defaults(func=cmd_probe)

    p = sub.add_parser("init", help="建树 + 写契约")
    p.add_argument("--root", default=".")
    p.add_argument("--name", default="", help="项目名称（按合同）；省略则用目录名")
    p.add_argument("--subprojects", default="", help="子项目，分号分隔")
    p.add_argument("--force", action="store_true", help="覆盖已有契约")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("plan", help="出迁移计划（只看不动）")
    p.add_argument("--root", default=".")
    p.add_argument("--mapping", required=True)
    p.set_defaults(func=cmd_plan)

    p = sub.add_parser("apply", help="执行迁移（需 --yes）")
    p.add_argument("--root", default=".")
    p.add_argument("--mapping", required=True)
    p.add_argument("--yes", action="store_true", help="真动手；不加只预演")
    p.add_argument("--no-index", action="store_true", help="搬完不自动重建索引")
    p.set_defaults(func=cmd_apply)

    p = sub.add_parser("place", help="单文件归位")
    p.add_argument("--root", default=".")
    p.add_argument("--src", required=True)
    p.add_argument("--to", required=True)
    p.add_argument("--reason", default="")
    p.add_argument("--sub", default="", help="所属子项目（自检用）")
    p.add_argument("--no-index", action="store_true", help="搬完不自动重建索引")
    p.set_defaults(func=cmd_place)

    p = sub.add_parser("index", help="重建文件索引 + 目录索引")
    p.add_argument("--root", default=".")
    p.set_defaults(func=cmd_index)

    p = sub.add_parser("verify", help="校验索引是否过期（读索引前必跑）")
    p.add_argument("--root", default=".")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("audit", help="体检问题")
    p.add_argument("--root", default=".")
    p.add_argument("--trash-days", type=int, default=30)
    p.set_defaults(func=cmd_audit)

    p = sub.add_parser("report", help="重写 README")
    p.add_argument("--root", default=".")
    p.add_argument("--name", default="", help="已废弃：项目名从 工作区配置.json 读")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("tree", help="打印目录树")
    p.add_argument("--root", default=".")
    p.add_argument("--depth", type=int, default=2)
    p.set_defaults(func=cmd_tree)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
