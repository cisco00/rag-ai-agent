# Vela internal database

Vela's own data (people, organisations, goals, glossary, catalog notes, history, settings) lives in one
*admin database*. It is **separate from the customer's business data**, which Vela only reads.

- Engine: SQLite on the desktop app, Postgres 16 on the server (chosen by `ADMIN_DB_URL`).
- Schema version: `0003_totp_columns` &nbsp;|&nbsp; Tables: **67**
- Every table that belongs to a customer has an `org_id` column and an index that starts with it.
- This file is generated: `python -m schema_tools.gen_docs`. Do not edit it by hand.

## Changing the schema

1. Change the model in `models.py` (or the module that creates the table).
2. Add a migration: `backend/alembic/versions/000N_short_name.py` with `down_revision` set to the previous one.
   Migrations must be safe to run twice and must never drop a table that holds user data.
3. Run `python -m pytest tests/test_migrations.py`. A drift test fails if the code and migrations disagree.
4. The migration runs by itself when the app starts. On the server, a failed migration stops the start (nothing half-applied).

## Backups

| Where | What happens |
|---|---|
| Desktop app | A copy is made once a day, the newest 7 are kept (`BACKUP_KEEP`). Sidebar > Settings > **Back up my data** saves one now or downloads a file. |
| Server (Postgres) | Turn on Railway's database backups. `python -m backup create` also makes a `pg_dump` file. |

Command line (from `backend/`):

```
python -m backup create          # make a verified backup
python -m backup list            # newest first
python -m backup verify FILE     # check a backup opens and has the data
python -m backup restore FILE    # SQLite only; the old file is kept as *.before-restore
```

Restore a Postgres dump with `pg_restore --clean --if-exists -d $DATABASE_URL FILE`.

## Housekeeping

Old log rows are trimmed daily: `activity_logs` 365 days, `alert_history` 180, `analytics_snapshots` 365.
Change with `RETENTION_<TABLE>_DAYS` (0 keeps forever); `DISABLE_RETENTION=1` turns it off. Goals, glossary, decisions, notes and audit trails are never trimmed.

## Tables

### Accounts and access

#### `connector_registration_tokens`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `token_hash` | text | required |
| `expires_at` | text | required |
| `used` | integer | required |
| `created_at` | text | required |

#### `data_permission_rules`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `rule_type` | text | required |
| `target_type` | text | required |
| `target_value` | text | required |
| `table_name` | text | required |
| `column_names` | text |  |
| `column_action` | text |  |
| `row_filter` | text |  |
| `description` | text |  |
| `is_active` | integer |  |
| `created_at` | text |  |
| `updated_at` | text |  |

Indexes: `idx_dpr_org_active`

#### `invite_tokens`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `email` | text | required |
| `role` | text | required |
| `token_hash` | text | required |
| `invited_by` | integer |  |
| `expires_at` | text | required |
| `used` | integer | required |
| `created_at` | text | required |

#### `org_business_profiles`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `profile_json` | text |  |
| `created_at` | datetime |  |
| `updated_at` | datetime |  |

Indexes: `ix_obp_org`

#### `org_context`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | text | key |
| `org_id` | integer | required |
| `context_type` | text |  |
| `key` | text | required |
| `definition` | text | required |
| `sql_snippet` | text |  |
| `examples` | text |  |
| `source` | text |  |
| `confidence` | real |  |
| `usage_count` | integer |  |
| `created_at` | text |  |
| `updated_at` | text |  |

#### `org_insight_suppressions`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `metric_table` | text | required |
| `metric_column` | text | required |
| `created_at` | text |  |

Indexes: `ix_suppressions_org`

#### `org_insights`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | text | key |
| `org_id` | integer | required |
| `metric_table` | text |  |
| `metric_column` | text |  |
| `change_pct` | real |  |
| `period` | text |  |
| `headline` | text |  |
| `explanation` | text |  |
| `likely_causes` | text |  |
| `recommended_action` | text |  |
| `severity` | text |  |
| `seen` | integer |  |
| `notification_sent` | integer |  |
| `created_at` | text |  |

Indexes: `ix_org_insights_metric`, `ix_org_insights_org_id`

