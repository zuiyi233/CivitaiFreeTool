# -*- coding: utf-8 -*-
"""符号地图的契约测试：跑 --verify（语义判据），不判行号。

行号漂移只由 --check 判；这里是为了让 pytest 抓「镜像真的漂移了」和「摘要块不见了」，
这两种都是不会自己报错的静默腐烂。
"""
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GEN = ROOT / "scripts" / "symbol-map.py"
DOC = ROOT / "docs" / "symbol-map.md"
AGENTS = ROOT / "AGENTS.md"
TABLE_HEAD = "| 变量名 | 出处文件 | 行号/位置 | 关联文件 | 用途说明 |"


def run(mode):
    return subprocess.run([sys.executable, str(GEN), mode], cwd=str(ROOT),
                          capture_output=True, text=True, encoding="utf-8", errors="replace")


class SymbolMapContract(unittest.TestCase):
    def test_verify_passes(self):
        proc = run("--verify")
        self.assertEqual(proc.returncode, 0,
                         "--verify 失败：\n%s\n%s" % (proc.stdout, proc.stderr))

    def test_doc_exists_and_is_a_generated_artifact(self):
        self.assertTrue(DOC.exists(), "docs/symbol-map.md 缺失，跑 python scripts/symbol-map.py --write")
        text = DOC.read_text(encoding="utf-8")
        self.assertIn("由 `python scripts/symbol-map.py --write` 生成", text)
        self.assertIn("勿手改", text)

    def test_every_section_uses_the_fixed_five_columns(self):
        text = DOC.read_text(encoding="utf-8")
        for heading in ("## 一、", "## 二、", "## 三、", "## 四、", "## 五、", "## 六、", "## 七、", "## 八、"):
            self.assertIn(heading, text, "少了分节 %s" % heading)
        # 一～八 + 1.1 + 2.1/3.1/6.1/7.1 的表头都是同一行，将来 grep 得到
        self.assertGreaterEqual(text.count(TABLE_HEAD), 12)

    def test_manual_mirror_section_reports_every_group(self):
        text = DOC.read_text(encoding="utf-8")
        for mid in ("M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8", "M9", "M10", "M11", "M12"):
            self.assertIn("**%s " % mid, text, "§1.1 少了镜像组 %s" % mid)

    def test_agents_prompt_block_in_place(self):
        self.assertTrue(AGENTS.exists(), "仓库根缺少每次会话必读的提示词文件 AGENTS.md")
        text = AGENTS.read_text(encoding="utf-8")
        self.assertIn("<!-- SYMBOL-MAP:BEGIN", text)
        self.assertIn("<!-- SYMBOL-MAP:END -->", text)
        # 摘要块不带行号：行号会漂，进了必读文件就是骗人
        block = text.split("<!-- SYMBOL-MAP:BEGIN", 1)[1].split("<!-- SYMBOL-MAP:END", 1)[0]
        for noisy in [ln for ln in block.splitlines() if ".py:" in ln or ".js:" in ln]:
            self.fail("摘要块里出现了行号，应该只放文件与符号名：%s" % noisy)


if __name__ == "__main__":
    unittest.main()
