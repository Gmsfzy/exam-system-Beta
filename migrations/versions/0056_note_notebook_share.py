"""v7.27 学习笔记公开 / 代码笔记本社区发布回链

学习笔记此前只有「自己可见」：补 is_public 与 share_post_id / share_moment_id，
公开后他人可读，发布到社区后回链帖子或动态（幂等）。
代码笔记本已有 visibility（private/public），只补 share_post_id / share_moment_id。

Revision ID: 0056_note_notebook_share
Revises: 0055_insight_kind_paper
Create Date: 2026-11-23
"""
import sqlalchemy as sa
from alembic import op

revision = '0056_note_notebook_share'
down_revision = '0055_insight_kind_paper'
branch_labels = None
depends_on = None

NOTE_TABLE = 'study_note'
NOTE_INDEX = 'ix_study_note_public'
BOOK_TABLE = 'notebook'


def _columns(insp, table):
    return {c['name'] for c in insp.get_columns(table)}


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)

    if insp.has_table(NOTE_TABLE):
        cols = _columns(insp, NOTE_TABLE)
        if 'is_public' not in cols:
            # sa.false() 按方言渲染（SQLite 0 / PG false），存量行回填为私有
            op.add_column(NOTE_TABLE, sa.Column(
                'is_public', sa.Boolean(), nullable=False, server_default=sa.false()))
        if 'share_post_id' not in cols:
            op.add_column(NOTE_TABLE, sa.Column('share_post_id', sa.Integer(), nullable=True))
        if 'share_moment_id' not in cols:
            op.add_column(NOTE_TABLE, sa.Column('share_moment_id', sa.Integer(), nullable=True))
        indexes = {i['name'] for i in insp.get_indexes(NOTE_TABLE)}
        if NOTE_INDEX not in indexes:
            op.create_index(NOTE_INDEX, NOTE_TABLE, ['is_public'])

    if insp.has_table(BOOK_TABLE):
        cols = _columns(insp, BOOK_TABLE)
        if 'share_post_id' not in cols:
            op.add_column(BOOK_TABLE, sa.Column('share_post_id', sa.Integer(), nullable=True))
        if 'share_moment_id' not in cols:
            op.add_column(BOOK_TABLE, sa.Column('share_moment_id', sa.Integer(), nullable=True))


def downgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)

    if insp.has_table(NOTE_TABLE):
        indexes = {i['name'] for i in insp.get_indexes(NOTE_TABLE)}
        if NOTE_INDEX in indexes:
            op.drop_index(NOTE_INDEX, table_name=NOTE_TABLE)
        cols = _columns(insp, NOTE_TABLE)
        for col in ('share_moment_id', 'share_post_id', 'is_public'):
            if col in cols:
                op.drop_column(NOTE_TABLE, col)

    if insp.has_table(BOOK_TABLE):
        cols = _columns(insp, BOOK_TABLE)
        for col in ('share_moment_id', 'share_post_id'):
            if col in cols:
                op.drop_column(BOOK_TABLE, col)
