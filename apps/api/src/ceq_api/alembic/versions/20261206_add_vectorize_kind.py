"""widen ck_jobs_kind for the vectorize kind

``vectorize`` redraws one uploaded image as an SVG (Unlimited-SVG on a CPU or
GPU worker). Like the RFC 0061 kinds it has no workflow, so
``ck_jobs_comfy_has_workflow`` is untouched; only the closed list in
``ck_jobs_kind`` grows.

The list is frozen here, as in ``20261118_job_kind``: this migration must keep
its meaning when ``ceq_api.job_kinds`` grows again. The next kind is another
migration that replaces the constraint.

Safe while the previous API version is still serving: an old pod never writes
``vectorize``, and every existing row is in the old list, which is a subset of
the new one.

Downgrade restores the old list and therefore fails, deliberately, if any
``vectorize`` row exists; remove or archive those rows first.

Revision ID: 20261206_vectorize_kind
Revises: 20261119_productions
Create Date: 2026-12-06 00:00:00.000000

"""
from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "20261206_vectorize_kind"
down_revision: str | None = "20261119_productions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PREVIOUS_JOB_KINDS = (
    "comfy",
    "capture.journey",
    "capture.stage",
    "capture.page",
    "edit",
    "export",
)
JOB_KINDS = (*PREVIOUS_JOB_KINDS, "vectorize")


def _kind_check(kinds: Sequence[str]) -> str:
    return "kind IN ({})".format(", ".join(f"'{kind}'" for kind in kinds))


def upgrade() -> None:
    # Same reason as 20261118: fail fast rather than queue every later query on
    # `jobs` behind this one's lock. The PreSync job retries.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_constraint("ck_jobs_kind", "jobs", type_="check")
    op.create_check_constraint("ck_jobs_kind", "jobs", _kind_check(JOB_KINDS))


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_constraint("ck_jobs_kind", "jobs", type_="check")
    op.create_check_constraint("ck_jobs_kind", "jobs", _kind_check(PREVIOUS_JOB_KINDS))
