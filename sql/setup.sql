-- One-time setup for the MCP cost-per-task benchmark on Snowflake.
-- Run as ACCOUNTADMIN (or a role that can create a database, warehouse, role and user):
--   ./bench sql setup
-- ./bench substitutes {{PUBLIC_KEY}} with the public half of the key pair from ./bench keygen.
-- The 4,000 traces are loaded afterwards by ./bench seed, which also grants SELECT on the table.

USE ROLE ACCOUNTADMIN;

CREATE DATABASE IF NOT EXISTS TRACEBENCH;
CREATE SCHEMA IF NOT EXISTS TRACEBENCH.MCPBENCH;

-- Small, suspends after 60 s idle. The agents' queries are light; a larger warehouse does not change the score.
CREATE WAREHOUSE IF NOT EXISTS MCPBENCH_WH
  WAREHOUSE_SIZE = SMALL
  AUTO_SUSPEND = 60
  AUTO_RESUME = TRUE
  INITIALLY_SUSPENDED = TRUE;

-- Read-only role for the agents: it can read the trace table and call the schema tool, and nothing else.
CREATE ROLE IF NOT EXISTS MCPBENCH_READER;
GRANT USAGE ON DATABASE TRACEBENCH TO ROLE MCPBENCH_READER;
GRANT USAGE ON SCHEMA TRACEBENCH.MCPBENCH TO ROLE MCPBENCH_READER;
GRANT USAGE ON WAREHOUSE MCPBENCH_WH TO ROLE MCPBENCH_READER;
-- Required by the SYSTEM_EXECUTE_SQL tool and by Cortex AI Gateway model calls.
GRANT DATABASE ROLE SNOWFLAKE.CORTEX_USER TO ROLE MCPBENCH_READER;

-- Key-pair service user. The agents authenticate with a short-lived JWT signed by the matching private key.
CREATE USER IF NOT EXISTS MCPBENCH_SVC
  TYPE = SERVICE
  DEFAULT_ROLE = MCPBENCH_READER
  DEFAULT_WAREHOUSE = MCPBENCH_WH
  RSA_PUBLIC_KEY = '{{PUBLIC_KEY}}'
  COMMENT = 'mcp-cost-bench agent user, read-only';
GRANT ROLE MCPBENCH_READER TO USER MCPBENCH_SVC;

-- The schema description the agent gets from get_sql_schema, the analogue of Laminar's get_sql_schema.
CREATE OR REPLACE PROCEDURE TRACEBENCH.MCPBENCH.GET_SQL_SCHEMA()
  RETURNS VARCHAR
  LANGUAGE SQL
  EXECUTE AS CALLER
AS
$$
BEGIN
  RETURN 'Table TRACEBENCH.MCPBENCH.SPANS, one row per span (Snowflake SQL; VARIANT columns are JSON, use col:path::TYPE).
Columns:
- trace_id STRING: trace identifier (one trace per conversation)
- span_id STRING, parent_span_id STRING: root span has NULL parent_span_id
- name STRING: span name (root: conversation name; children: message or tool name)
- span_type STRING: DEFAULT, LLM or TOOL
- start_time, end_time TIMESTAMP_NTZ: UTC
- status STRING: OK or ERROR; status_message STRING: error message when ERROR
- input VARIANT, output VARIANT: span input and output as JSON
- attributes VARIANT: metadata as JSON (for example domain, task_id, trial, message_index, role)
- model STRING: model name for LLM spans
- input_tokens, output_tokens NUMBER: token usage for LLM spans
- cost_usd FLOAT: recorded cost of the span in USD';
END;
$$;
GRANT USAGE ON PROCEDURE TRACEBENCH.MCPBENCH.GET_SQL_SCHEMA() TO ROLE MCPBENCH_READER;

-- The Snowflake-managed MCP server the agents connect to: two tools, run SQL and get the schema.
-- SYSTEM_EXECUTE_SQL is read-only by default and runs on the service user's default warehouse.
CREATE OR REPLACE MCP SERVER TRACEBENCH.MCPBENCH.TAU2_MCP
  FROM SPECIFICATION $$
tools:
  - title: "Run a SQL query"
    name: "query_sql"
    type: "SYSTEM_EXECUTE_SQL"
    description: "Run one read-only SQL query on the trace data in Snowflake and return the rows."
  - title: "Get the SQL schema"
    name: "get_sql_schema"
    identifier: "TRACEBENCH.MCPBENCH.GET_SQL_SCHEMA"
    type: "GENERIC"
    description: "Return the schema of the trace data that query_sql can read."
    annotations:
      readOnlyHint: true
      destructiveHint: false
      openWorldHint: false
    config:
      type: "procedure"
      warehouse: "MCPBENCH_WH"
      input_schema:
        type: "object"
        properties: {}
$$;
GRANT USAGE ON MCP SERVER TRACEBENCH.MCPBENCH.TAU2_MCP TO ROLE MCPBENCH_READER;
