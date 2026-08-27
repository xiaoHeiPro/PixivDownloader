# -*- coding: utf-8 -*-
"""
main.py — 程序总入口
    python main.py          -> 启动桌面端 GUI
    python main.py --cli .. -> 走命令行（见 cli.py）
"""

import sys

from app.core import load_config, save_config


def main():
    # 纯命令行模式：python main.py --cli <url> [-o dir] [-w n]
    if len(sys.argv) >= 2 and sys.argv[1] == "--cli":
        from cli import cli_main
        sys.exit(cli_main(sys.argv[2:]))

    from app.gui import run
    run()


if __name__ == "__main__":
    main()
