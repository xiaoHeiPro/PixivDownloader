# -*- coding: utf-8 -*-
"""
cli.py — 命令行入口（保留原命令行用法，方便脚本化调用）

用法:
    python cli.py https://www.pixiv.net/artworks/148731760 -o D:/pixiv -w 4
    python main.py --cli 148731760
"""

import argparse
import sys

from app.core import run_download, load_config, save_config, default_log, PixivError


def cli_main(argv=None):
    cfg = load_config()
    parser = argparse.ArgumentParser(description="Pixiv 原图下载器（仅公开作品）")
    parser.add_argument("target", help="作品页 URL 或作品 ID")
    parser.add_argument("-o", "--output", default=cfg["output_dir"], help="保存目录")
    parser.add_argument("-w", "--workers", type=int, default=cfg["workers"], help="并发线程数")
    args = parser.parse_args(argv)

    try:
        run_download(args.target, args.output, args.workers)
    except PixivError as e:
        default_log(f"错误：{e}")
        return 1
    except KeyboardInterrupt:
        default_log("已取消。")
        return 130
    except Exception as e:
        default_log(f"未知错误：{type(e).__name__}: {e}")
        return 1

    # 记住本次参数，GUI 与 CLI 共享配置
    save_config({**cfg, "output_dir": args.output, "workers": args.workers})
    return 0


if __name__ == "__main__":
    sys.exit(cli_main())
