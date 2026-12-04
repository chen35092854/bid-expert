"""Initialize or resume a technical bid project in a WorkBuddy workspace."""
import argparse
from pathlib import Path
import subprocess
import sys

RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
EXAMPLE = RUNTIME / "examples" / "虚构标包-图书馆设备巡检"
DEMO_FILES = (
    ("虚构招标资料.md", "01-原始资料"),
    ("通用技术标样板.docx", "01-原始资料/模版"),
)


def stage_demo(workspace):
    pending = []
    for name, folder in DEMO_FILES:
        data = (EXAMPLE / name).read_bytes()
        destination = workspace / folder / name
        if destination.is_symlink():
            raise ValueError(f"样例路径指向符号链接：{destination}")
        if destination.exists():
            if not destination.is_file() or destination.read_bytes() != data:
                raise ValueError(f"样例文件有同名冲突：{destination}")
        else:
            pending.append((destination, data))
    for destination, data in pending:
        with destination.open("xb") as output:
            output.write(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--demo", action="store_true")
    args = parser.parse_args()
    try:
        workspace = args.workspace.expanduser().resolve(strict=True)
        if not workspace.is_dir() or workspace.is_relative_to(RUNTIME.parent):
            raise ValueError("请选择一个已存在的本地项目文件夹。")
        command = [sys.executable, "-B", str(RUNTIME / "tools" / "bid_workflow.py"), str(workspace)]
        subprocess.run([*command, "init"], check=True, capture_output=True, text=True, encoding="utf-8")
        if args.demo:
            stage_demo(workspace)
        subprocess.run([*command, "status"], check=True)
    except subprocess.CalledProcessError as error:
        parser.exit(error.returncode, error.stderr or f"工作流执行失败：{error}\n")
    except (OSError, ValueError) as error:
        parser.exit(1, f"项目初始化失败：{error}\n")


if __name__ == "__main__":
    main()