#### `org_memberships`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `user_id` | integer | required |
| `role` | text | required |
| `status` | text | required |
| `created_at` | text | required |
| `updated_at` | text | required |

#### `organizations`

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `name` | varchar(255) | required |
| `email` | varchar(255) |  |
| `api_key` | varchar(64) | required |
| `db_connection_string` | text |  |
| `branding` | text |  |
| `created_at` | datetime | required |
| `insight_threshold_pct` | real |  |

Indexes: `ix_organizations_api_key`, `ix_organizations_name`

#### `password_reset_tokens`

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `user_id` | integer | required |
| `token_hash` | text | required |
| `expires_at` | text | required |
| `used` | integer | required |
| `created_at` | text | required |

#### `refresh_tokens`

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `user_id` | integer | required |
| `token_hash` | text | required |
| `expires_at` | text | required |
| `created_at` | text | required |

#### `sso_configs`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `is_enabled` | integer |  |
| `idp_entity_id` | text |  |
| `idp_sso_url` | text |  |
| `idp_slo_url` | text |  |
| `idp_x509_cert` | text |  |
| `sp_entity_id` | text |  |
| `attribute_email` | text |  |
| `attribute_name` | text |  |
| `attribute_role` | text |  |
| `default_role` | text |  |
| `provider_name` | text |  |
| `created_at` | text |  |
| `updated_at` | text |  |

#### `user_profiles`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `user_id` | integer | required |
| `org_id` | integer | required |
| `role` | text |  |
| `preferred_output_format` | text |  |
| `active_focus_area` | text |  |
| `query_count` | integer |  |
| `last_query_at` | datetime |  |
| `created_at` | datetime | required |
| `updated_at` | datetime | required |

Indexes: `ix_user_profiles_org_id`

#### `user_query_patterns`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `user_id` | integer | required |
| `org_id` | integer | required |
| `pattern_type` | text | required |
| `pattern_key` | text | required |
| `count` | integer |  |
| `last_seen` | datetime | required |

Indexes: `ix_uqp_user_id`

#### `users`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer |  |
| `email` | text | required |
| `display_name` | text |  |
| `password_hash` | text | required |
| `role` | text | required |
| `is_active` | integer | required |
| `is_superuser` | integer | required |
| `email_verified` | integer | required |
| `last_login_at` | text |  |
| `created_at` | text | required |
| `totp_secret` | text |  |
| `totp_enabled` | integer |  |
| `totp_pending_secret` | text |  |

#### `workspace_memberships`

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `workspace_id` | integer | required |
| `user_id` | integer | required |
| `role` | text | required |
| `status` | text | required |
| `created_at` | text | required |
| `updated_at` | text | required |

### Data connections

#### `cloud_export_log`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `file_key` | text | required |
| `file_size` | integer |  |
| `export_type` | text |  |
| `status` | text | required |
| `error_msg` | text |  |
| `created_at` | text | required |

#### `cloud_storage_configs`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `provider` | text | required |
| `bucket` | text | required |
| `region` | text |  |
| `endpoint_url` | text |  |
| `access_key` | text | required |
| `secret_key` | text | required |
| `path_prefix` | text | required |
| `is_active` | integer | required |
| `created_at` | text | required |
| `updated_at` | text | required |

#### `connector_audit_logs`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `connector_id` | integer |  |
| `actor_id` | integer |  |
| `event_type` | text | required |
| `event_metadata` | text |  |
| `created_at` | text | required |

#### `connector_credentials`

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `connector_id` | integer | required |
| `credential_hash` | text | required |
| `expires_at` | text | required |
| `rotated_at` | text |  |
| `revoked_at` | text |  |
| `created_at` | text | required |

#### `connector_data_policies`

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `connector_id` | integer | required |
| `allow_schema_transfer` | integer | required |
| `allow_query_results` | integer | required |
| `max_rows_per_query` | integer | required |
| `max_result_bytes` | integer | required |
| `allowed_schemas` | text |  |
| `sensitive_columns` | text |  |
| `allow_ai_analysis` | integer | required |
| `metadata_only_mode` | integer | required |
| `created_at` | text | required |
| `updated_at` | text | required |

