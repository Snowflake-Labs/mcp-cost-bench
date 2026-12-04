-- Read the trace data from Cortex AI Gateway instead of the SPANS table.
-- Run as ACCOUNTADMIN (it needs MONITOR on the gateway), after ./bench ingest:
--   ./bench sql gateway
-- AGENT_TRACE_TABLE returns only the caller's own spans without MONITOR, and MONITOR is
-- gateway-wide, so the agents read a secure view filtered to this benchmark's service name.

USE ROLE ACCOUNTADMIN;

CREATE OR REPLACE SECURE VIEW TRACEBENCH.MCPBENCH.GATEWAY_SPANS AS
SELECT * FROM TABLE(AGENT_TRACE_TABLE('SNOWFLAKE'))
WHERE resource_attributes:"service.name"::STRING = 'tau2-support-otlp';
GRANT SELECT ON VIEW TRACEBENCH.MCPBENCH.GATEWAY_SPANS TO ROLE MCPBENCH_READER;

CREATE OR REPLACE PROCEDURE TRACEBENCH.MCPBENCH.GET_SQL_SCHEMA_GW()
RETURNS VARCHAR
LANGUAGE SQL
EXECUTE AS CALLER
AS $$
BEGIN
  RETURN 'View TRACEBENCH.MCPBENCH.GATEWAY_SPANS, one row per span, read from the Cortex AI Gateway trace table (Snowflake SQL; OBJECT columns are JSON, use col:path::TYPE).
Columns:
- start_timestamp, timestamp TIMESTAMP_NTZ: span start and end, UTC
- trace OBJECT: trace:trace_id and trace:span_id, both STRING; one trace per conversation
- record OBJECT: record:name (root: conversation name; children: message or tool name), record:parent_span_id (NULL on the root span), record:status:code (STATUS_CODE_OK or STATUS_CODE_ERROR), record:status:message (error message when ERROR)
- record_attributes OBJECT: span attributes, with dotted keys quoted, for example record_attributes:"gen_ai.usage.input_tokens"::NUMBER
  - gen_ai.operation.name: invoke_agent (root), chat (LLM), execute_tool (tool call) or task
  - span_type: DEFAULT, LLM or TOOL
  - gen_ai.input.messages, gen_ai.output.messages: span input and output as JSON
  - gen_ai.request.model: model name for LLM spans
  - gen_ai.usage.input_tokens, gen_ai.usage.output_tokens: token usage for LLM spans
  - cost_usd: recorded cost of the span in USD
  - gen_ai.tool.name: tool name for tool spans
  - metadata, for example domain, task_id, trial, message_index, role';
END;
$$;

CREATE OR REPLACE MCP SERVER TRACEBENCH.MCPBENCH.TAU2_MCP_GW FROM SPECIFICATION $$
version: 1
tools:
  - title: "Run a SQL query"
    name: "query_sql"
    type: "SYSTEM_EXECUTE_SQL"
    description: "Run one read-only SQL query on the trace data in Snowflake and return the rows."
  - title: "Get the SQL schema"
    name: "get_sql_schema"
    identifier: "TRACEBENCH.MCPBENCH.GET_SQL_SCHEMA_GW"
    type: "GENERIC"
    description: "Return the schema of the trace data that query_sql can read."
    config:
      type: "procedure"
      warehouse: "MCPBENCH_WH"
      input_schema:
        type: "object"
        properties: {}
    annotations:
      readOnlyHint: true
      destructiveHint: false
      openWorldHint: false
$$;

GRANT USAGE ON PROCEDURE TRACEBENCH.MCPBENCH.GET_SQL_SCHEMA_GW() TO ROLE MCPBENCH_READER;
GRANT USAGE ON MCP SERVER TRACEBENCH.MCPBENCH.TAU2_MCP_GW TO ROLE MCPBENCH_READER;
