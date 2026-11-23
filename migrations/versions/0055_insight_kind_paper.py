"""v7.26 学习成果双形态：study_insight 增加 kind / paper_json / share_moment_id

「学习成果」按类型拆入口后，心得（三段复盘）与论文（七段研究结构）共用一张表：
  - kind：insight / paper，存量行按 server_default='insight' 回填；
  - paper_json：论文七段（摘要/关键词/引言/方法/结果/结论/参考文献），JSONType（底层 TEXT）；
  - share_moment_id：发布为微博动态（CommunityMoment）后回链的动态 id。

Revision ID: 0055_insight_kind_paper
Revises: 0054_community_moment_notify
Create Date: 2026-11-23
"""
import sqlalchemy as sa
from alembic import op

revision = '0055_insight_kind_paper'
down_revision = '0054_community_moment_notify'
branch_labels = None
depends_on = None

TABLE = 'study_insight'
INDEX = 'ix_insight_user_kind'


def _columns(insp):
    return {c['name'] for c in insp.get_columns(TABLE)}


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table(TABLE):
        return
    cols = _columns(insp)
    if 'kind' not in cols:
        op.add_column(TABLE, sa.Column('kind', sa.String(20), nullable=False,
                                       server_default='insight'))
    if 'paper_json' not in cols:
        op.add_column(TABLE, sa.Column('paper_json', sa.Text(), nullable=True))
    if 'share_moment_id' not in cols:
        op.add_column(TABLE, sa.Column('share_moment_id', sa.Integer(), nullable=True))

    # SQLite 不支持 ALTER ADD CHECK；枚举白名单由 ORM/API 层兜底，
    # PG 等方言补上命名 CHECK 与组合索引。
    if bind.dialect.name != 'sqlite':
        checks = {c['name'] for c in insp.get_check_constraints(TABLE)}
        if '_insight_kind_ck' not in checks:
            op.create_check_constraint(
                '_insight_kind_ck', TABLE, "kind IN ('insight', 'paper')")

    indexes = {i['name'] for i in insp.get_indexes(TABLE)}
    if INDEX not in indexes:
        op.create_index(INDEX, TABLE, ['user_id', 'kind'])


def downgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table(TABLE):
        return
    indexes = {i['name'] for i in insp.get_indexes(TABLE)}
    if INDEX in indexes:
        op.drop_index(INDEX, table_name=TABLE)
    if bind.dialect.name != 'sqlite':
        checks = {c['name'] for c in insp.get_check_constraints(TABLE)}
        if '_insight_kind_ck' in checks:
            op.drop_constraint('_insight_kind_ck', TABLE, type_='check')
    cols = _columns(insp)
    for col in ('share_moment_id', 'paper_json', 'kind'):
        if col in cols:
            op.drop_column(TABLE, col)
