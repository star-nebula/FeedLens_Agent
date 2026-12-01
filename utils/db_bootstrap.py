"""数据库自举：首次启动自动建表并种子默认用户（幂等）。

为什么需要：`data/feedlens.db` 不进 git（`.gitignore` 忽略 `*.db`），
新克隆的仓库没有库文件。若 UI 在管线首次运行前就读 `briefs` / `users`，
会直接 `sqlite3.OperationalError: no such table`。此处保证任何入口
（UI / demo.cmd / 容器）启动时都先把 schema 准备好。

Usage:
    from utils.db_bootstrap import ensure_db
    ensure_db()
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DEFAULT_DB_PATH = "data/feedlens.db"


def ensure_db(db_path: str | None = None) -> str:
    """幂等建库：创建 11 张表 + 索引，并在无用户时种子默认用户。

    Returns:
        实际使用的 db 路径。
    """
    from models.database import Database

    db_path = db_path or DEFAULT_DB_PATH
    # 相对路径按项目根目录解析，避免从其它工作目录启动时落到别处
    if not os.path.isabs(db_path):
        db_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), db_path
        )

    db = Database(db_path)
    db.init_schema()
    with db.get_connection() as conn:
        if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
            conn.execute("INSERT INTO users (goal_text) VALUES (?)", ("",))
    return db_path


if __name__ == "__main__":
    print("[db_bootstrap] ready at", ensure_db())