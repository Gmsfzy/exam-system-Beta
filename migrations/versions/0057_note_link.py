"""v7.29 笔记双链边表 study_note_link（Obsidian 化第三批，方言可移植）

边表是正文里 [[目标]] 的物化索引，不是第二份真值：只用来把「待创建链接」与
「谁引用了我」变成可 SQL 查询，避免每开一次图谱就扫一千篇正文。

刻意只建列与索引、不写任何 CHECK 约束：alembic batch 模式对命名 CHECK 在 SQLite
上是静默 no-op（v7.14 踩过），而 PG/SQLite 两侧镜像对账还要额外认白名单。

Revision ID: 0057_note_link
Revises: 0056_note_notebook_share
Create Date: 2026-11-23
"""
import sqlalchemy as sa
from alembic import op

revision = '0057_note_link'
down_revision = '0056_note_notebook_share'
branch_labels = None
depends_on = None

TABLE = 'study_note_link'


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if insp.has_table(TABLE):
        return                     # 幂等：create_all 与迁移双跑不冲突

    op.create_table(
        TABLE,
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('user.id'), nullable=False),
        sa.Column('source_note_id', sa.Integer(),
                  sa.ForeignKey('study_note.id', ondelete='CASCADE'), nullable=False),
        sa.Column('target_title', sa.String(length=200), nullable=False),
        # 时间列与仓内其余迁移同写 sa.DateTime()：UTCDateTime 的 impl 就是无 tz 的
        # DateTime，两方言落库列型一致，不需要按方言分支
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('source_note_id', 'target_title', name='uq_note_link_source_target'),
    )
    op.create_index('ix_note_link_user_target', TABLE, ['user_id', 'target_title'])
    op.create_index('ix_note_link_source', TABLE, ['source_note_id'])


def downgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table(TABLE):
        return
    for idx in ('ix_note_link_source', 'ix_note_link_user_target'):
        if idx in {i['name'] for i in insp.get_indexes(TABLE)}:
            op.drop_index(idx, table_name=TABLE)
    op.drop_table(TABLE)
