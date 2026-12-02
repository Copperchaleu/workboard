"""Real desktop acceptance check. Opens only a new temporary folder and text file."""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from workboard.desktop import open_native
from workboard.store import Store


def main():
    sample = Path(tempfile.mkdtemp(prefix="workboard-desktop-")).resolve()
    store = Store(sample / "state" / "workboard.sqlite3")
    store.set_workspace(str(sample / "工作目录"))
    item = store.create(dict(kind="contract", date="2026-12-02", contract_type="采购合同", contract_number="示例-0001",
                             company="演示单位", title="本机打开检查", amount="12.80",
                             sales="示例人员"), "desktop-check")
    folder = store.open_path(item["id"])
    file = folder / "默认应用检查.txt"
    file.write_text("法务工作台测试原件。此文件位于临时演示目录。", encoding="utf-8")
    detail = store.get(item["id"])
    open_native(folder)
    open_native(store.open_path(item["id"], detail["files"][0]["id"]))
    print("系统已接受打开文件夹与原件的请求。临时目录：", sample)


if __name__ == "__main__":
    main()
