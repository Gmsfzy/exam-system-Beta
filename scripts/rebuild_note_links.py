# -*- coding: utf-8 -*-
"""笔记双链边表回填（v7.29 第三批，迁移 0057 上线后的补数据入口）。

边表 `study_note_link` 是正文里 [[目标]] 的物化索引，写路径已挂钩子，但历史笔记
不会自己长出边：不回填的话「谁引用了我」「待创建链接」对老笔记永远是空，看上去
就像功能坏了。所以默认 **dry-run 只报数不写库**，看清 add/remove 规模再 --apply。

用法：
    python scripts/rebuild_note_links.py                  # 全库 dry-run，只统计
    python scripts/rebuild_note_links.py --users 1,2      # 指定账号 dry-run
    python scripts/rebuild_note_links.py --apply          # 真写库

安全口径（三条，都写进了实现）：
1. 只写边表，**不改一行笔记正文**——真值永远在正文里，索引不许反过来改内容；
2. 逐账号 ORM 写并单独提交，不用 `Query.delete()/update()`：bulk 语句不进
   after_flush，PG 改了而 SQLite 镜像一行不动（隐患 #24 的实机形状）；
3. 幂等：同一篇笔记重复跑只补差集，跑两次 --apply 第二次必然 add=0/remove=0。
"""
import os
import sys
import argparse

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import app as _app                    # noqa: E402,F401  导入即注册全部模型并装好 config
from database import db               # noqa: E402
from api.learning_routes import rebuild_note_links   # noqa: E402


def _parse_users(raw):
    if not raw:
        return None
    ids = []
    for piece in str(raw).split(','):
        piece = piece.strip()
        if piece:
            ids.append(int(piece))
    return ids or None


def main():
    ap = argparse.ArgumentParser(description='笔记双链边表回填（默认 dry-run）')
    ap.add_argument('--users', help='只处理这些 user id，逗号分隔；缺省为全库')
    ap.add_argument('--apply', action='store_true', help='真正写库（缺省只统计）')
    ap.add_argument('--per-user', type=int, default=1000,
                    help='单个账号最多处理多少篇笔记，默认 1000（与图谱接口同口径）')
    args = ap.parse_args()

    try:
        user_ids = _parse_users(args.users)
    except ValueError:
        print('[error] --users 只接受逗号分隔的数字')
        return 2

    with _app.app.app_context():
        import sqlalchemy as sa
        from database.models import StudyNoteLink      # noqa: F401
        # 不拿 db.create_all() 代替迁移：那会把「库里缺的所有表」一并建出来，
        # 等于绕过 alembic 版本历史。表不在就让人先去跑迁移，不替用户静默改结构
        insp = sa.inspect(db.engine)
        if not insp.has_table(StudyNoteLink.__tablename__):
            print(f'[error] 表 {StudyNoteLink.__tablename__} 不存在，'
                  '请先执行 flask db upgrade（迁移 0057）再回填')
            return 2
        stats = rebuild_note_links(user_ids=user_ids, dry_run=not args.apply,
                                   per_user=args.per_user)

    mode = 'APPLY（已写库）' if args.apply else 'DRY-RUN（未写库）'
    print(f'[{mode}] 账号 {stats["users"]} 个 / 笔记 {stats["notes"]} 篇')
    print(f'  需新增边 {stats["add"]} 条，需删除陈旧边 {stats["remove"]} 条，'
          f'涉及笔记 {stats["dirty_notes"]} 篇')
    if not args.apply and stats['dirty_notes']:
        print('  下一步：确认规模合理后加 --apply 真写（本命令重复跑安全）')
    elif args.apply:
        print('  完成。图谱与阅读视图仍以正文现算为准，本表只服务引用反查与待创建链接')
    return 0


if __name__ == '__main__':
    sys.exit(main())
