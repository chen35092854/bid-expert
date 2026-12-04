"""Create the local directory layout for a technical bid project."""

import argparse
from pathlib import Path

PROJECT_DIRECTORIES = (
    "00-项目控制",
    "01-原始资料",
    "02-需求与事实",
    "03-响应策略",
    "04-章节纲要",
    "05-章节正文",
    "06-审查记录",
    "07-交付",
)
TEMPLATE_DIRECTORY = "01-原始资料/模版"


def initialize(project: Path) -> None:
    """Create missing project directories without replacing existing files."""
    for name in (*PROJECT_DIRECTORIES, TEMPLATE_DIRECTORY):
        (project / name).mkdir(parents=True, exist_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="本地技术标项目目录")
    args = parser.parse_args()
    try:
        initialize(args.project)
    except OSError as error:
        parser.exit(1, f"初始化失败：{error}\n")
    print(f"项目目录已准备好：{args.project.resolve()}")


if __name__ == "__main__":
    main()