#### `connector_queries`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `connector_id` | integer | required |
| `user_id` | integer |  |
| `query_text` | text |  |
| `query_status` | text | required |
| `execution_duration` | real |  |
| `row_count` | integer |  |
| `error_message` | text |  |
| `created_at` | text | required |

#### `connector_schema_cache`

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `connector_id` | integer | required |
| `table_key` | text | required |
| `table_data` | text | required |
| `metadata` | text | required |
| `updated_at` | text | required |

#### `data_sources`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `name` | varchar(255) | required |
| `source_type` | varchar(50) | required |
| `connection_details` | text |  |
| `table_name` | varchar(255) |  |
| `refresh_interval` | integer |  |
| `last_synced_at` | datetime |  |
| `is_active` | integer |  |
| `created_at` | datetime | required |
| `updated_at` | datetime |  |

Indexes: `ix_data_sources_org_id`

#### `hosted_connectors`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `name` | text | required |
| `connector_uuid` | text | required |
| `database_type` | text |  |
| `status` | text | required |
| `version` | text |  |
| `last_heartbeat` | text |  |
| `registered_at` | text |  |
| `revoked_at` | text |  |
| `created_at` | text | required |
| `updated_at` | text | required |

#### `stream_sources`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `name` | text | required |
| `source_type` | text | required |
| `connection_details` | text | required |
| `created_at` | timestamp |  |

#### `table_freshness`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `org_id` | integer | key |
| `table_name` | text | key |
| `last_updated` | text | required |

Indexes: `ix_table_freshness_org_id`

### Business Hub and catalog

#### `catalog_table_meta`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `table_name` | varchar(255) | required |
| `description` | text |  |
| `owner` | varchar(255) |  |
| `tags` | text |  |
| `updated_at` | datetime | required |

Indexes: `ix_catalog_table_meta_org_id`

#### `column_descriptions`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `table_name` | varchar(255) | required |
| `column_name` | varchar(255) | required |
| `description` | text | required |
| `sample_values` | text |  |
| `generated_by` | varchar(20) |  |
| `generated_at` | datetime | required |

Indexes: `ix_column_descriptions_org_id`, `ix_column_descriptions_table_name`

#### `kb_decisions`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `title` | varchar(200) | required |
| `rationale` | text |  |
| `source` | text |  |
| `metric_name` | varchar(160) |  |
| `metric_sql` | text |  |
| `expected_direction` | varchar(10) |  |
| `baseline_value` | float |  |
| `baseline_at` | datetime |  |
| `review_on` | varchar(10) |  |
| `outcome_value` | float |  |
| `outcome_at` | datetime |  |
| `outcome_verdict` | varchar(20) |  |
| `status` | varchar(20) | required |
| `created_by` | varchar(255) |  |
| `created_at` | datetime |  |

Indexes: `ix_kb_decisions_org_id`

#### `kb_glossary_terms`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `term` | varchar(120) | required |
| `definition` | text | required |
| `sql_expression` | text |  |
| `synonyms` | text |  |
| `created_by` | varchar(255) |  |
| `created_at` | datetime |  |
| `updated_at` | datetime |  |

Indexes: `ix_kb_glossary_terms_org_id`

#### `kb_goals`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `name` | varchar(160) | required |
| `description` | text |  |
| `metric_sql` | text | required |
| `target_value` | float | required |
| `direction` | varchar(10) | required |
| `warn_pct` | float | required |
| `created_by` | varchar(255) |  |
| `created_at` | datetime |  |
| `last_value` | float |  |
| `last_status` | varchar(20) |  |
| `last_checked` | datetime |  |
| `last_error` | text |  |

Indexes: `ix_kb_goals_org_id`

#### `kb_segments`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `name` | varchar(120) | required |
| `description` | text |  |
| `table_name` | varchar(200) | required |
| `where_clause` | text | required |
| `created_by` | varchar(255) |  |
| `created_at` | datetime |  |

Indexes: `ix_kb_segments_org_id`

### Questions, reports and dashboards

