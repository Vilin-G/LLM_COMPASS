"""本机生成管理员密码哈希 / API token 哈希（第五阶段 B 初始化工具）。

    python scripts/hash_admin_password.py                  # 交互输入密码（不回显）
    python scripts/hash_admin_password.py --generate-api-token

密码哈希输出形如 ``pbkdf2-sha256$600000$<salt>$<hash>``，把整行填入本机
``.env`` 的 ``ADMIN_PASSWORD_HASH=``；API token 明文只在生成时打印一次，
把其 ``ADMIN_API_TOKEN_HASH=``（哈希行）填入 ``.env``，明文 token 由你
本机保存（不要提交、不要写进仓库/README 示例）。脚本不写任何文件、
不记录密码/token 到日志。切勿把密码作为命令行参数传入（会进 shell 历史）。
"""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from llm_compass.security import generate_api_token, hash_api_token, hash_password  # noqa: E402

MIN_PASSWORD_LENGTH = 12


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="本机生成 LLM Compass 管理员密码哈希 / API token 哈希")
    parser.add_argument(
        "--generate-api-token",
        action="store_true",
        help="生成随机 API bearer token：打印明文（仅一次）与应填入 .env 的哈希",
    )
    parser.add_argument(
        "--iterations",
        type=int,
        default=600_000,
        help="PBKDF2 迭代次数（默认 600000）",
    )
    args = parser.parse_args(argv)

    if args.generate_api_token:
        token = generate_api_token()
        print("API token（明文，仅此一次，请本机妥善保存，不要提交到仓库）：")
        print(token)
        print("填入 .env 的 ADMIN_API_TOKEN_HASH：")
        print(hash_api_token(token))
        return 0

    password = getpass.getpass("请输入管理员密码（输入不回显）：")
    if len(password) < MIN_PASSWORD_LENGTH:
        print(f"密码长度至少 {MIN_PASSWORD_LENGTH} 个字符。", file=sys.stderr)
        return 2
    confirm = getpass.getpass("请再次输入管理员密码确认：")
    if confirm != password:
        print("两次输入不一致，未生成哈希。", file=sys.stderr)
        return 2
    print("把下面这一行填入本机 .env 的 ADMIN_PASSWORD_HASH（哈希可公开程度等同密文，不要替换为明文）：")
    print(hash_password(password, iterations=args.iterations))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
