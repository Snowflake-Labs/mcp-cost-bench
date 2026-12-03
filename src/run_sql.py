"""Run a .sql file on Snowflake, substituting {{PUBLIC_KEY}} with the public half of the benchmark key pair.

  SNOWFLAKE_CONNECTION=<name> python src/run_sql.py sql/setup.sql [public-key.pub]

Connects with the named entry in ~/.snowflake/connections.toml. Run as a role that can create a database,
warehouse, role and user (ACCOUNTADMIN in the files as written).
"""
import os
import re
import sys
from pathlib import Path

import snowflake.connector

sql = Path(sys.argv[1]).read_text()
if "{{PUBLIC_KEY}}" in sql:
    pem = Path(sys.argv[2]).read_text()
    body = re.sub(r"-----(BEGIN|END) PUBLIC KEY-----|\s+", "", pem)
    sql = sql.replace("{{PUBLIC_KEY}}", body)

conn = snowflake.connector.connect(
    connection_name=os.environ["SNOWFLAKE_CONNECTION"], server_session_keep_alive=False
)
for cursor in conn.execute_string(sql):
    print((cursor.query or "").strip().splitlines()[0][:100] if cursor.query else "", "->", cursor.rowcount)
conn.close()