#### `analytics_snapshots`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `user_id` | integer | required |
| `name` | varchar(255) | required |
| `analysis_type` | varchar(50) | required |
| `config` | text | required |
| `result` | text | required |
| `engine` | varchar(50) |  |
| `created_at` | datetime | required |
| `updated_at` | datetime | required |

Indexes: `ix_analytics_snapshots_org_id`, `ix_analytics_snapshots_user_id`

#### `card_comments`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `dashboard_id` | integer | required |
| `card_id` | integer | required |
| `user_id` | integer |  |
| `display_name` | text | required |
| `parent_id` | integer |  |
| `body` | text | required |
| `mentions` | text |  |
| `created_at` | text | required |
| `updated_at` | text | required |
| `is_deleted` | integer | required |

#### `chat_messages`

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `session_id` | varchar(32) | required |
| `role` | varchar(50) | required |
| `content` | text | required |
| `visualization` | text |  |
| `thinking_process` | text |  |
| `sql_query` | text |  |
| `query_id` | integer |  |
| `created_at` | datetime | required |

Indexes: `ix_chat_messages_session_id`

#### `chat_sessions`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | varchar(32) | key |
| `org_id` | integer | required |
| `title` | varchar(255) |  |
| `user_id` | integer |  |
| `created_at` | datetime | required |
| `updated_at` | datetime |  |

Indexes: `ix_chat_sessions_org_id`, `ix_chat_sessions_user_id`

#### `dashboard_cards`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `dashboard_id` | integer | required |
| `org_id` | integer | required |
| `title` | text |  |
| `query_text` | text |  |
| `response_text` | text |  |
| `visualization` | text |  |
| `sql_query` | text |  |
| `card_type` | text | required |
| `layout_x` | integer | required |
| `layout_y` | integer | required |
| `layout_w` | integer | required |
| `layout_h` | integer | required |
| `refresh_minutes` | integer |  |
| `last_refreshed` | text |  |
| `created_at` | text | required |
| `updated_at` | text | required |
| `embed_token` | text |  |

Indexes: `ix_dashboard_cards_dashboard_id`, `ix_dashboard_cards_embed_token`

#### `dashboard_snapshots`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `dashboard_id` | integer | required |
| `org_id` | integer | required |
| `label` | text |  |
| `snapshot` | text | required |
| `created_by` | integer |  |
| `created_at` | text | required |

Indexes: `ix_dashboard_snapshots_dashboard_id`

#### `dashboards`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `name` | text | required |
| `description` | text |  |
| `is_public` | integer | required |
| `share_token` | text |  |
| `role_id` | text | required |
| `is_shared` | integer | required |
| `created_by` | integer |  |
| `created_at` | text | required |
| `updated_at` | text | required |

Indexes: `ix_dashboards_org_id`, `ix_dashboards_share_token`

#### `dq_snapshots`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `table_name` | varchar(255) | required |
| `profile` | text | required |
| `created_at` | datetime |  |

Indexes: `ix_dq_snapshots_org_table`

#### `investigation_steps`

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `investigation_id` | text | required |
| `step_number` | integer | required |
| `sub_question` | text | required |
| `reasoning` | text |  |
| `sql_query` | text |  |
| `result_summary` | text |  |
| `result_rows` | text |  |
| `finding` | text |  |
| `status` | text |  |
| `created_at` | datetime | required |
| `completed_at` | datetime |  |

Indexes: `ix_isteps_inv_id`

#### `investigations`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | text | key |
| `org_id` | integer | required |
| `user_id` | integer |  |
| `question` | text | required |
| `status` | text |  |
| `plan` | text |  |
| `summary` | text |  |
| `headline` | text |  |
| `key_findings` | text |  |
| `contributing_factors` | text |  |
| `business_impact` | text |  |
| `recommendations` | text |  |
| `confidence` | text |  |
| `step_count` | integer |  |
| `created_at` | datetime | required |
| `started_at` | datetime |  |
| `completed_at` | datetime |  |
| `error_message` | text |  |

Indexes: `ix_investigations_org_id`, `ix_investigations_status`

#### `notebooks`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `created_by` | integer |  |
| `title` | varchar(255) |  |
| `cells` | text |  |
| `created_at` | datetime |  |
| `updated_at` | datetime |  |

Indexes: `ix_notebooks_org`

