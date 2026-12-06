"""Verify the completed local A/B artifacts and format the unedited outlines for reading."""
import json
import re

from compare_fulltext_outlines import FIELDS, OUT, documents


def load(name):
    return json.loads((OUT / (name + ".json")).read_text(encoding="utf-8"))


def main():
    profiles = load("paper-profiles")
    assert len(profiles) == 3
    for actual, (p, starts, raw) in zip(profiles, documents()):
        assert actual["sha256"] == p["sha256"] and actual["excerpts"] == p["excerpts"]
        assert len(actual["analysis"]) == len(starts)-1
        for ch, a, b in zip(actual["analysis"], starts, starts[1:]):
            assert (ch["start"],ch["end"]) == (a,b-1)
            assert ch["characters"] == sum(len(raw[i]) for i in range(a,b))
            assert set(range(a,b)) == {i for n in ch["notes"] for i in range(n["pages"][0],n["pages"][1]+1)}
            assert all(n["finding"] and n["evidence"] in raw[n["evidence_page"]] for n in ch["notes"])
    text = ["# 运维案例：八份原始生成目录", "",
            "本文件为本地模型原始回答（仅加目录编号和排版，未改写或修正内容）。"
            "其中的技术设想、实验、章节引用都是模型说法，不代表学生已做过这些工作，也不代表引用一定成立。", "",
            "固定学生输入：" + FIELDS["title"] + "；成果形式：算法与应用结合。  ",
            "研究内容：" + FIELDS["completed_work"] + "  ", "结构问题：" + FIELDS["requirements"], "",
            "A：固定论文、一级目录及每篇两个知识库正文短摘录。B：完全相同，另加各章的全文阅读笔记。"
            "两组均在本机用同一个 Qwen3-4B-Instruct-2507（Q4_K_M）、温度 0、种子 42 生成。", ""]
    for group in ("三篇合用","算法型","应用型","综合型"):
        for label in ("A","B"):
            out = load(group+"-"+label)
            text.extend([f"## {group} · {label}", "", "**关于是否分章的原回答：** " + out["decision"], ""])
            for i, ch in enumerate(out["outline"],1):
                assert ch["chapter"].strip() and ch["reason"].strip() and ch["sections"]
                title = ch["chapter"] if re.match(r"第.+章|\d+[ .、]",ch["chapter"]) else f"{i}. {ch['chapter']}"
                text.extend([f"### {title}", "", "**分章理由：** "+ch["reason"], ""])
                for j, sec in enumerate(ch["sections"],1):
                    assert sec["section"].strip() and sec["subtopics"] and all(s.strip() for s in sec["subtopics"])
                    label = re.sub(r"^\s*\d+(?:\.\d+)+\s*", "", sec["section"])
                    text.append(f"- {i}.{j} {label}")
                    for k, topic in enumerate(sec["subtopics"],1):
                        label = re.sub(r"^\s*\d+(?:\.\d+)+\s*", "", topic)
                        text.append(f"  - {i}.{j}.{k} {label}")
                text.append("")
    (OUT/"八份生成目录与分章理由.md").write_text("\n".join(text), encoding="utf-8")
    print("Verified original PDFs, chapter coverage, evidence locations and all eight three-level outputs.")


if __name__ == "__main__":
    main()
