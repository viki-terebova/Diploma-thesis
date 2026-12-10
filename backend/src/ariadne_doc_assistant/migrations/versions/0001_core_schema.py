"""Core schema.

Generated from the models in ariadne_doc_assistant/storage/models.py; the sequences of the
readable codes and the function that formats them are added by hand. Replaces the earlier
migrations 0001-0005.

Revision ID: 0001
Revises:
Create Date: 2026-11-17
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '0001'
down_revision = None
branch_labels = None
depends_on = None

CODE_SEQUENCES = ("trigger_code_seq", "change_event_code_seq", "proposal_code_seq", "job_code_seq")

# The prefix and the next number of the sequence, padded with zeros to a fixed width; a longer number is kept whole.
CODE_FUNCTION = """
CREATE FUNCTION next_padded_code(prefix text, sequence regclass) RETURNS text
LANGUAGE sql VOLATILE AS $$
    SELECT prefix || lpad(n::text, greatest(6, length(n::text)), '0') FROM (SELECT nextval(sequence) AS n) AS next
$$
"""


def upgrade() -> None:
    for name in CODE_SEQUENCES:
        op.execute(sa.schema.CreateSequence(sa.Sequence(name)))
    op.execute(CODE_FUNCTION)
    op.create_table('documentation_target',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('branch', sa.Text(), nullable=False),
    sa.Column('index_version', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_documentation_target')),
    sa.UniqueConstraint('name', name=op.f('uq_documentation_target_name'))
    )
    op.create_table('job',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('code', sa.Text(), server_default=sa.text("next_padded_code('ARI-J', 'job_code_seq')"), nullable=False),
    sa.Column('type', sa.Text(), nullable=False),
    sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('state', sa.Text(), server_default='waiting', nullable=False),
    sa.Column('serial_key', sa.Text(), nullable=True),
    sa.Column('attempts', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('max_attempts', sa.Integer(), server_default=sa.text('3'), nullable=False),
    sa.Column('returns', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('run_after', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('lease_until', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_error', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("state IN ('waiting', 'taken', 'done', 'failed', 'cancelled')", name=op.f('ck_job_state')),
    sa.CheckConstraint("type IN ('process_trigger', 'resolve_change', 'prepare_proposal', 'regenerate', 'edit_hinted_section', 'process_again', 'write_proposal')", name=op.f('ck_job_type')),
    sa.CheckConstraint('attempts >= 0 AND returns >= 0 AND max_attempts >= 1', name=op.f('ck_job_counters')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_job')),
    sa.UniqueConstraint('code', name=op.f('uq_job_code'))
    )
    op.create_index('ix_job_serial_active', 'job', ['serial_key'], unique=False, postgresql_where=sa.text("state IN ('waiting', 'taken')"))
    op.create_index('ix_job_waiting', 'job', ['run_after', 'id'], unique=False, postgresql_where=sa.text("state = 'waiting'"))
    op.create_table('proposal',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('code', sa.Text(), server_default=sa.text("next_padded_code('ARI-P', 'proposal_code_seq')"), nullable=False),
    sa.Column('target', sa.Text(), nullable=False),
    sa.Column('document_path', sa.Text(), nullable=False),
    sa.Column('owner_team', sa.Text(), nullable=True),
    sa.Column('state', sa.Text(), server_default='draft', nullable=False),
    sa.Column('revision', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.Column('replay', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('failure_reason', sa.Text(), nullable=True),
    sa.Column('superseded_by_id', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("state IN ('draft', 'ready_for_review', 'needs_context', 'waiting_for_deployment', 'applying', 'apply_failed', 'accepted', 'rejected', 'outdated', 'superseded', 'not_needed')", name=op.f('ck_proposal_state')),
    sa.CheckConstraint('revision >= 1', name=op.f('ck_proposal_revision_positive')),
    sa.ForeignKeyConstraint(['superseded_by_id'], ['proposal.id'], name=op.f('fk_proposal_superseded_by_id_proposal'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_proposal')),
    sa.UniqueConstraint('code', name=op.f('uq_proposal_code'))
    )
    op.create_index('ix_proposal_document', 'proposal', ['target', 'document_path'], unique=False)
    op.create_index(op.f('ix_proposal_superseded_by_id'), 'proposal', ['superseded_by_id'], unique=False)
    op.create_table('source_repository',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('tracked_branch', sa.Text(), nullable=False),
    sa.Column('last_processed_version', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_source_repository')),
    sa.UniqueConstraint('name', name=op.f('uq_source_repository_name'))
    )
    op.create_table('change_event',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('code', sa.Text(), server_default=sa.text("next_padded_code('ARI-C', 'change_event_code_seq')"), nullable=False),
    sa.Column('source_repository_id', sa.Uuid(), nullable=False),
    sa.Column('version_before', sa.Text(), nullable=False),
    sa.Column('version_after', sa.Text(), nullable=False),
    sa.Column('changed_files', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('description_masked', sa.Text(), nullable=True),
    sa.Column('file_notes', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('outcome', sa.Text(), nullable=True),
    sa.Column('outcome_reason', sa.Text(), nullable=True),
    sa.Column('reason_kind', sa.Text(), nullable=True),
    sa.Column('diverged', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('replay', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("outcome IS NULL OR outcome IN ('no_key_change', 'no_documentation_change_needed', 'documentation_gap', 'documents_processed', 'unprocessed')", name=op.f('ck_change_event_outcome')),
    sa.CheckConstraint("reason_kind IS NULL OR reason_kind IN ('failed', 'by_hand')", name=op.f('ck_change_event_reason_kind')),
    sa.ForeignKeyConstraint(['source_repository_id'], ['source_repository.id'], name=op.f('fk_change_event_source_repository_id_source_repository'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_change_event')),
    sa.UniqueConstraint('code', name=op.f('uq_change_event_code'))
    )
    op.create_index(op.f('ix_change_event_source_repository_id'), 'change_event', ['source_repository_id'], unique=False)
    op.create_table('decision',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('proposal_id', sa.Uuid(), nullable=False),
    sa.Column('action', sa.Text(), nullable=False),
    sa.Column('reason', sa.Text(), nullable=True),
    sa.Column('comment', sa.Text(), nullable=True),
    sa.Column('place', sa.Text(), nullable=True),
    sa.Column('decided_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("(action = 'accept' AND reason IS NULL) OR (action = 'reject' AND reason IS NOT NULL)", name=op.f('ck_decision_reason_only_for_reject')),
    sa.CheckConstraint("action IN ('accept', 'reject')", name=op.f('ck_decision_action')),
    sa.CheckConstraint("place IS NULL OR reason = 'wrong_place'", name=op.f('ck_decision_place_only_for_wrong_place')),
    sa.CheckConstraint("reason IS NULL OR reason IN ('wrong_place', 'no_documentation_needed', 'could_not_be_written', 'could_not_be_prepared')", name=op.f('ck_decision_reason')),
    sa.ForeignKeyConstraint(['proposal_id'], ['proposal.id'], name=op.f('fk_decision_proposal_id_proposal'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_decision'))
    )
    op.create_index(op.f('ix_decision_proposal_id'), 'decision', ['proposal_id'], unique=False)
    op.create_table('proposal_section',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('proposal_id', sa.Uuid(), nullable=False),
    sa.Column('section_id', sa.Text(), nullable=False),
    sa.ForeignKeyConstraint(['proposal_id'], ['proposal.id'], name=op.f('fk_proposal_section_proposal_id_proposal'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_proposal_section')),
    sa.UniqueConstraint('proposal_id', 'section_id', name=op.f('uq_proposal_section_proposal_id_section_id'))
    )
    op.create_index(op.f('ix_proposal_section_proposal_id'), 'proposal_section', ['proposal_id'], unique=False)
    op.create_table('proposal_version',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('proposal_id', sa.Uuid(), nullable=False),
    sa.Column('number', sa.Integer(), nullable=False),
    sa.Column('reason', sa.Text(), nullable=False),
    sa.Column('reason_comment', sa.Text(), nullable=True),
    sa.Column('document_fingerprint', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("reason <> 'wrong_text' OR reason_comment IS NOT NULL", name=op.f('ck_proposal_version_wrong_text_has_comment')),
    sa.CheckConstraint("reason IN ('first', 'answer', 'wrong_text', 'hint', 'changed_context')", name=op.f('ck_proposal_version_reason')),
    sa.CheckConstraint('number >= 1', name=op.f('ck_proposal_version_number_positive')),
    sa.ForeignKeyConstraint(['proposal_id'], ['proposal.id'], name=op.f('fk_proposal_version_proposal_id_proposal'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_proposal_version')),
    sa.UniqueConstraint('proposal_id', 'number', name=op.f('uq_proposal_version_proposal_id_number'))
    )
    op.create_index(op.f('ix_proposal_version_proposal_id'), 'proposal_version', ['proposal_id'], unique=False)
    op.create_table('revision',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('proposal_id', sa.Uuid(), nullable=False),
    sa.Column('commit', sa.Text(), nullable=False),
    sa.Column('written_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['proposal_id'], ['proposal.id'], name=op.f('fk_revision_proposal_id_proposal'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_revision')),
    sa.UniqueConstraint('proposal_id', name=op.f('uq_revision_proposal_id'))
    )
    op.create_table('section_index',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('target_id', sa.Uuid(), nullable=False),
    sa.Column('path', sa.Text(), nullable=False),
    sa.Column('section_id', sa.Text(), nullable=False),
    sa.Column('heading', sa.Text(), nullable=True),
    sa.Column('level', sa.Integer(), nullable=True),
    sa.Column('text', sa.Text(), nullable=False),
    sa.Column('file_version', sa.Text(), nullable=False),
    sa.Column('search_vector', postgresql.TSVECTOR(), sa.Computed("to_tsvector('simple'::regconfig, coalesce(heading, '') || ' ' || text)", persisted=True), nullable=False),
    sa.ForeignKeyConstraint(['target_id'], ['documentation_target.id'], name=op.f('fk_section_index_target_id_documentation_target'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_section_index')),
    sa.UniqueConstraint('target_id', 'path', 'section_id', name=op.f('uq_section_index_target_id_path_section_id'))
    )
    op.create_index('ix_section_index_search_vector', 'section_index', ['search_vector'], unique=False, postgresql_using='gin')
    op.create_index(op.f('ix_section_index_target_id'), 'section_index', ['target_id'], unique=False)
    op.create_table('candidate',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('change_event_id', sa.Uuid(), nullable=False),
    sa.Column('target', sa.Text(), nullable=False),
    sa.Column('document_path', sa.Text(), nullable=False),
    sa.Column('section_id', sa.Text(), nullable=False),
    sa.Column('rank', sa.Float(), nullable=True),
    sa.Column('found_by', postgresql.ARRAY(sa.Text()), nullable=False),
    sa.Column('selected', sa.Boolean(), nullable=True),
    sa.Column('reason', sa.Text(), nullable=True),
    sa.CheckConstraint("cardinality(found_by) > 0 AND found_by <@ ARRAY['catalog', 'marker', 'search']::text[]", name=op.f('ck_candidate_found_by')),
    sa.ForeignKeyConstraint(['change_event_id'], ['change_event.id'], name=op.f('fk_candidate_change_event_id_change_event'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_candidate')),
    sa.UniqueConstraint('change_event_id', 'target', 'document_path', 'section_id', name=op.f('uq_candidate_change_event_id_target_document_path_section_id'))
    )
    op.create_index(op.f('ix_candidate_change_event_id'), 'candidate', ['change_event_id'], unique=False)
    op.create_table('document_result',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('change_event_id', sa.Uuid(), nullable=False),
    sa.Column('target', sa.Text(), nullable=False),
    sa.Column('document_path', sa.Text(), nullable=False),
    sa.Column('outcome', sa.Text(), nullable=True),
    sa.Column('reason', sa.Text(), nullable=True),
    sa.Column('reason_kind', sa.Text(), nullable=True),
    sa.Column('proposal_id', sa.Uuid(), nullable=True),
    sa.CheckConstraint("outcome IS NULL OR outcome IN ('proposal', 'no_edit_needed', 'unprocessed')", name=op.f('ck_document_result_outcome')),
    sa.CheckConstraint("reason_kind IS NULL OR reason_kind IN ('failed', 'by_hand')", name=op.f('ck_document_result_reason_kind')),
    sa.ForeignKeyConstraint(['change_event_id'], ['change_event.id'], name=op.f('fk_document_result_change_event_id_change_event'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['proposal_id'], ['proposal.id'], name=op.f('fk_document_result_proposal_id_proposal'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_document_result')),
    sa.UniqueConstraint('change_event_id', 'target', 'document_path', name=op.f('uq_document_result_change_event_id_target_document_path'))
    )
    op.create_index(op.f('ix_document_result_change_event_id'), 'document_result', ['change_event_id'], unique=False)
    op.create_index(op.f('ix_document_result_proposal_id'), 'document_result', ['proposal_id'], unique=False)
    op.create_table('hint',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('version_id', sa.Uuid(), nullable=False),
    sa.Column('section_id', sa.Text(), nullable=False),
    sa.Column('reason', sa.Text(), nullable=False),
    sa.Column('requested', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.ForeignKeyConstraint(['version_id'], ['proposal_version.id'], name=op.f('fk_hint_version_id_proposal_version'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_hint'))
    )
    op.create_index(op.f('ix_hint_version_id'), 'hint', ['version_id'], unique=False)
    op.create_table('key_change',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('change_event_id', sa.Uuid(), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('file', sa.Text(), nullable=False),
    sa.Column('key_path', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('type', sa.Text(), nullable=False),
    sa.Column('old_value_masked', sa.Text(), nullable=True),
    sa.Column('new_value_masked', sa.Text(), nullable=True),
    sa.Column('comment_masked', sa.Text(), nullable=True),
    sa.Column('masked', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.CheckConstraint("jsonb_typeof(key_path) = 'array'", name=op.f('ck_key_change_key_path_is_list')),
    sa.CheckConstraint("type IN ('added', 'removed', 'modified', 'description_changed', 'order_changed')", name=op.f('ck_key_change_type')),
    sa.ForeignKeyConstraint(['change_event_id'], ['change_event.id'], name=op.f('fk_key_change_change_event_id_change_event'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_key_change'))
    )
    op.create_index(op.f('ix_key_change_change_event_id'), 'key_change', ['change_event_id'], unique=False)
    op.create_table('model_request',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('job_id', sa.Uuid(), nullable=True),
    sa.Column('change_event_id', sa.Uuid(), nullable=True),
    sa.Column('proposal_version_id', sa.Uuid(), nullable=True),
    sa.Column('purpose', sa.Text(), nullable=False),
    sa.Column('model', sa.Text(), nullable=False),
    sa.Column('settings', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('request', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('response', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('validation_error', sa.Text(), nullable=True),
    sa.Column('input_tokens', sa.Integer(), nullable=True),
    sa.Column('cached_input_tokens', sa.Integer(), nullable=True),
    sa.Column('output_tokens', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("purpose IN ('select_sections', 'generate')", name=op.f('ck_model_request_purpose')),
    sa.ForeignKeyConstraint(['change_event_id'], ['change_event.id'], name=op.f('fk_model_request_change_event_id_change_event'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['job_id'], ['job.id'], name=op.f('fk_model_request_job_id_job'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['proposal_version_id'], ['proposal_version.id'], name=op.f('fk_model_request_proposal_version_id_proposal_version'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_model_request'))
    )
    op.create_index(op.f('ix_model_request_change_event_id'), 'model_request', ['change_event_id'], unique=False)
    op.create_index(op.f('ix_model_request_job_id'), 'model_request', ['job_id'], unique=False)
    op.create_index(op.f('ix_model_request_proposal_version_id'), 'model_request', ['proposal_version_id'], unique=False)
    op.create_table('proposal_change',
    sa.Column('proposal_id', sa.Uuid(), nullable=False),
    sa.Column('change_event_id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['change_event_id'], ['change_event.id'], name=op.f('fk_proposal_change_change_event_id_change_event'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['proposal_id'], ['proposal.id'], name=op.f('fk_proposal_change_proposal_id_proposal'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('proposal_id', 'change_event_id', name=op.f('pk_proposal_change'))
    )
    op.create_index(op.f('ix_proposal_change_change_event_id'), 'proposal_change', ['change_event_id'], unique=False)
    op.create_table('question',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('version_id', sa.Uuid(), nullable=False),
    sa.Column('text', sa.Text(), nullable=False),
    sa.Column('answer', sa.Text(), nullable=True),
    sa.Column('answered_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['version_id'], ['proposal_version.id'], name=op.f('fk_question_version_id_proposal_version'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_question'))
    )
    op.create_index(op.f('ix_question_version_id'), 'question', ['version_id'], unique=False)
    op.create_table('section_edit',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('version_id', sa.Uuid(), nullable=False),
    sa.Column('section_id', sa.Text(), nullable=False),
    sa.Column('heading', sa.Text(), nullable=True),
    sa.Column('link_sources', postgresql.ARRAY(sa.Text()), nullable=False),
    sa.Column('old_text', sa.Text(), nullable=True),
    sa.Column('proposed_text', sa.Text(), nullable=True),
    sa.Column('final_text', sa.Text(), nullable=True),
    sa.Column('new_heading', sa.Text(), nullable=True),
    sa.Column('section_fingerprint', sa.Text(), nullable=True),
    sa.Column('no_edit_needed', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('no_edit_reason', sa.Text(), nullable=True),
    sa.Column('excluded_reason', sa.Text(), nullable=True),
    sa.Column('key_change_ids', postgresql.ARRAY(sa.Uuid()), server_default=sa.text("'{}'"), nullable=False),
    sa.Column('problems', postgresql.ARRAY(sa.Text()), server_default=sa.text("'{}'"), nullable=False),
    sa.CheckConstraint("cardinality(link_sources) > 0 AND link_sources <@ ARRAY['catalog', 'marker', 'learned', 'search']::text[]", name=op.f('ck_section_edit_link_sources')),
    sa.CheckConstraint("problems <@ ARRAY['correctness', 'completeness', 'up_to_dateness', 'findability', 'organization', 'readability', 'maintainability', 'usefulness']::text[]", name=op.f('ck_section_edit_problems')),
    sa.CheckConstraint('NOT no_edit_needed OR (no_edit_reason IS NOT NULL AND proposed_text IS NULL)', name=op.f('ck_section_edit_no_edit_has_reason')),
    sa.CheckConstraint('excluded_reason IS NULL OR proposed_text IS NULL', name=op.f('ck_section_edit_excluded_has_no_text')),
    sa.ForeignKeyConstraint(['version_id'], ['proposal_version.id'], name=op.f('fk_section_edit_version_id_proposal_version'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_section_edit')),
    sa.UniqueConstraint('version_id', 'section_id', name=op.f('uq_section_edit_version_id_section_id'))
    )
    op.create_index(op.f('ix_section_edit_version_id'), 'section_edit', ['version_id'], unique=False)
    op.create_table('trigger',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('code', sa.Text(), server_default=sa.text("next_padded_code('ARI-T', 'trigger_code_seq')"), nullable=False),
    sa.Column('source_repository_id', sa.Uuid(), nullable=False),
    sa.Column('version', sa.Text(), nullable=False),
    sa.Column('documentation_versions', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('received_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('result', sa.Text(), server_default='waiting', nullable=False),
    sa.Column('reason', sa.Text(), nullable=True),
    sa.Column('change_event_id', sa.Uuid(), nullable=True),
    sa.CheckConstraint("(result = 'processed') = (change_event_id IS NOT NULL)", name=op.f('ck_trigger_event_only_if_processed')),
    sa.CheckConstraint("result IN ('waiting', 'processed', 'starting_version_recorded', 'already_processed', 'not_on_tracked_branch', 'failed')", name=op.f('ck_trigger_result')),
    sa.ForeignKeyConstraint(['change_event_id'], ['change_event.id'], name=op.f('fk_trigger_change_event_id_change_event'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['source_repository_id'], ['source_repository.id'], name=op.f('fk_trigger_source_repository_id_source_repository'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_trigger')),
    sa.UniqueConstraint('code', name=op.f('uq_trigger_code'))
    )
    op.create_index(op.f('ix_trigger_change_event_id'), 'trigger', ['change_event_id'], unique=False)
    op.create_index(op.f('ix_trigger_source_repository_id'), 'trigger', ['source_repository_id'], unique=False)
    op.create_table('marking',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('section_edit_id', sa.Uuid(), nullable=False),
    sa.Column('kind', sa.Text(), nullable=False),
    sa.Column('text', sa.Text(), nullable=False),
    sa.Column('justification', sa.Text(), nullable=False),
    sa.CheckConstraint("kind IN ('observation', 'suggestion_to_verify', 'added_by_check')", name=op.f('ck_marking_kind')),
    sa.ForeignKeyConstraint(['section_edit_id'], ['section_edit.id'], name=op.f('fk_marking_section_edit_id_section_edit'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_marking'))
    )
    op.create_index(op.f('ix_marking_section_edit_id'), 'marking', ['section_edit_id'], unique=False)
    op.create_table('value_source',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('section_edit_id', sa.Uuid(), nullable=False),
    sa.Column('value', sa.Text(), nullable=False),
    sa.Column('input', sa.Text(), nullable=False),
    sa.ForeignKeyConstraint(['section_edit_id'], ['section_edit.id'], name=op.f('fk_value_source_section_edit_id_section_edit'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_value_source'))
    )
    op.create_index(op.f('ix_value_source_section_edit_id'), 'value_source', ['section_edit_id'], unique=False)
    op.create_table('warning',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('section_edit_id', sa.Uuid(), nullable=False),
    sa.Column('check', sa.Integer(), nullable=False),
    sa.Column('detail', sa.Text(), nullable=False),
    sa.CheckConstraint('"check" IN (3, 5, 7, 9)', name=op.f('ck_warning_check_number')),
    sa.ForeignKeyConstraint(['section_edit_id'], ['section_edit.id'], name=op.f('fk_warning_section_edit_id_section_edit'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_warning'))
    )
    op.create_index(op.f('ix_warning_section_edit_id'), 'warning', ['section_edit_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_warning_section_edit_id'), table_name='warning')
    op.drop_table('warning')
    op.drop_index(op.f('ix_value_source_section_edit_id'), table_name='value_source')
    op.drop_table('value_source')
    op.drop_index(op.f('ix_marking_section_edit_id'), table_name='marking')
    op.drop_table('marking')
    op.drop_index(op.f('ix_trigger_source_repository_id'), table_name='trigger')
    op.drop_index(op.f('ix_trigger_change_event_id'), table_name='trigger')
    op.drop_table('trigger')
    op.drop_index(op.f('ix_section_edit_version_id'), table_name='section_edit')
    op.drop_table('section_edit')
    op.drop_index(op.f('ix_question_version_id'), table_name='question')
    op.drop_table('question')
    op.drop_index(op.f('ix_proposal_change_change_event_id'), table_name='proposal_change')
    op.drop_table('proposal_change')
    op.drop_index(op.f('ix_model_request_proposal_version_id'), table_name='model_request')
    op.drop_index(op.f('ix_model_request_job_id'), table_name='model_request')
    op.drop_index(op.f('ix_model_request_change_event_id'), table_name='model_request')
    op.drop_table('model_request')
    op.drop_index(op.f('ix_key_change_change_event_id'), table_name='key_change')
    op.drop_table('key_change')
    op.drop_index(op.f('ix_hint_version_id'), table_name='hint')
    op.drop_table('hint')
    op.drop_index(op.f('ix_document_result_proposal_id'), table_name='document_result')
    op.drop_index(op.f('ix_document_result_change_event_id'), table_name='document_result')
    op.drop_table('document_result')
    op.drop_index(op.f('ix_candidate_change_event_id'), table_name='candidate')
    op.drop_table('candidate')
    op.drop_index(op.f('ix_section_index_target_id'), table_name='section_index')
    op.drop_index('ix_section_index_search_vector', table_name='section_index', postgresql_using='gin')
    op.drop_table('section_index')
    op.drop_table('revision')
    op.drop_index(op.f('ix_proposal_version_proposal_id'), table_name='proposal_version')
    op.drop_table('proposal_version')
    op.drop_index(op.f('ix_proposal_section_proposal_id'), table_name='proposal_section')
    op.drop_table('proposal_section')
    op.drop_index(op.f('ix_decision_proposal_id'), table_name='decision')
    op.drop_table('decision')
    op.drop_index(op.f('ix_change_event_source_repository_id'), table_name='change_event')
    op.drop_table('change_event')
    op.drop_table('source_repository')
    op.drop_index(op.f('ix_proposal_superseded_by_id'), table_name='proposal')
    op.drop_index('ix_proposal_document', table_name='proposal')
    op.drop_table('proposal')
    op.drop_index('ix_job_waiting', table_name='job', postgresql_where=sa.text("state = 'waiting'"))
    op.drop_index('ix_job_serial_active', table_name='job', postgresql_where=sa.text("state IN ('waiting', 'taken')"))
    op.drop_table('job')
    op.drop_table('documentation_target')
    op.execute("DROP FUNCTION next_padded_code(text, regclass)")
    for name in CODE_SEQUENCES:
        op.execute(sa.schema.DropSequence(sa.Sequence(name)))