#### `query_audit_log`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `user_id` | integer |  |
| `user_email` | text |  |
| `user_role` | text |  |
| `question` | text |  |
| `sql_query` | text |  |
| `tables_used` | text |  |
| `status` | text | required |
| `error_message` | text |  |
| `row_count` | integer |  |
| `duration_ms` | integer |  |
| `created_at` | text |  |

Indexes: `idx_qal_org_created`, `idx_qal_user`

#### `query_history`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `query` | text | required |
| `response` | text | required |
| `visualization` | text |  |
| `sql_query` | text |  |
| `user_id` | integer |  |
| `created_at` | datetime | required |
| `is_saved` | integer | required |
| `saved_title` | text |  |

Indexes: `ix_query_history_org_id`, `ix_query_history_user_id`

#### `query_templates`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `user_id` | integer |  |
| `name` | text | required |
| `description` | text |  |
| `query_text` | text | required |
| `parameters` | text |  |
| `tags` | text |  |
| `use_count` | integer |  |
| `created_at` | text | required |
| `updated_at` | text | required |

Indexes: `ix_qt_name`, `ix_qt_org_id`

#### `recommendations`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `source` | text | required |
| `source_id` | text |  |
| `action` | text | required |
| `rationale` | text |  |
| `priority` | text |  |
| `status` | text |  |
| `business_impact` | text |  |
| `assigned_to` | integer |  |
| `assigned_by` | integer |  |
| `assigned_at` | datetime |  |
| `outcome_notes` | text |  |
| `dismissed_reason` | text |  |
| `created_at` | datetime | required |
| `updated_at` | datetime | required |
| `completed_at` | datetime |  |

Indexes: `ix_rec_org_id`, `ix_rec_source`, `ix_rec_status`

#### `saved_pipelines`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `user_id` | integer | required |
| `name` | varchar(255) | required |
| `table_name` | varchar(255) | required |
| `operations` | text | required |
| `created_at` | datetime | required |
| `updated_at` | datetime | required |

Indexes: `ix_saved_pipelines_org_id`, `ix_saved_pipelines_user_id`

#### `scheduled_reports`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `query` | text | required |
| `frequency` | varchar(20) |  |
| `next_run_at` | datetime | required |
| `recipients` | text | required |
| `is_active` | integer |  |
| `created_at` | datetime | required |

Indexes: `ix_scheduled_reports_next_run_at`, `ix_scheduled_reports_org_id`

#### `shared_reports`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | varchar(32) | key |
| `org_id` | integer | required |
| `query` | text | required |
| `response` | text | required |
| `visualization` | text |  |
| `created_at` | datetime | required |
| `expires_at` | datetime |  |

Indexes: `ix_shared_reports_expires_at`, `ix_shared_reports_org_id`

### Alerts and quality

#### `alert_history`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `rule_id` | integer | required |
| `org_id` | integer | required |
| `triggered_at` | text | required |
| `current_value` | real |  |
| `threshold_value` | real |  |
| `message` | text |  |
| `delivered` | integer |  |
| `delivery_error` | text |  |
| `is_seen` | integer |  |

Indexes: `ix_alert_history_rule_id`

#### `alert_rules`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `name` | text | required |
| `is_active` | integer | required |
| `alert_type` | text | required |
| `table_name` | text |  |
| `column_name` | text |  |
| `aggregate` | text |  |
| `operator` | text | required |
| `threshold_value` | real |  |
| `lookback_hours` | integer |  |
| `notify_email` | text |  |
| `notify_webhook` | text |  |
| `cooldown_minutes` | integer |  |
| `last_triggered_at` | text |  |
| `timestamp_column` | text |  |
| `created_by` | integer |  |
| `created_at` | text | required |

Indexes: `ix_alert_rules_org_id`

### Usage, audit and logs

#### `activity_logs`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `user_id` | integer |  |
| `org_id` | integer |  |
| `action` | text | required |
| `details` | text |  |
| `created_at` | text | required |

#### `usage_events`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `model` | text | required |
| `provider` | text | required |
| `prompt_tokens` | integer | required |
| `completion_tokens` | integer | required |
| `total_tokens` | integer | required |
| `cost_usd` | real | required |
| `created_at` | text | required |

