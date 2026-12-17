"""Statements: merge repeats across days, and rebuild every statement with the fixed extractor.

Adds ``quote_key`` (speaker, target and normalized quote, without the day) so the same
headline published again on later days counts as another mention, not a new statement.

Then deletes all statements and marks every stored article for extraction again: the
worker rebuilds them within minutes with the cleanup of web-page leftovers ("&nbsp;"),
the junk-quote filter, negation-aware sentiment, the speaker fixes and the checked model.
Articles, channels, actors and candidates are kept.

Revision ID: statement_quote_key_reextract
Revises: add_statement_sense
Create Date: 2026-12-20 12:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "statement_quote_key_reextract"
down_revision: Union[str, None] = "add_statement_sense"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("statements", sa.Column("quote_key", sa.String(64), nullable=True))
    op.create_index("ix_statements_quote_key_said_at", "statements", ["quote_key", "said_at"])
    op.execute("DELETE FROM statements")
    op.execute("UPDATE statement_articles SET extracted_at = NULL")


def downgrade() -> None:
    op.drop_index("ix_statements_quote_key_said_at", table_name="statements")
    op.drop_column("statements", "quote_key")
