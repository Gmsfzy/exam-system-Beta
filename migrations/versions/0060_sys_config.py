"""v7.45 运营参数表 sys_config

背景：段位门槛之外的标量运营参数（作业积分/互评份数/复习间隔/用例上限/计分权重/
批量上限）散在六个模块里，老师想调一次就得改代码重新部署。本轮建一张 KV 覆盖表：
代码常量降级为默认值，库里存在这一行才覆盖，读侧统一 utils/sys_config.cfg()。

⚠️ 方言可移植（v6.8 约束）：零 PRAGMA/sqlite_master；sa.inspect 判存在性；
命名 CHECK 在 PG/SQLite 两侧都显式建（alembic batch 模式对命名 CHECK 会静默 no-op）。

Revision ID: 0060_sys_config
Revises: 0059_plan_seed_key
Create Date: 2026-11-27
"""
import sqlalchemy as sa
from alembic import op

revision = '0060_sys_config'
down_revision = '0059_plan_seed_key'
branch_labels = None
depends_on = None

TABLE = 'sys_config'


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)

    if insp.has_table(TABLE):
        print('[0060] %s 已存在（幂等跳过）' % TABLE)
        return

    op.create_table(
        TABLE,
        sa.Column('key', sa.String(96), primary_key=True),
        sa.Column('value', sa.Text(), nullable=False),
        sa.Column('value_type', sa.String(10), nullable=False, server_default='str'),
        sa.Column('scope', sa.String(16), nullable=False, server_default='global'),
        sa.Column('owner_id', sa.Integer(), sa.ForeignKey('user.id'), nullable=True),
        sa.Column('description', sa.String(200), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=False,
                  server_default=sa.func.now()),
        sa.Column('updated_by', sa.Integer(), sa.ForeignKey('user.id'), nullable=True),
        sa.CheckConstraint("value_type IN ('str', 'int', 'float', 'bool', 'json')",
                           name='_sysconfig_type_ck'),
        sa.CheckConstraint("scope IN ('global', 'user', 'season')",
                           name='_sysconfig_scope_ck'),
    )
    op.create_index('ix_sys_config_owner', TABLE, ['owner_id'])
    print('[0060] %s 已建（含两条命名 CHECK）' % TABLE)


def downgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table(TABLE):
        print('[0060 downgrade] %s 不存在，跳过' % TABLE)
        return
    n = bind.execute(sa.text('SELECT COUNT(*) FROM %s' % TABLE)).scalar()
    if n:
        raise RuntimeError(
            '[0060 downgrade] 还有 %d 行运营参数覆盖；先清空再降级，'
            '否则回滚后这些覆盖值会连同表一起消失、生效值悄悄回到代码默认' % n)
    for idx in {i['name'] for i in insp.get_indexes(TABLE)}:
        op.drop_index(idx, table_name=TABLE)
    op.drop_table(TABLE)
    print('[0060 downgrade] %s 已删除' % TABLE)