Indexes: `idx_usage_org_date`

### Other

#### `connected_databases`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `connection_string` | text | required |
| `created_at` | datetime | required |

Indexes: `ix_connected_databases_org_id`

#### `context_corrections`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | text | key |
| `org_id` | integer | required |
| `original_query` | text |  |
| `original_response` | text |  |
| `user_correction` | text |  |
| `extracted_key` | text |  |
| `processed` | integer |  |
| `created_at` | text |  |

#### `data_access_requests`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `requested_by` | integer |  |
| `requester_name` | varchar(255) |  |
| `requester_email` | varchar(255) |  |
| `database_name` | varchar(255) |  |
| `tables_json` | text |  |
| `columns_json` | text |  |
| `purpose` | text |  |
| `access_type` | varchar(50) |  |
| `estimated_rows` | integer |  |
| `status` | varchar(50) |  |
| `decline_reason` | text |  |
| `resolved_by` | integer |  |
| `created_at` | datetime |  |
| `resolved_at` | datetime |  |

Indexes: `ix_dar_org`, `ix_dar_status`, `ix_dar_user`

#### `domain_verification_records`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `domain` | text | required |
| `token` | text | required |
| `verified` | integer | required |
| `created_at` | text | required |
| `expires_at` | text | required |

#### `feedback`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `query` | text | required |
| `response` | text | required |
| `vote` | integer | required |
| `feedback_text` | text |  |
| `created_at` | datetime | required |

Indexes: `ix_feedback_org_id`

#### `integration_credentials`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `provider` | varchar(50) | required |
| `client_id` | text | required |
| `client_secret` | text | required |
| `redirect_uri` | varchar(255) |  |
| `created_at` | datetime | required |
| `updated_at` | datetime |  |

Indexes: `ix_integration_credentials_org_id`

#### `kb_answer_verifications`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `history_id` | integer | required |
| `verified_by` | varchar(255) | required |
| `note` | text |  |
| `verified_at` | datetime |  |

Indexes: `ix_kb_answer_verifications_history_id`, `ix_kb_answer_verifications_org_id`

#### `notifications`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `user_id` | integer |  |
| `type` | varchar(50) | required |
| `title` | varchar(255) | required |
| `message` | text |  |
| `link` | varchar(500) |  |
| `read` | integer | required |
| `created_at` | datetime |  |

Indexes: `ix_notif_created`, `ix_notif_org_user`

#### `pipeline_schedules`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `user_id` | integer | required |
| `pipeline_id` | integer | required |
| `frequency` | varchar(20) | required |
| `is_active` | integer | required |
| `next_run_at` | datetime | required |
| `last_run_at` | datetime |  |
| `last_run_status` | varchar(20) |  |
| `last_run_message` | text |  |
| `created_at` | datetime | required |

Indexes: `ix_pipeline_schedules_org_id`, `ix_pipeline_schedules_pipeline_id`, `ix_pipeline_schedules_user_id`

#### `sheet_syncs`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `org_id` | integer | required |
| `user_id` | integer |  |
| `name` | text | required |
| `query_text` | text | required |
| `spreadsheet_id` | text | required |
| `spreadsheet_url` | text |  |
| `worksheet_name` | text | required |
| `cron_schedule` | text |  |
| `access_token` | text |  |
| `refresh_token` | text |  |
| `token_expiry` | text |  |
| `last_run_at` | text |  |
| `last_run_status` | text |  |
| `last_row_count` | integer |  |
| `is_active` | integer | required |
| `created_at` | text | required |
| `updated_at` | text | required |

#### `table_lineage`  · per organisation

| Column | Type | Notes |
|---|---|---|
| `org_id` | integer | key |
| `table_name` | text | key |
| `last_accessed` | text |  |
| `access_count` | integer |  |
| `accessing_users` | text |  |

#### `workspaces`

| Column | Type | Notes |
|---|---|---|
| `id` | integer | key |
| `type` | text | required |
| `name` | text | required |
| `owner_user_id` | integer |  |
| `organization_id` | integer |  |
| `created_at` | text | required |
| `updated_at` | text | required |

